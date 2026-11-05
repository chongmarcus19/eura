"""
API Routes for Mira Backend
"""

from .auth import router as auth_router
from .bridge import router as bridge_router
from .color_analysis import router as color_analysis_router
from .conversation import router as conversation_router
from .feedback import router as feedback_router
from .hume import router as hume_router
from .mart import router as mart_router
from .onboarding import router as onboarding_router
from .photo_grading import router as photo_grading_router
from .marts import router as marts_router
from .marts_admin import router as marts_admin_router
from .pinterest import router as pinterest_router
from .pmf import router as pmf_router
from .profile import router as profile_router
from .style_signals import router as style_signals_router
from .tracking import router as tracking_router
from .user import router as user_router
from .voice import router as voice_router
from .visual_qa import router as visual_qa_router
from .waitlist import router as waitlist_router

__all__ = [
    "auth_router",
    "bridge_router",
    "color_analysis_router",
    "conversation_router",
    "feedback_router",
    "hume_router",
    "mart_router",
    "marts_router",
    "marts_admin_router",
    "onboarding_router",
    "photo_grading_router",
    "pinterest_router",
    "pmf_router",
    "profile_router",
    "style_signals_router",
    "tracking_router",
    "user_router",
    "voice_router",
    "visual_qa_router",
    "waitlist_router",
]
