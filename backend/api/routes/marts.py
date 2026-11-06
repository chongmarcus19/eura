"""Web mart intake: the endpoints behind eura.style/make.

POST /marts/parse   JSON {lines: [str]} -> {lines: [{kind, facts, question}], groups}
POST /marts         multipart form -> one submission, one mart per line-group
GET  /marts/{id}    X-Mart-Token header -> a delivered mart's approved finds (eura.style/m/)

PUBLIC, NO ACCOUNT. These are reached from an ad landing page by people who have never
signed up, so there is no user to rate-limit by. Limits are per client IP plus a global
daily ceiling on /parse, because /parse spends money on every call and is fired while
the person types. The page treats any non-2xx from /parse as "no questions" and carries
on, so a 429 or 503 there is a degraded form, not a broken one.

CLIENT IP. Behind Railway's proxy `request.client.host` is the proxy. The proxy appends
the real peer to X-Forwarded-For, so the LAST entry is the one it vouches for; earlier
entries are whatever the client sent and are ignored.

WHAT HAPPENS AFTER A SUBMIT. Rows land (see services/mart_intake/store.py), the response
goes out, and only then are the founders emailed (background task). Nothing is shown to
the person but "first finds within 48 hours" — the founders curate by hand.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, File, Form, Header, HTTPException, Request, Response, UploadFile, status
from pydantic import BaseModel, EmailStr, TypeAdapter, ValidationError, field_validator

from api.auth import rate_limiter
from api.schemas import ApiResponse
from services.mart_intake import notify, parse, review, store, view

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/marts", tags=["Marts"])

# /parse is called on pauses while typing: a real session makes several calls.
_PARSE_PER_IP_PER_HOUR = 60
# Cost ceiling across everyone. At gpt-4o-mini prices this is a small bill even if hit.
_PARSE_GLOBAL_PER_DAY = 3000
# Generous on purpose: a shared IP (an office, a campus, or — if the proxy header ever
# goes missing — Railway's proxy for EVERYONE) must not lock real people out. The
# per-email limit does the anti-spam work.
_SUBMIT_PER_IP_PER_HOUR = 20
_SUBMIT_PER_EMAIL_PER_DAY = 10
# Mart page loads. A real person reloads a handful of times; this only stops guessing
# (which a 256-bit token makes pointless anyway).
_VIEW_PER_IP_PER_HOUR = 300

_email_adapter = TypeAdapter(EmailStr)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        last = forwarded.split(",")[-1].strip()
        if last:
            return last
    return request.client.host if request.client else "unknown"


def _limited(key: str, limit: int, window: int) -> bool:
    # Unpack: the tuple is always truthy (#729, see pmf.py).
    is_limited, _, _ = rate_limiter.is_rate_limited(key, limit, window)
    return is_limited


class ParseRequest(BaseModel):
    lines: list[str]

    @field_validator("lines")
    @classmethod
    def _bounded(cls, v: list[str]) -> list[str]:
        cleaned = [" ".join(str(line).split()) for line in v]
        cleaned = [line for line in cleaned if line]
        if not 1 <= len(cleaned) <= parse.MAX_LINES:
            raise ValueError(f"send between 1 and {parse.MAX_LINES} lines")
        if any(len(line) > parse.MAX_LINE_CHARS for line in cleaned):
            raise ValueError(f"lines are capped at {parse.MAX_LINE_CHARS} characters")
        return cleaned


@router.post("/parse", response_model=ApiResponse)
async def parse_brief(body: ParseRequest, request: Request):
    """Read the lines, return what they already say and what's worth asking."""
    ip = client_ip(request)
    if _limited(f"marts_parse:{ip}", _PARSE_PER_IP_PER_HOUR, 3600) or _limited(
        "marts_parse:global", _PARSE_GLOBAL_PER_DAY, 86400
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests.",
            headers={"X-Error-Code": "MARTS_PARSE_RATE_LIMITED"},
        )
    result = await parse.parse_lines(body.lines)
    if result is None:
        # The page falls back to no questions on any non-2xx.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Couldn't read that right now.",
            headers={"X-Error-Code": "MARTS_PARSE_UNAVAILABLE"},
        )
    return {"success": True, "data": result}


