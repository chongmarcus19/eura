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
    """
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
