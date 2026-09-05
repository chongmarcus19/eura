"""
Style Signals & Taste Profile API Routes.

Source-agnostic endpoints for managing style signals and computing taste profiles.
Works with signals from any source (Pinterest onboarding or direct uploads).

Endpoints:
- GET  /style/signals      — List user's signals (with base64 thumbnails)
- POST /style/signals      — Upload reference image → extract → store
- DELETE /style/signals/:id — Remove a signal
- GET  /style/profile      — Canonical taste profile (from all signals + closet)
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from api.auth import get_current_user, rate_limiter
from api.models import SIGNAL_CAP_PER_USER, StyleSignalModel
from services.pinterest.profile_computer import compute_taste_profile
from services.pinterest.signal_extractor import (
    compress_thumbnail,
    extract_signal_attributes,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/style", tags=["Style Signals & Profile"])


# =============================================================================
# Routes
# =============================================================================


@router.get("/signals")
async def list_signals(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    List all style signals for the current user.

    Returns signals ordered newest-first, each with:
    - signal_id, source, pin_id, attributes, created_at
    - thumbnail (base64-encoded data URI if available)
    """
    user_id = current_user["user_id"]

    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    signal_model = StyleSignalModel(db)

    signals = signal_model.get_signals_for_user(user_id, include_thumbnail=True)
    count = signal_model.count_signals_for_user(user_id)

    return {
        "success": True,
        "data": {
            "signals": signals,
            "count": count,
            "cap": SIGNAL_CAP_PER_USER,
        },
        "error": None,
    }


@router.post("/signals", status_code=status.HTTP_201_CREATED)
async def upload_signal(
    file: UploadFile = File(..., description="Reference image (JPEG/PNG)"),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Upload a reference image and create a style signal.

    The image is:
    1. Analyzed by GPT-4V to extract style attributes
    2. Compressed to a 100x100 JPEG thumbnail
    3. Stored as a style_signal with source='upload'

    Enforces the 50-signal cap. Returns 409 if cap is reached.
    """
    user_id = current_user["user_id"]

    # UNPACK. `is_rate_limited` returns (is_limited, remaining, reset) and a
    # populated tuple is always truthy, so testing the call directly limited every
    # upload on the first request — this endpoint has been returning 429 to
    # everyone since the limiter landed.
    is_limited, _, _ = rate_limiter.is_rate_limited(f"signal_upload:{user_id}", 10, 60)
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many uploads — please wait a moment.",
        )

    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    signal_model = StyleSignalModel(db)

    # Check cap before processing
    current_count = signal_model.count_signals_for_user(user_id)
    if current_count >= SIGNAL_CAP_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You've hit your {SIGNAL_CAP_PER_USER}-signal limit. Remove some to add new ones.",
        )

    # Read image data — cap at 10 MB to prevent oversized uploads from
    # reaching GPT-4V (which bills per image token).
    _MAX_SIGNAL_IMAGE_BYTES = 10 * 1024 * 1024
    image_data = await file.read()
    if not image_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty file uploaded.",
        )
    if len(image_data) > _MAX_SIGNAL_IMAGE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Image too large (max 10 MB).",
        )

    # Validate file type
    content_type = file.content_type or ""
    if not content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only image files (JPEG, PNG) are accepted.",
        )

    # Extract attributes via GPT-4V
    attributes = await extract_signal_attributes(image_data)
    if attributes is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Could not extract style attributes from this image. Try a clearer fashion photo.",
        )

    # Compress thumbnail
    try:
        thumbnail = compress_thumbnail(image_data)
    except Exception:
        thumbnail = None

    # Store signal
    result = signal_model.create_signal(
        user_id=user_id,
        source="upload",
        attributes=attributes,
        thumbnail=thumbnail,
    )

    if result is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Signal cap reached ({SIGNAL_CAP_PER_USER}).",
        )

    logger.info(f"[Style Signal] Upload stored for user {user_id[:8]}: {result['signal_id']}")

    return {
        "success": True,
        "data": result,
    }


@router.delete("/signals/{signal_id}")
async def delete_signal(
    signal_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Delete a style signal by ID. Only the owning user can delete."""
    user_id = current_user["user_id"]

    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    signal_model = StyleSignalModel(db)

    deleted = signal_model.delete_signal(user_id, signal_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Signal not found or already deleted.",
        )

    logger.info(f"[Style Signal] Deleted {signal_id} for user {user_id[:8]}")
    return {"success": True, "data": {"signal_id": signal_id}, "error": None}


@router.get("/profile")
async def get_taste_profile(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Canonical taste profile endpoint.

    Computes a unified profile from ALL style signals (Pinterest + uploads)
    and closet data, using dynamic weighting:
        signal_weight = min(0.4, signal_count / (signal_count + closet_count))

    Returns:
    {
        "summary": str,
        "colors": [{"name": str, "count": int}, ...],
        "vibes": [{"name": str, "percentage": int}, ...],
        "formality": {"min": int, "max": int, "avg": float},
        "stats": {"closet_items": int, "signal_count": int},
    }
    """
    user_id = current_user["user_id"]

    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()

    profile = compute_taste_profile(user_id, db)

    return {
        "success": True,
        "data": profile,
    }
