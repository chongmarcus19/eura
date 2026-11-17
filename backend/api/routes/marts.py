"""Web mart intake: the endpoints behind eura.style/make.

POST /marts/parse   JSON {lines: [str]} -> {lines: [{kind, facts, question}], groups}
POST /marts         multipart form -> one submission, one mart per line-group
GET  /marts/{id}    X-Mart-Token header -> a delivered mart's approved finds (eura.style/m/)
/marts/pinterest/*  "Connect Pinterest" on /make: start, callback, status, boards (pinterest_link.py)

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
import base64
import hashlib
import html
import logging
import uuid
from typing import Literal, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, EmailStr, TypeAdapter, ValidationError, field_validator

from api.auth import rate_limiter
from api.schemas import ApiResponse
from services.mart_intake import notify, parse, pinterest_link, review, store, view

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
    pinterest: str | None = Form(None),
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
            pinterest=pinterest,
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
        f"photos={len(photos)} boards={len(sub.boards)} connected_boards={len(sub.picked_boards)} hook={sub.hook} "
        # Which source the rate limit keyed on. "peer" in production means the proxy header
        # is missing and every visitor shares one limit — see the module docstring.
        f"ip_source={'xff' if request.headers.get('x-forwarded-for') else 'peer'}"
    )
    background.add_task(notify.alert_founders, submission_id, sub, marts, len(photos))
    if sub.picked_refs and sub.pinterest_state:
        background.add_task(pinterest_link.attach_board_pins, sub.pinterest_state, sub.picked_refs)
    return {"success": True, "data": {"submission_id": submission_id, "marts": marts}}


class CustomerFeedback(BaseModel):
    message: str


class CustomerUpdates(BaseModel):
    enabled: bool


class EngagementEvent(BaseModel):
    event_type: Literal["view", "click"]
    item_id: uuid.UUID | None = None
    is_internal: bool = False


@router.post("/{mart_id}/engagement", response_model=ApiResponse)
async def customer_engagement(
    mart_id: uuid.UUID, body: EngagementEvent, request: Request, x_mart_token: str | None = Header(None)
):
    if _limited(f"marts_engagement:{client_ip(request)}", 600, 3600):
        raise HTTPException(status_code=429, detail="Too many requests.")
    if (body.event_type == "click") != (body.item_id is not None):
        raise HTTPException(status_code=422, detail="Invalid engagement event.")
    try:
        await asyncio.to_thread(
            view.record_engagement,
            str(mart_id),
            x_mart_token,
            body.event_type,
            str(body.item_id) if body.item_id else None,
            body.is_internal,
        )
    except review.NotFound:
        raise HTTPException(status_code=404, detail="This link doesn't work.") from None
    return {"success": True, "data": {}}


@router.post("/{mart_id}/feedback", response_model=ApiResponse)
async def customer_feedback(
    mart_id: uuid.UUID, body: CustomerFeedback, request: Request, x_mart_token: str | None = Header(None)
):
    if _limited(f"marts_feedback:{client_ip(request)}", 60, 3600):
        raise HTTPException(status_code=429, detail="Too many requests.")
    message = body.message.strip()
    if not 1 <= len(message) <= 1000:
        raise HTTPException(status_code=422, detail="Enter feedback of up to 1000 characters.")
    try:
        await asyncio.to_thread(view.update_customer_mart, str(mart_id), x_mart_token, message=message)
    except review.NotFound:
        raise HTTPException(status_code=404, detail="This link doesn't work.") from None
    return {"success": True, "data": {}}


@router.put("/{mart_id}/updates", response_model=ApiResponse)
async def customer_updates(
    mart_id: uuid.UUID, body: CustomerUpdates, request: Request, x_mart_token: str | None = Header(None)
):
    if _limited(f"marts_updates:{client_ip(request)}", 60, 3600):
        raise HTTPException(status_code=429, detail="Too many requests.")
    try:
        await asyncio.to_thread(view.update_customer_mart, str(mart_id), x_mart_token, updates_enabled=body.enabled)
    except review.NotFound:
        raise HTTPException(status_code=404, detail="This link doesn't work.") from None
    return {"success": True, "data": {"enabled": body.enabled}}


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


# ---------------------------------------------------------------- Connect Pinterest

_PINTEREST_START_PER_IP_PER_HOUR = 30
_PINTEREST_READ_PER_IP_PER_HOUR = 600  # status is polled every ~2s while the popup is open
_SITE = "https://eura.style"


class PinterestStart(BaseModel):
    mode: str = "popup"
    return_to: str = "page"


def _pinterest_limit(request: Request, kind: str, limit: int) -> None:
    if _limited(f"marts_pinterest_{kind}:{client_ip(request)}", limit, 3600):
        raise HTTPException(status_code=429, detail="Too many requests. Please try again later.")


@router.post("/pinterest/start", response_model=ApiResponse)
async def pinterest_start(body: PinterestStart, request: Request, response: Response):
    """Begin an anonymous Pinterest link. The browser keeps `state`; Pinterest gets the URL."""
    _pinterest_limit(request, "start", _PINTEREST_START_PER_IP_PER_HOUR)
    try:
        data = await asyncio.to_thread(pinterest_link.start, body.mode, body.return_to)
    except ValueError:
        raise HTTPException(status_code=422, detail="Unknown mode.") from None
    except pinterest_link.LinkUnavailable:
        raise HTTPException(status_code=503, detail="Pinterest isn't available right now.") from None
    response.headers["Cache-Control"] = "no-store"
    return {"success": True, "data": data}


# The page Pinterest sends the popup back to. It tells the form (postMessage, a fast path;
# the form also polls /status because Pinterest's COOP can sever window.opener) and
# closes. No user data is rendered: only the status enum, via a data attribute.
_CALLBACK_SCRIPT = (
    "(function(){var s=document.body.getAttribute('data-status');"
    "try{if(window.opener){window.opener.postMessage({type:'eura-pinterest',status:s},'" + _SITE + "');}}catch(e){}"
    "setTimeout(function(){window.close();},400);})();"
)
_CALLBACK_SCRIPT_HASH = base64.b64encode(hashlib.sha256(_CALLBACK_SCRIPT.encode()).digest()).decode()
_CALLBACK_TEXT = {
    "connected": "Pinterest is connected. You can close this window and pick your boards.",
    "denied": "Pinterest wasn't connected. You can close this window; your form is still there.",
    "failed": "Something went wrong connecting Pinterest. Close this window and try again, or paste a board link.",
}


def _callback_page(outcome: str) -> HTMLResponse:
    text = _CALLBACK_TEXT.get(outcome, _CALLBACK_TEXT["failed"])
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Eura</title>'
        "<style>body{font-family:system-ui,sans-serif;background:#F3EFE6;color:#171612;margin:0;"
        "display:grid;place-items:center;min-height:100vh;padding:24px;text-align:center}</style></head>"
        f'<body data-status="{html.escape(outcome)}"><p>{html.escape(text)}</p>'
        f"<script>{_CALLBACK_SCRIPT}</script></body></html>"
    )
    return HTMLResponse(
        page,
        headers={
            "Content-Security-Policy": f"default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{_CALLBACK_SCRIPT_HASH}'; base-uri 'none'",
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex",
        },
    )


@router.get("/pinterest/callback", include_in_schema=False)
async def pinterest_callback(
    state: str | None = Query(None), code: str | None = Query(None), error: str | None = Query(None)
):
    try:
        result = await pinterest_link.complete(state, code, error)
    except pinterest_link.LinkNotFound:
        return _callback_page("failed")
    if result["mode"] == "redirect":
        # The popup was blocked, so the whole page went to Pinterest: send it back to the
        # form, which restores its draft and finishes from there.
        path = "/make/" if result["return_to"] == "page" else "/"
        anchor = "" if result["return_to"] == "page" else "#make"
        return RedirectResponse(f"{_SITE}{path}?pinterest={result['status']}{anchor}", status_code=303)
    return _callback_page(result["status"])


@router.get("/pinterest/status", response_model=ApiResponse)
async def pinterest_status(request: Request, response: Response, x_pinterest_state: str | None = Header(None)):
    _pinterest_limit(request, "read", _PINTEREST_READ_PER_IP_PER_HOUR)
    try:
        value = await asyncio.to_thread(pinterest_link.status, x_pinterest_state)
    except pinterest_link.LinkNotFound:
        raise HTTPException(status_code=404, detail="That Pinterest link has expired. Connect again.") from None
    response.headers["Cache-Control"] = "no-store"
    return {"success": True, "data": {"status": value}}


@router.get("/pinterest/boards", response_model=ApiResponse)
async def pinterest_boards(request: Request, response: Response, x_pinterest_state: str | None = Header(None)):
    _pinterest_limit(request, "read", _PINTEREST_READ_PER_IP_PER_HOUR)
    try:
        data = await pinterest_link.list_boards(x_pinterest_state)
    except pinterest_link.LinkNotFound:
        raise HTTPException(status_code=404, detail="That Pinterest link has expired. Connect again.") from None
    except Exception as e:
        logger.warning(f"[MART_PINTEREST] listing boards failed: {type(e).__name__}: {e}")
        raise HTTPException(status_code=502, detail="Couldn't load your boards from Pinterest.") from None
    response.headers["Cache-Control"] = "no-store"
    return {"success": True, "data": data}
