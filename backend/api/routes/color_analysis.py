"""
Color analysis API route with tiered selfie grading gate.

Tiered flow:
  1. Client uploads selfie image (multipart/form-data)
  2. selfie_grader runs fast checks (~50ms), returns RED/YELLOW/GREEN tier
  3. RED  -> return rejection guidance immediately (no LLM cost)
  4. YELLOW/GREEN -> run color analysis LLM call (~7s)
  5. Apply confidence adjustments from grading
  6. YELLOW or low confidence -> include alternative season + retake nudge
"""

import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from api.auth import get_current_user, rate_limiter
from api.models import UserModel
from api.schemas import ApiResponse
from services.color_analysis.selfie_grader import (
    CAPTURE_GUIDANCE,
    QUALITY_WARNINGS,
    REJECTION_MESSAGES,
    adjust_analysis_confidence,
    get_alternative_season,
    grade_selfie,
    should_show_dual_palette,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/color-analysis", tags=["Color Analysis"])

user_model = UserModel()


# --- Static season palettes (for dual-palette fallback, no extra LLM call) ---

SEASON_PALETTES = {
    "Bright Spring": ["coral", "turquoise", "bright peach", "cobalt blue", "hot pink", "vivid green"],
    "Light Spring": ["peach", "light coral", "warm beige", "powder blue", "soft lavender", "mint green"],
    "Warm Spring": ["warm coral", "golden yellow", "turquoise", "warm green", "bright apricot", "clear aqua"],
    "Soft Autumn": ["sage", "dusty rose", "soft olive", "warm taupe", "muted teal", "camel"],
    "Warm Autumn": ["rust", "olive green", "mustard", "burnt orange", "warm taupe", "terracotta", "chocolate"],
    "Deep Autumn": ["forest green", "burgundy", "deep teal", "burnt orange", "chocolate", "olive"],
    "Light Summer": ["powder blue", "soft lavender", "light coral", "mint green", "soft pink", "pearl gray"],
    "Soft Summer": ["dusty rose", "soft blue", "muted teal", "sage", "cool taupe", "soft plum"],
    "Cool Summer": ["soft blue", "cool pink", "lavender", "muted teal", "cool gray", "periwinkle"],
    "Cool Winter": ["cobalt blue", "true red", "emerald green", "black", "icy pink", "charcoal"],
    "Deep Winter": ["emerald green", "cobalt blue", "burgundy", "deep teal", "charcoal", "black"],
    "Bright Winter": ["hot magenta", "electric blue", "emerald green", "true red", "icy violet", "black"],
}


def _get_season_colors(season: str) -> list[str]:
    return SEASON_PALETTES.get(season, [])


# --- Endpoints ---


@router.get("/capture-guidance")
async def get_capture_guidance() -> dict[str, Any]:
    """
    Return selfie capture tips to show BEFORE the user takes a photo.
    Call this when the user opens the color analysis screen.
    No auth required - just static guidance.
    """
    return CAPTURE_GUIDANCE


@router.post("/analyze", response_model=ApiResponse)
async def analyze_color(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Tiered flow: grade selfie -> analyze colors -> adjust confidence -> return results.

    Accepts multipart/form-data with a 'file' field containing the selfie image.

    Returns one of:
    - status="rejected" (RED tier) with rejection guidance — no LLM call made
    - status="success" (YELLOW tier) with analysis + quality warnings + retake nudge + dual palette
    - status="success" (GREEN tier) with clean analysis, dual palette only if low confidence
    """
    user_id = current_user["user_id"]

    # Rate limiting: 10 requests per minute (heavier endpoint)
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"color_analyze:{user_id}", limit=10, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many analysis requests. Please wait before trying again.",
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time),
            },
        )

    # Validate file type
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File must be an image (JPEG, PNG, or WebP)",
        )

    # Read file bytes
    image_bytes = await file.read()

    # Reject oversized images (20MB raw)
    if len(image_bytes) > 20 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image too large. Please use an image under 20MB.",
        )

    # -- Step 1: Grade the selfie (fast, ~50ms) --
    grade = grade_selfie(image_bytes, face_detection_fn=None)

    # -- RED tier: unanalyzable, hard reject --
    if grade.is_red:
        rejection_info = REJECTION_MESSAGES.get(
            grade.issue,
            {
                "title": "Photo issue detected",
                "message": "Please try a different photo.",
                "action": "Retake photo",
            },
        )
        return {
            "success": True,
            "data": {
                "status": "rejected",
                "tier": "red",
                "confidence": 0.0,
                "rejection": rejection_info,
            },
            "message": rejection_info["title"],
        }

    # -- YELLOW/GREEN: analyzable, run LLM --
    try:
        from services.computer_vision.color_palette_analyzer import analyze_color_palette

        analysis = analyze_color_palette(image_bytes)
    except RuntimeError as e:
        logger.error(f"Color analysis runtime error: {e}")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Color analysis could not be completed",
        )
    except Exception as e:
        logger.error(f"Color analysis failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Color analysis failed. Please try again.",
        )

    # -- Step 3: Adjust confidence based on image quality --
    raw_confidence = analysis.get("confidence", 0.8)
    adjusted_confidence = adjust_analysis_confidence(raw_confidence, grade)

    # -- Step 4: Build response data --
    analyzed_at = datetime.now(timezone.utc).isoformat()
    response_data: dict[str, Any] = {
        "status": "success",
        "tier": grade.tier.value,
        "season": analysis["season"],
        "undertone": analysis["undertone"],
        "depth": analysis["depth"],
        "chroma": analysis["chroma"],
        "best_colors": analysis["best_colors"],
        "avoid_colors": analysis["avoid_colors"],
        "confidence": adjusted_confidence,
        "reasoning": analysis["reasoning"],
        "quality_note": analysis.get("quality_note", "clean_image"),
        "warnings": grade.warnings,
        "show_dual_palette": False,
        "alternative_season": None,
        "alternative_best_colors": [],
        "analyzed_at": analyzed_at,
    }

    # -- YELLOW tier: add retake nudge --
    if grade.issue and grade.issue in QUALITY_WARNINGS:
        response_data["retake_nudge"] = QUALITY_WARNINGS[grade.issue]["retake_nudge"]

    # -- Step 5: Add dual palette if confidence is low or yellow-tier forced --
    if should_show_dual_palette(adjusted_confidence, grade):
        alt_season = get_alternative_season(analysis["season"])
        response_data["show_dual_palette"] = True
        response_data["alternative_season"] = alt_season
        response_data["alternative_best_colors"] = _get_season_colors(alt_season)

    # -- Step 6: Auto-save to user profile --
    palette_data = {
        "season": analysis["season"],
        "best_colors": analysis["best_colors"],
        "avoid_colors": analysis["avoid_colors"],
        "undertone": analysis["undertone"],
        "depth": analysis["depth"],
        "chroma": analysis["chroma"],
        "analyzed_at": analyzed_at,
    }
    user_model.update_color_palette(user_id, palette_data, source="ai_vision")
    user_model.set_color_palette_completed(user_id)

    logger.info(
        f"Color analysis for user {user_id}: {analysis['season']} "
        f"(tier={grade.tier.value}, raw={raw_confidence:.2f}, "
        f"adjusted={adjusted_confidence:.2f}, dual={response_data['show_dual_palette']})"
    )

    return {
        "success": True,
        "data": response_data,
        "message": "Color palette analyzed successfully",
    }
