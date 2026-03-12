"""
API Routes for Mira Backend
"""

from .auth import router as auth_router
from .user import router as user_router
from .closet import router as closet_router
from .outfits import router as outfits_router
from .conversation import router as conversation_router
from .pinterest import router as pinterest_router
from .livekit import router as livekit_router
from .photo_grading import router as photo_grading_router
from .profile import router as profile_router
from .mart import router as mart_router
from .color_analysis import router as color_analysis_router
from .style_signals import router as style_signals_router
from .tracking import router as tracking_router
from .waitlist import router as waitlist_router
from .memories import router as memories_router
from .daily_snaps import router as daily_snaps_router
from .bridge import router as bridge_router

__all__ = [
    'auth_router',
    'user_router',
    'closet_router',
    'outfits_router',
    'conversation_router',
    'pinterest_router',
    'livekit_router',
    'photo_grading_router',
    'profile_router',
    'mart_router',
    'color_analysis_router',
    'style_signals_router',
    'tracking_router',
    'waitlist_router',
    'memories_router',
    'daily_snaps_router',
    'bridge_router',
]
