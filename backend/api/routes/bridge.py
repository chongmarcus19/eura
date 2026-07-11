"""
Post-Onboarding Bridge API.

The outfit-generation beats (generate / swap / visualize a mock-closet outfit)
were removed when Eura went taste-first — she no longer builds outfits for users.
What remains here is the non-generation support surface the onboarding voice read
still uses: mock-closet image serving and Eura-voice TTS.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from api.auth import decode_token, get_current_user, rate_limiter
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/bridge", tags=["Bridge"])
db = ClosetDatabase()

# Mock closet user — the pre-populated closet used for post-onboarding demos.
MOCK_CLOSET_USER_ID = "53aecb24-7674-4459-9901-82e2e87841e5"


# ---------------------------------------------------------------------------
# Mock-closet item image serving
# ---------------------------------------------------------------------------


@router.get("/items/{item_id}/image")
async def get_bridge_item_image(
    item_id: str,
    token: str = Query(None),
    transparent: bool = Query(False),
    request: Request = None,
):
    """
    Get the display image for a mock closet item.
    Only serves items belonging to the mock closet user — prevents
    bypassing ownership checks on real user items.

    ?transparent=true → returns original PNG with transparent background
    (for editorial outfit card rendering on dark backgrounds).
    """
    # Authenticate
    current_user = None
    tok = token
    if not tok:
        auth_header = request.headers.get("Authorization") if request else None
        if auth_header and auth_header.startswith("Bearer "):
            tok = auth_header.replace("Bearer ", "")
    if tok:
        try:
            payload = decode_token(tok)
            current_user = {"user_id": payload.get("sub")}
        except Exception:
            raise HTTPException(status_code=401, detail="Invalid token")
    if not current_user:
        raise HTTPException(status_code=401, detail="Authentication required")

    item = db.get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")

    # Only serve mock closet items — never bypass ownership for real items
    if str(item["user_id"]) != MOCK_CLOSET_USER_ID:
        raise HTTPException(status_code=403, detail="Access denied")

    # Redirect to S3 if URL available
    if transparent:
        s3_url = item.get("image_url")
    else:
        s3_url = item.get("display_image_url") or item.get("image_url")

    if s3_url:
        from fastapi.responses import RedirectResponse

        return RedirectResponse(url=s3_url, status_code=302)

    # Fallback to DB blobs (legacy items without S3)
    if transparent:
        image_data = db.get_item_image(item_id)
        media_type = "image/png"
    else:
        display = db.get_item_display_image(item_id)
        if display:
            image_data = display
            media_type = "image/jpeg"
        else:
            image_data = db.get_item_image(item_id)
            media_type = "image/png"

    if not image_data:
        raise HTTPException(status_code=404, detail="Image not found")

    return Response(content=bytes(image_data), media_type=media_type)


# ---------------------------------------------------------------------------
# TTS endpoint — synthesize Eura's voice for bridge text
# ---------------------------------------------------------------------------


class BridgeTTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)

    model_config = ConfigDict(populate_by_name=True)


@router.post("/tts")
async def bridge_tts(
    request: BridgeTTSRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Synthesize speech for bridge text using Hume Octave TTS.
    Returns MP3 audio bytes. Used for the dynamic color-insight line
    in the bridge style read — other bridge lines are served from
    bundled pre-rendered audio assets in the app.

    Voice: Eura's voice on Hume (see services.hume.octave.EURA_VOICE_ID).
    Same voice as Live-mode Hume EVI for consistency.
    """
    user_id = current_user["user_id"]

    # Rate limit: 30 per minute
    is_limited, _, _ = rate_limiter.is_rate_limited(f"bridge_tts:{user_id}", limit=30, window_seconds=60)
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many TTS requests",
        )

    # Strip whitespace — min_length=1 catches empty strings but not " "
    clean_text = request.text.strip()
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Text must not be empty or whitespace-only",
        )

    try:
        from services.hume.octave import synthesize_speech

        audio_bytes = await synthesize_speech(clean_text)
        logger.info(f"[BRIDGE:{user_id[:8]}] TTS generated {len(audio_bytes)} bytes for {len(request.text)} chars")

        return Response(content=audio_bytes, media_type="audio/mpeg")

    except ValueError as e:
        # Config or input validation error
        logger.error(f"[BRIDGE:{user_id[:8]}] TTS config error: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[BRIDGE:{user_id[:8]}] TTS error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="TTS generation failed",
        ) from e
