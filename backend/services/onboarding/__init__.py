"""Onboarding taste ingestion — the cold-start side of the taste layer.

Turns the explicit onboarding signals (the style quiz + Pinterest overall_style)
into the SAME canonical taste vocabulary the coaching path writes, so a
fully-onboarded-but-not-yet-coached user is no longer taste-blank at the mart
look picker, the brand gate, and the coaching prompt.

See `quiz_taste` for the pure normalizer + deterministic anchor synthesizer.
"""

from services.onboarding.quiz_taste import (
    ONBOARDING_SEED_CONFIDENCE,
    normalize_quiz_preferences,
    synthesize_onboarding_anchor,
)

__all__ = [
    "ONBOARDING_SEED_CONFIDENCE",
    "normalize_quiz_preferences",
    "synthesize_onboarding_anchor",
]
