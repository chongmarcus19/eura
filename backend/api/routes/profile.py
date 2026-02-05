"""
Styling Profile routes for Mira API.
Handles user style dials, color palette, and favorite colors.
"""

from fastapi import APIRouter, HTTPException, status, Depends
from typing import Dict, Any, List
import logging

from api.schemas import ApiResponse
from api.auth import get_current_user, rate_limiter
from api.models import UserModel
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/profile", tags=["Styling Profile"])

# Initialize model
user_model = UserModel()


# Request/Response Schemas
class StyleDialsResponse(BaseModel):
    """Response schema for style dials"""
    style_dials: Dict[str, float] = Field(..., description="5 style dial values (0-10 scale)")
    dials_source: str = Field(..., description="Source of dials: pinterest, manual, default, feedback")
    dials_initialized_at: str | None = Field(None, description="When dials were last initialized")
    outfit_feedback_count: int = Field(..., description="Number of feedback events collected")


class UpdateStyleDialsRequest(BaseModel):
    """Request schema for updating style dials"""
    structured_relaxed: float = Field(..., ge=0, le=10)
    minimal_maximal: float = Field(..., ge=0, le=10)
    quiet_loud: float = Field(..., ge=0, le=10)
    classic_experimental: float = Field(..., ge=0, le=10)
    contrast: float = Field(..., ge=0, le=10)


class ColorPaletteResponse(BaseModel):
    """Response schema for color palette"""
    season: str | None = None
    best_colors: List[str] = []
    avoid_colors: List[str] = []
    undertone: str | None = None
    analyzed_at: str | None = None


class UpdateColorPaletteRequest(BaseModel):
    """Request schema for updating color palette"""
    season: str | None = None
    best_colors: List[str] = []
    avoid_colors: List[str] = []
    undertone: str | None = None
    analyzed_at: str | None = None


class ColorsILikeResponse(BaseModel):
    """Response schema for favorite colors"""
    colors: List[str] = []


class UpdateColorsILikeRequest(BaseModel):
    """Request schema for updating favorite colors"""
    colors: List[str] = Field(..., description="List of color names")


# Endpoints

@router.get("/style-dials", response_model=ApiResponse)
async def get_style_dials(current_user: Dict = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Get user's style dials.
    
    Returns the 5 style dials with their current values, source, and metadata.
    """
    try:
        user_id = current_user["id"]
        dials_data = user_model.get_style_dials(user_id)
        
        if not dials_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )
        
        return {
            "success": True,
            "data": dials_data,
            "message": "Style dials retrieved successfully"
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting style dials: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve style dials"
        )


@router.put("/style-dials", response_model=ApiResponse)
async def update_style_dials(
    request: UpdateStyleDialsRequest,
    current_user: Dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Update user's style dials manually.
    
    Allows users to manually adjust their style preferences.
    Source will be set to 'manual'.
    """
    # Rate limiting: 30 requests per minute per user
    user_id = current_user["id"]
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"profile_update:{user_id}", limit=30, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many profile update requests",
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time)
            }
        )
    
    try:
        user_id = current_user["id"]
        
        dials = {
            "structured_relaxed": request.structured_relaxed,
            "minimal_maximal": request.minimal_maximal,
            "quiet_loud": request.quiet_loud,
            "classic_experimental": request.classic_experimental,
            "contrast": request.contrast
        }
        
        success = user_model.update_style_dials(
            user_id=user_id,
            dials=dials,
            source='manual'
        )
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )
        
        # Get updated dials
        updated_dials = user_model.get_style_dials(user_id)
        
        return {
            "success": True,
            "data": updated_dials,
            "message": "Style dials updated successfully"
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating style dials: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update style dials"
        )


@router.get("/color-palette", response_model=ApiResponse)
async def get_color_palette(current_user: Dict = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Get user's color palette from selfie analysis.
    
    Returns their personal color season, best colors, and colors to avoid.
    """
    try:
        user_id = current_user["id"]
        palette = user_model.get_color_palette(user_id)
        
        if not palette:
            return {
                "success": True,
                "data": None,
                "message": "No color palette found. Complete color analysis to set one."
            }
        
        return {
            "success": True,
            "data": palette,
            "message": "Color palette retrieved successfully"
        }
    
    except Exception as e:
        logger.error(f"Error getting color palette: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve color palette"
        )


@router.put("/color-palette", response_model=ApiResponse)
async def update_color_palette(
    request: UpdateColorPaletteRequest,
    current_user: Dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Update user's color palette.
    
    Typically called after completing the color analyzer tool.
    """
    # Rate limiting: 30 requests per minute per user
    user_id = current_user["id"]
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"profile_update:{user_id}", limit=30, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many profile update requests",
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time)
            }
        )
    
    try:
        user_id = current_user["id"]
        
        palette = {
            "season": request.season,
            "best_colors": request.best_colors,
            "avoid_colors": request.avoid_colors,
            "undertone": request.undertone,
            "analyzed_at": request.analyzed_at
        }
        
        # Use 'manual' source for API updates, 'webcam_analysis' will be set by color analyzer
        success = user_model.update_color_palette(user_id, palette, source='manual')
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )
        
        return {
            "success": True,
            "data": palette,
            "message": "Color palette updated successfully"
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating color palette: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update color palette"
        )


@router.get("/colors-i-like", response_model=ApiResponse)
async def get_colors_i_like(current_user: Dict = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Get user's manually selected favorite colors.
    
    This is separate from their color palette (biological fit) - 
    these are colors they personally like.
    """
    try:
        user_id = current_user["id"]
        colors = user_model.get_colors_i_like(user_id)
        
        return {
            "success": True,
            "data": {"colors": colors or []},
            "message": "Favorite colors retrieved successfully"
        }
    
    except Exception as e:
        logger.error(f"Error getting favorite colors: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve favorite colors"
        )


@router.put("/colors-i-like", response_model=ApiResponse)
async def update_colors_i_like(
    request: UpdateColorsILikeRequest,
    current_user: Dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Update user's manually selected favorite colors.
    
    User can pick any colors they like wearing.
    """
    # Rate limiting: 30 requests per minute per user
    user_id = current_user["id"]
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"profile_update:{user_id}", limit=30, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many profile update requests",
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_time)
            }
        )
    
    try:
        user_id = current_user["id"]
        
        success = user_model.update_colors_i_like(user_id, request.colors)
        
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )
        
        return {
            "success": True,
            "data": {"colors": request.colors},
            "message": "Favorite colors updated successfully"
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating favorite colors: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update favorite colors"
        )


@router.get("/complete", response_model=ApiResponse)
async def get_complete_profile(current_user: Dict = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Get complete styling profile (admin/demo endpoint).
    
    Returns all styling profile data in one response:
    - Style dials
    - Color palette
    - Favorite colors
    """
    try:
        user_id = current_user["id"]
        
        dials_data = user_model.get_style_dials(user_id)
        color_palette = user_model.get_color_palette(user_id)
        favorite_colors = user_model.get_colors_i_like(user_id)
        
        return {
            "success": True,
            "data": {
                "user_id": user_id,
                "style_dials": dials_data,
                "color_palette": color_palette,
                "colors_i_like": favorite_colors or []
            },
            "message": "Complete profile retrieved successfully"
        }
    
    except Exception as e:
        logger.error(f"Error getting complete profile: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve complete profile"
        )
