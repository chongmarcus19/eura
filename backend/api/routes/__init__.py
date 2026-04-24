"""
API Routes for Mira Backend
"""

from .auth import router as auth_router
from .bridge import router as bridge_router
from .closet import router as closet_router
from .color_analysis import router as color_analysis_router
from .conversation import router as conversation_router
from .daily_snaps import router as daily_snaps_router
from .hume import router as hume_router
from .inspo import router as inspo_router
from .mart import router as mart_router
from .memories import router as memories_router
from .outfits import router as outfits_router
from .photo_grading import router as photo_grading_router
from .pinterest import router as pinterest_router
from .profile import router as profile_router
from .style_signals import router as style_signals_router
from .tracking import router as tracking_router
from .user import router as user_router
from .waitlist import router as waitlist_router

__all__ = [
    "auth_router",
    "bridge_router",
    "closet_router",
    "color_analysis_router",
    "conversation_router",
    "daily_snaps_router",
    "hume_router",
    "inspo_router",
    "mart_router",
    "memories_router",
    "outfits_router",
    "photo_grading_router",
    "pinterest_router",
    "profile_router",
    "style_signals_router",
    "tracking_router",
    "user_router",
    "waitlist_router",
]
