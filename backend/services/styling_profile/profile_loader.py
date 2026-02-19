"""
Styling Profile Loader

Single entry point for loading complete styling profile from database.
Used by outfit generation to fetch user's style dials, color palette, fit preferences,
and taste profile (Pinterest onboarding signals).

Phase 2: Scoring Integration
Phase 2.5: Taste Profile Integration
"""

import logging
from typing import Dict, Optional
from api.models import UserModel
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)


def load_styling_profile(
    user_id: str, 
    db: Optional[ClosetDatabase] = None,
    user_model: Optional[UserModel] = None
) -> Dict:
    """
    Load complete styling profile from DB for use in outfit generation.
    Single entry point — consolidates all profile data fetching.

    Uses existing Phase 1 methods:
    - UserModel.get_style_dials(user_id)
    - UserModel.get_color_palette(user_id)

    Args:
        user_id: User's UUID
        db: Optional ClosetDatabase instance (creates new if not provided)
        user_model: Optional UserModel instance (creates new if not provided)

    Returns:
        {
            "style_dials": {...} or None,    # 5 dials (0-10)
            "color_palette": {...} or None,  # season, best/avoid colors, undertone
            "fit_preferences": {...} or None, # tops/bottoms fit preference (Phase 5)
            "dials_source": str or None,     # "pinterest" | "manual" | "default"
            "has_profile": bool,             # True if ANY profile data exists
        }

    Graceful degradation:
        - DB failure → returns {"has_profile": False}
        - User not found → returns {"has_profile": False}
        - Partial data → returns what's available, has_profile=True
    """
    try:
        # Use provided instances if available, otherwise create new
        if db is None:
            db = ClosetDatabase()
        if user_model is None:
            user_model = UserModel(db)

        # Fetch dials (returns dict with 'style_dials' and 'dials_source')
        dials_data = user_model.get_style_dials(user_id)
        
        # Fetch color palette
        palette_data = user_model.get_color_palette(user_id)

        # Extract data from dials response
        style_dials = None
        dials_source = None
        if dials_data:
            style_dials = dials_data.get('style_dials')
            dials_source = dials_data.get('dials_source')

        # Fit preferences: stored in user preferences JSONB (if set during onboarding)
        # Phase 2: INTENTIONALLY None - scoring function exists but data pipeline not ready
        # Phase 5: Will add get_fit_preferences() to UserModel (closet-inferred fit patterns)
        # NOTE: score_fit_preference() in scoring.py is functional but won't execute until Phase 5
        # This is by design - shipping scoring ahead of data collection (graceful degradation)
        fit_preferences = None

        # Phase 2.5: Taste profile from Pinterest onboarding / reference uploads
        # Returns: {colors: [...], vibes: [...], formality: {min, max, avg}, ...}
        taste_profile = None
        try:
            from services.pinterest.profile_computer import compute_taste_profile
            taste_data = compute_taste_profile(user_id, db)
            # Only use if there's actual data (signals or closet items)
            if taste_data.get('colors') or taste_data.get('vibes'):
                taste_profile = taste_data
        except Exception as e:
            logger.debug(f"[STYLING_PROFILE] Taste profile not available for {user_id[:8]}: {e}")

        # Determine if profile exists
        has_profile = bool(style_dials or palette_data or fit_preferences or taste_profile)

        if has_profile:
            logger.info(
                f"[STYLING_PROFILE] Loaded profile for user {user_id[:8]}: "
                f"dials={'yes' if style_dials else 'no'}, "
                f"palette={'yes' if palette_data else 'no'}, "
                f"fit={'yes' if fit_preferences else 'no'}, "
                f"taste={'yes' if taste_profile else 'no'}, "
                f"source={dials_source}"
            )

        return {
            "style_dials": style_dials,
            "color_palette": palette_data,
            "fit_preferences": fit_preferences,
            "taste_profile": taste_profile,
            "dials_source": dials_source,
            "has_profile": has_profile,
        }

    except Exception as e:
        logger.warning(f"[STYLING_PROFILE] Failed to load profile for {user_id[:8]}: {e}")
        return {
            "has_profile": False,
            "style_dials": None,
            "color_palette": None,
            "fit_preferences": None,
            "taste_profile": None,
            "dials_source": None,
        }
