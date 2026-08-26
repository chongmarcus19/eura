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
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from api.auth import get_current_user
from services.hume.access_token import HumeTokenError, get_access_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/voice", tags=["Voice"])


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

    return {
        "success": True,
        "data": {"access_token": token, "expires_in": expires_in},
        "error": None,
    }
