"""
User management routes for Mira API.
Handles user profile operations and style preferences.
"""

from fastapi import APIRouter, HTTPException, status, Depends
from typing import Dict, Any, Optional, List
import logging

from api.schemas import (
    ApiResponse, UpdateProfileRequest, UpdateStyleProfileRequest
)
from api.auth import get_current_user
from api.models import UserModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/user", tags=["User Management"])

# Initialize models
user_model = UserModel()


@router.get("/stats", response_model=ApiResponse)
async def get_stats(current_user: dict = Depends(get_current_user)) -> Dict[str, Any]:
    """Get lightweight user statistics (item count, outfit count)."""
    stats = user_model.get_user_stats(current_user["user_id"])
    return {"success": True, "data": stats}


@router.get("/profile", response_model=ApiResponse)
async def get_profile(current_user: dict = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Get the current user's profile.
    
    Returns complete user information including style profile,
    preferences, and statistics.
    """
    user = user_model.get_user_by_id(current_user["user_id"])
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
            headers={"X-Error-Code": "USER_NOT_FOUND"}
        )
    
    # Get user stats
    stats = user_model.get_user_stats(current_user["user_id"])
    user["stats"] = stats
    
    return {
        "success": True,
        "data": user
    }


@router.put("/profile", response_model=ApiResponse)
async def update_profile(
    request: UpdateProfileRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Update the current user's profile.
    
    Allows updating name, avatar, style profile, and preferences.
    Only provided fields are updated.
    """
    # Prepare update data
    style_profile = None
    if request.style_profile:
        style_profile = {
            "favoriteColors": request.style_profile.favorite_colors,
            "preferredStyles": request.style_profile.preferred_styles,
            "avoidColors": request.style_profile.avoid_colors,
            "bodyType": request.style_profile.body_type,
            "lifestyle": request.style_profile.lifestyle
        }
    
    preferences = None
    if request.preferences:
        preferences = {
            "notifications": request.preferences.notifications,
            "darkMode": request.preferences.dark_mode,
            "language": request.preferences.language,
            "measurementUnit": request.preferences.measurement_unit.value
        }
    
    # Update user
    updated_user = user_model.update_user(
        user_id=current_user["user_id"],
        name=request.name,
        avatar=request.avatar,
        style_profile=style_profile,
        preferences=preferences
    )
    
    if not updated_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
            headers={"X-Error-Code": "USER_NOT_FOUND"}
        )
    
    # Get user stats
    stats = user_model.get_user_stats(current_user["user_id"])
    updated_user["stats"] = stats
    
    logger.info(f"Profile updated for user: {current_user['email']}")
    
    return {
        "success": True,
        "data": updated_user
    }