@router.post("", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def create_marts(
    request: Request,
    background: BackgroundTasks,
    email: str = Form(...),
    brief: str = Form(""),
    pieces: str = Form(...),
    sizes: str | None = Form(None),
    boards: str | None = Form(None),
    references_for: str | None = Form(None),
    hook: str | None = Form(None),
    placement: str | None = Form(None),
    utm: str | None = Form(None),
    parsed: str | None = Form(None),
    references: list[UploadFile] = File(default=[]),
):
    """Store one make-a-mart submission. Nothing is built here; founders curate within 48h."""
    try:
        address = str(_email_adapter.validate_python(email.strip()))
    except ValidationError:
        raise HTTPException(status_code=422, detail="Enter a valid email address.") from None

    ip = client_ip(request)
    if _limited(f"marts_submit:{ip}", _SUBMIT_PER_IP_PER_HOUR, 3600) or _limited(
        f"marts_submit_email:{address.lower()}", _SUBMIT_PER_EMAIL_PER_DAY, 86400
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"X-Error-Code": "MARTS_SUBMIT_RATE_LIMITED"},
        )

    try:
        sub = store.build_submission(
            email=address,
            brief=brief,
            pieces=pieces,
            sizes=sizes,
            boards=boards,
            references_for=references_for,
            photo_count=len(references),
            hook=hook,
            placement=placement,
            utm=utm,
            parsed=parsed,
        )
        # Read and re-encode every photo before writing anything: a bad image is the
        # person's to fix (422), not a half-saved submission.
        photos: list[bytes] = []
        for upload in references:
            data = await upload.read(store.MAX_PHOTO_BYTES + 1)
            photos.append(await asyncio.to_thread(store.normalize_photo, data))
    except store.IntakeError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None

    submission_id = str(uuid.uuid4())
    try:
        marts: list[dict[str, Any]] = await asyncio.to_thread(store.save_submission, sub, submission_id, photos)
    except Exception:
        logger.error(f"[MART_INTAKE] could not store submission {submission_id}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="We couldn't save that just now. Please try again.",
            headers={"X-Error-Code": "MARTS_WRITE_FAILED"},
        ) from None

    logger.info(
        f"[MART_INTAKE] submission={submission_id} marts={len(marts)} lines={len(sub.lines)} "
        f"photos={len(photos)} boards={len(sub.boards)} hook={sub.hook} "
        # Which source the rate limit keyed on. "peer" in production means the proxy header
        # is missing and every visitor shares one limit — see the module docstring.
        f"ip_source={'xff' if request.headers.get('x-forwarded-for') else 'peer'}"
    )
    background.add_task(notify.alert_founders, submission_id, sub, marts, len(photos))
    return {"success": True, "data": {"submission_id": submission_id, "marts": marts}}


@router.get("/{mart_id}", response_model=ApiResponse)
async def get_mart(
    mart_id: uuid.UUID,
    request: Request,
    response: Response,
    x_mart_token: str | None = Header(None),
):
    """A delivered mart, for whoever holds its magic link. Every miss is the same 404."""
    if _limited(f"marts_view:{client_ip(request)}", _VIEW_PER_IP_PER_HOUR, 3600):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"X-Error-Code": "MARTS_VIEW_RATE_LIMITED"},
        )
    try:
        mart = await asyncio.to_thread(view.get_delivered, str(mart_id), x_mart_token)
    except review.NotFound:
        raise HTTPException(
            status_code=404,
            detail="This link doesn't work. Check the email we sent, or reply to it and we'll help.",
            headers={"X-Error-Code": "MART_NOT_FOUND", "Cache-Control": "no-store"},
        ) from None
    # The token is a credential; keep the answer out of every cache.
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return {"success": True, "data": mart}
