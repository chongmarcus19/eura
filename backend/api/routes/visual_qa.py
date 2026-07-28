"""Twilio MMS webhook for the founders' visual-QA pipeline.

POST /api/visual-qa/ingest receives Twilio's form-encoded MMS notification, validates
the request signature, and kicks the pipeline (services/visual_qa_service) off as a
background task. Twilio retries any webhook that doesn't answer within ~15s, and a
full evaluation takes far longer than that — so this route ALWAYS answers immediately
and the work happens after the response, hume-style fire-and-forget.

This endpoint speaks TwiML (XML), not the iOS ApiResponse contract — its only client
is Twilio. Auth is the Twilio request signature, not a JWT: the sender is a phone,
not an app session. Unknown numbers are dropped without processing.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import os

from fastapi import APIRouter, Request, Response

from services import visual_qa_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/visual-qa", tags=["Visual QA"])

# Strong refs so fire-and-forget tasks aren't garbage-collected mid-run
# (same pattern as hume.py's session-end tasks).
_bg_tasks: set[asyncio.Task] = set()

# One-time visibility into which URL signatures validate against — a wrong
# VISUAL_QA_WEBHOOK_URL behind the Railway proxy 403s every request and looks
# like Twilio is broken (CD #341 go-live note).
_url_logged = False


def _twiml(message: str = "") -> Response:
    body = f"<Message>{message}</Message>" if message else ""
    xml = f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>'
    return Response(content=xml, media_type="application/xml")


def validate_twilio_signature(url: str, params: dict[str, str], signature: str, auth_token: str) -> bool:
    """Twilio's documented scheme: base64(HMAC-SHA1(token, url + sorted(key+value)))."""
    if not auth_token or not signature:
        return False
    payload = url + "".join(k + params[k] for k in sorted(params))
    expected = base64.b64encode(hmac.new(auth_token.encode(), payload.encode("utf-8"), hashlib.sha1).digest()).decode()
    return hmac.compare_digest(expected, signature)


def _enabled() -> bool:
    return os.getenv("VISUAL_QA_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


@router.post("/ingest")
async def ingest_visual_qa(request: Request) -> Response:
    if not _enabled():
        # 200 + empty TwiML: a disabled pipeline shouldn't make Twilio retry or error.
        return _twiml()

    form = await request.form()
    params = {k: str(v) for k, v in form.items()}

    # Twilio signs the PUBLIC url it called. Behind Railway's proxy request.url can
    # differ (scheme/host), so an explicit override wins when set.
    override = os.getenv("VISUAL_QA_WEBHOOK_URL", "").strip()
    url = override or str(request.url)
    global _url_logged
    if not _url_logged:
        _url_logged = True
        source = "VISUAL_QA_WEBHOOK_URL override" if override else "request.url (no override set)"
        logger.info(f"[VISUAL_QA] validating Twilio signatures against {url!r} (source: {source})")
    signature = request.headers.get("X-Twilio-Signature", "")
    if not validate_twilio_signature(url, params, signature, os.getenv("TWILIO_AUTH_TOKEN", "")):
        logger.warning(f"[VISUAL_QA] rejected request: bad/missing Twilio signature (validated against {url!r})")
        return Response(content="forbidden", status_code=403)

    sender_phone = params.get("From", "")
    founder = visual_qa_service.founder_for(sender_phone)
    if founder is None:
        logger.warning(f"[VISUAL_QA] MMS from unknown number {sender_phone!r} — dropped")
        return _twiml()

    try:
        num_media = int(params.get("NumMedia", "0"))
    except ValueError:
        num_media = 0
    media = [
        (params[f"MediaUrl{i}"], params.get(f"MediaContentType{i}", "image/jpeg"))
        for i in range(num_media)
        if params.get(f"MediaUrl{i}")
    ]
    if not media:
        return _twiml("No image found — text a photo and I'll get Eura's take.")

    task = asyncio.create_task(
        visual_qa_service.process_inbound_mms(sender=founder, media=media, body=params.get("Body", "").strip())
    )
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)

    plural = "them" if len(media) > 1 else "it"
    return _twiml(f"Got it — Eura's looking at {plural} now.")