@router.put("/style-profile", response_model=ApiResponse)
async def update_style_profile(
    request: UpdateStyleProfileRequest,
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Update or create the user's style profile.
    
    Replaces the entire style profile with the provided data.
    """
    style_profile = {
        "favoriteColors": request.favorite_colors,
        "preferredStyles": request.preferred_styles,
        "avoidColors": request.avoid_colors,
        "bodyType": request.body_type,
        "lifestyle": request.lifestyle
    }
    
    updated_user = user_model.update_user(
        user_id=current_user["user_id"],
        style_profile=style_profile
    )
    
    if not updated_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
            headers={"X-Error-Code": "USER_NOT_FOUND"}
        )
    
    logger.info(f"Style profile updated for user: {current_user['email']}")
    
    return {
        "success": True,
        "data": updated_user.get("styleProfile", style_profile)
    }


@router.get("/style-summary", response_model=ApiResponse)
async def get_style_summary(current_user: dict = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Get a comprehensive style summary combining all data sources.
    
    Aggregates data from:
    - Pinterest pins analyzed
    - Saved outfits
    - Closet items
    - Style and color preferences
    - Outfit feedback (likes/saves)
    
    Returns a natural language summary of the user's style profile.
    """
    user_id = current_user["user_id"]
    
    # Get user stats (outfits, items, favorites)
    stats = user_model.get_user_stats(user_id)
    
    # Get Pinterest data from user_style_dna
    from api.models import StyleDNAModel
    style_dna_model = StyleDNAModel()
    style_dna = style_dna_model.get_style_dna(user_id)
    
    logger.info(f"[StyleSummary] style_dna query result: {style_dna is not None}")
    if style_dna:
        logger.info(f"[StyleSummary] Source: {style_dna.get('source')}, Items: {style_dna.get('itemCount')}")
    
    # Use Pinterest data if source is pinterest or merged (closet + pinterest)
    pinterest_data = style_dna if (style_dna and style_dna.get('source') in ['pinterest', 'merged']) else None
    logger.info(f"[StyleSummary] pinterest_data after filter: {pinterest_data is not None}")
    
    # Get outfit feedback counts
    liked_outfits = 0
    try:
        with user_model.db.get_connection() as conn:
            cursor = conn.cursor()
            
            # Count liked outfits (table might not exist yet)
            cursor.execute("""
                SELECT COUNT(*) as count FROM outfit_feedback 
                WHERE user_id = %s AND feedback_type IN ('like', 'save')
            """, (user_id,))
            feedback_result = cursor.fetchone()
            liked_outfits = feedback_result['count'] if feedback_result else 0
    except Exception as e:
        # Table doesn't exist yet or other error - just use 0
        logger.warning(f"[StyleSummary] Could not get outfit feedback: {e}")
        liked_outfits = 0
    
    # Extract style and color preferences
    style_preferences = []
    color_preferences = []
    
    if pinterest_data and pinterest_data.get('stylePreferences'):
        prefs = pinterest_data['stylePreferences']
        if isinstance(prefs, dict):
            # Extract actual style keywords from Pinterest analysis
            style_keywords = prefs.get('style_keywords', [])
            overall_style = prefs.get('overall_style')
            
            # Combine overall style with keywords
            if overall_style:
                style_preferences.append(overall_style)
            if style_keywords:
                style_preferences.extend(style_keywords[:3])  # Top 3 keywords
            
            # Extract color palette
            color_palette = prefs.get('color_palette', [])
            if color_palette:
                color_preferences = color_palette[:3]  # Top 3 colors
    
    # Build response
    response_data = {
        "pinterestPins": pinterest_data['itemCount'] if pinterest_data else 0,
        "pinterestConfidence": pinterest_data['confidence'] if pinterest_data else 0.0,
        "savedOutfits": stats.get("totalOutfits", 0),
        "closetItems": stats.get("totalItems", 0),
        "likedOutfits": liked_outfits,
        "stylePreferences": style_preferences if style_preferences else [],
        "colorPreferences": color_preferences if color_preferences else [],
        "summary": _generate_summary(
            pinterest_data,
            stats,
            liked_outfits,
            style_preferences,
            color_preferences
        )
    }
    
    logger.info(f"[StyleSummary] Returning pinterestPins: {response_data['pinterestPins']}, summary length: {len(response_data['summary'])}")
    
    return {
        "success": True,
        "data": response_data
    }


def _generate_summary(
    pinterest_data: Optional[Dict],
    stats: Dict,
    liked_outfits: int,
    style_preferences: List[str],
    color_preferences: List[str]
) -> str:
    """Generate natural language style summary from aggregated data."""
    
    has_pinterest = pinterest_data and pinterest_data.get('itemCount', 0) > 0
    has_outfits = stats.get("totalOutfits", 0) > 0
    has_items = stats.get("totalItems", 0) > 0
    has_feedback = liked_outfits > 0
    has_styles = len(style_preferences) > 0
    has_colors = len(color_preferences) > 0
    
    # No data yet
    if not (has_pinterest or has_outfits or has_items):
        return "Start building your style profile by connecting Pinterest, adding items to your closet, or saving outfits!"
    
    # Build summary focusing on style preferences only
    parts = []
    
    # Style preferences (the main focus)
    if has_styles or has_colors:
        style_part = "Your style"
        if has_styles:
            styles_str = " and ".join(style_preferences[:2])
            style_part += f" is {styles_str}"
        if has_colors:
            colors_str = " and ".join(color_preferences[:2])
            if has_styles:
                style_part += f" with a preference for {colors_str} colors"
            else:
                style_part += f" features {colors_str} colors"
        style_part += "."
        parts.append(style_part)
    
    # If we have style info, return it
    if parts:
        return "".join(parts)
    
    # Fallback: if we have data but no style extracted yet
    if has_pinterest:
        return "Mira is learning your style from your Pinterest pins. Check back soon for personalized insights!"
    
    return "Start building your style profile by connecting Pinterest, adding items to your closet, or saving outfits!"


@router.get("/onboarding-status", response_model=ApiResponse)
async def get_onboarding_status(current_user: dict = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Get per-step onboarding completion status.

    Returns individual step completion + overall boolean.
    Used by the frontend to determine if the user should see the onboarding flow
    or be directed to the main app.
    """
    try:
        user_id = current_user["user_id"]
        onboarding_status = user_model.get_onboarding_status(user_id)

        return {
            "success": True,
            "data": onboarding_status,
            "message": "Onboarding status retrieved successfully"
        }

    except Exception as e:
        logger.error(f"Error getting onboarding status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve onboarding status"
        )


@router.put("/onboarding-status", response_model=ApiResponse)
async def complete_onboarding(current_user: dict = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Mark onboarding as complete. Idempotent.

    Called when the user finishes or skips through the onboarding flow.
    Sets onboarding_completed_at = NOW() if not already set.
    """
    try:
        user_id = current_user["user_id"]
        success = user_model.complete_onboarding(user_id)

        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
                headers={"X-Error-Code": "USER_NOT_FOUND"}
            )

        # Return updated status
        updated_status = user_model.get_onboarding_status(user_id)

        return {
            "success": True,
            "data": updated_status,
            "message": "Onboarding marked as complete"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error completing onboarding: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to complete onboarding"
        )


@router.delete("/account", response_model=ApiResponse)
async def delete_account(current_user: dict = Depends(get_current_user)) -> Dict[str, Any]:
    """
    Delete the current user's account.
    
    Permanently removes the user and all associated data including
    closet items, outfits, and conversation history.
    """
    deleted = user_model.delete_user(current_user["user_id"])
    
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
            headers={"X-Error-Code": "USER_NOT_FOUND"}
        )
    
    logger.info(f"Account deleted: {current_user['email']}")
    
    return {
        "success": True,
        "message": "Account deleted successfully"
    }
