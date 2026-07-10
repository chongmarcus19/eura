"""
Styling Profile routes for Mira API.
Handles the user's color palette (selfie-derived seasonal colors).

Note: the manual style-dial / colors-i-like pickers and the /complete
aggregate + duplicate /color-palette/analyze endpoints were removed in the
convergence cleanup (board #313 item 3) — Eura learns taste through
conversation, not manual pickers. Selfie color analysis lives on the
dedicated /color-analysis router; these two routes only read/write the
persisted palette (the post-onboarding bridge + onboarding flow call them).
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from api.auth import get_current_user, rate_limiter
from api.models import UserModel
from api.schemas import ApiResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/profile", tags=["Styling Profile"])

# Initialize model
user_model = UserModel()


# Request/Response Schemas
class ColorPaletteResponse(BaseModel):
    """Response schema for color palette"""

    season: str | None = None
    best_colors: list[str] = []
    avoid_colors: list[str] = []
    undertone: str | None = None
    analyzed_at: str | None = None


class UpdateColorPaletteRequest(BaseModel):
    """Request schema for updating color palette"""

    season: str | None = None
    best_colors: list[str] = []
    avoid_colors: list[str] = []
    undertone: str | None = None
    analyzed_at: str | None = None


# Endpoints


@router.get("/color-palette", response_model=ApiResponse)
async def get_color_palette(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Get user's color palette from selfie analysis.

    Returns their personal color season, best colors, and colors to avoid.
    """
    try:
        user_id = current_user["user_id"]
        palette = user_model.get_color_palette(user_id)

        if not palette:
            return {
                "success": True,
                "data": None,
                "message": "No color palette found. Complete color analysis to set one.",
            }

        return {"success": True, "data": palette, "message": "Color palette retrieved successfully"}

    except Exception as e:
        logger.error(f"Error getting color palette: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to retrieve color palette"
        )


@router.put("/color-palette", response_model=ApiResponse)
async def update_color_palette(
    request: UpdateColorPaletteRequest, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Update user's color palette.

    Typically called after completing the color analyzer tool.
    """
    # Rate limiting: 30 requests per minute per user
    user_id = current_user["user_id"]
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"profile_update:{user_id}", limit=30, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many profile update requests",
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_time)},
        )

    try:
        user_id = current_user["user_id"]

        palette = {
            "season": request.season,
            "best_colors": request.best_colors,
            "avoid_colors": request.avoid_colors,
            "undertone": request.undertone,
            "analyzed_at": request.analyzed_at,
        }

        # Use 'manual' source for API updates, 'webcam_analysis' will be set by color analyzer
        success = user_model.update_color_palette(user_id, palette, source="manual")

        if not success:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

        # Also mark onboarding step as completed (manual selection counts)
        user_model.set_color_palette_completed(user_id)

        return {"success": True, "data": palette, "message": "Color palette updated successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating color palette: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update color palette")
