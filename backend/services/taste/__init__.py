"""Taste-memory lifecycle: provenance, conviction, and the tiers the prompt renders.

Conviction grows with repetition and nothing decays (eura-board #67) — see `confidence.py`
for why that is the right shape for a stylist who has known you for six months.
"""

from .confidence import (
    BASE_CONFIDENCE,
    LEGACY_CONFIDENCE,
    ONBOARDING_SESSION,
    PINTEREST_SESSION,
    SOURCE_CONVERSATION,
    SOURCE_ONBOARDING_QUIZ,
    SOURCE_ONBOARDING_VOICE,
    SOURCE_PINTEREST,
    SOURCE_REJECTION,
    base_confidence,
    build_term_meta,
    conviction,
    positive_confidence,
    rank_positive_terms,
    rank_terms,
    reinforce_term_meta,
    stored_confidence,
    strongest_meta,
    term_is_attested,
    tier_for,
)

__all__ = [
    "BASE_CONFIDENCE",
    "LEGACY_CONFIDENCE",
    "ONBOARDING_SESSION",
    "PINTEREST_SESSION",
    "SOURCE_CONVERSATION",
    "SOURCE_ONBOARDING_QUIZ",
    "SOURCE_ONBOARDING_VOICE",
    "SOURCE_PINTEREST",
    "SOURCE_REJECTION",
    "base_confidence",
    "build_term_meta",
    "conviction",
    "positive_confidence",
    "rank_positive_terms",
    "rank_terms",
    "reinforce_term_meta",
    "stored_confidence",
    "strongest_meta",
    "term_is_attested",
    "tier_for",
]
