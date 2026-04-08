"""
Styling Profile Service
Converts Pinterest style data to personalized dial values,
and scores outfit items against user's styling profile.
"""

from .color_utils import colors_similar
from .dial_initializer import DialInitializer
from .profile_loader import load_styling_profile
from .scoring import (
    adjust_targets_with_dials,
    score_dial_alignment,
    score_fit_preference,
    score_personal_color_palette,
)

__all__ = [
    "DialInitializer",
    "adjust_targets_with_dials",
    "colors_similar",
    "load_styling_profile",
    "score_dial_alignment",
    "score_fit_preference",
    "score_personal_color_palette",
]
