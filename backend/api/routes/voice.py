"""Voice transport credentials — audit S5.

One endpoint: hand an authenticated phone a short-lived Hume EVI access token so
the raw account key never ships inside the app bundle. See
services/hume/access_token.py for why and how.

Deliberately its own router rather than an addition to api/routes/hume.py: that
file is the production CLM endpoint and WebSocket sidecar, and this has nothing
to do with either — it is called over plain HTTPS before any socket exists.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from api.auth import get_current_user
from services.hume.access_token import HumeTokenError, get_access_token
from services.voice.voice_ticket import mint_voice_ticket

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/voice", tags=["Voice"])


class VoicePrepareRequest(BaseModel):
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


def _prepare_enabled() -> bool:
    """On by default. Set EURA_VOICE_PREPARE_ENABLED=false to disable the endpoint."""
    return os.getenv("EURA_VOICE_PREPARE_ENABLED", "true").strip().lower() in {"1", "true", "yes"}


@router.get("/hume-token")
async def hume_token(force_refresh: bool = False, current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """Mint (or reuse) a Hume EVI access token for the calling user.

    Authenticated on purpose: an open endpoint here would hand anyone the
    ability to run sessions on our Hume account, which is most of what shipping
    the raw key cost us in the first place.

    The token itself is account-scoped rather than per-user — Hume's
    client-credentials flow has no notion of our users — so callers share one
    cached token until it nears expiry.

    Args:
        force_refresh: ask for a fresh token even if the cached one looks live.
            The client sets this after Hume rejects a socket, which is the only
            case where our cached expiry is provably wrong.

    RATE LIMITING — audit K5, and read what it does NOT do.

    The token handed out here is ACCOUNT-scoped, not user-scoped, and it is the same
    cached value for every caller. So a limit on this endpoint does not stop an
    authenticated user from obtaining a credential that runs sessions on our Hume
    account — ONE call is enough, and registration is open. Anyone who reads this
    expecting the limit to close that hole will be wrong.

    What it does do is cap the two things that are actually per-call: `force_refresh`
    triggers a real OAuth2 mint against Hume, so it is bounded tightly; and scripted
    hammering of the cached path is bounded loosely. The exposure itself cannot be
    closed here — it needs either a narrower Hume-side scope (open question with the
    vendor) or terminating the EVI socket server-side, which would put a hop in front
    of the most latency-sensitive path in the product.
    """
    from api.auth import rate_limiter  # lazy: api/auth.py is do-not-modify-without-asking

    user_id_for_limit = current_user["user_id"]
    limit, window = (5, 60) if force_refresh else (20, 60)
    bucket = "voice_token_refresh" if force_refresh else "voice_token"
    is_limited, _, _ = rate_limiter._mem_check(f"{bucket}:{user_id_for_limit}", limit=limit, window_seconds=window)
    if is_limited:
        logger.warning("[RATE] hume-token limit hit for user=%s force_refresh=%s", user_id_for_limit, force_refresh)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many voice token requests",
            headers={"X-Error-Code": "VOICE_TOKEN_RATE_LIMITED"},
        )

    try:
        token, expires_in = get_access_token(force_refresh=force_refresh)
    except HumeTokenError as e:
        logger.error(f"Hume token mint failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Voice service unavailable",
            headers={"X-Error-Code": "HUME_TOKEN_UNAVAILABLE"},
        ) from e

    user_id = current_user["user_id"]
    voice_ticket, ticket_expires_in = mint_voice_ticket(user_id)

    return {
        "success": True,
        "data": {
            "access_token": token,
            "expires_in": expires_in,
            "voice_ticket": voice_ticket,
            "voice_ticket_expires_in": ticket_expires_in,
        },
        "error": None,
    }


@router.post("/prepare")
async def prepare_voice(
    request: VoicePrepareRequest | None = None,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Warm user-specific coaching state without opening voice or writing history."""
    if not _prepare_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Voice preparation disabled",
            headers={"X-Error-Code": "VOICE_PREPARE_DISABLED"},
        )

    from api.routes.hume import prepare_voice_controller
    from services.voice.preparation import registry
    from services.voice.warmkeeper import warm_coaching_if_cold

    # Round 2 (L2): the app calls prepare on open, which is exactly when the coaching core
    # should be in the prompt cache. Fire-and-forget and throttled; never delays prepare.
    warm_coaching_if_cold()

    user_id = current_user["user_id"]
    location = None
    if request and request.latitude is not None and request.longitude is not None:
        location = f"{request.latitude:.4f},{request.longitude:.4f}"
    started = time.monotonic()
    try:
        entry, outcome = await registry.prepare(
            user_id,
            lambda: prepare_voice_controller(user_id, location=location),
        )
    except Exception as exc:
        logger.warning("[VOICE_PREPARE] outcome=error user=%s error=%s", user_id, type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Voice preparation unavailable",
            headers={"X-Error-Code": "VOICE_PREPARE_FAILED"},
        ) from exc

    logger.info(
        "[VOICE_PREPARE] outcome=%s user=%s instance=%s latency_ms=%.1f manifest=%s",
        outcome,
        user_id,
        entry.instance_id,
        (time.monotonic() - started) * 1000,
        entry.manifest,
    )
    return {
        "success": True,
        "data": {
            "outcome": outcome,
            "expires_in": max(0, round(entry.expires_at - time.monotonic())),
            "instance_id": entry.instance_id,
        },
        "error": None,
    }
