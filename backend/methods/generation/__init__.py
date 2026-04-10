"""
Generation methods for Mira closet system.
Provides outfit creation and complementary item suggestions.

All public names are re-exported here for backward compatibility.
"""

import logging
import os
import random

import numpy as np

from services.llm import OpenAIClient, get_openai_client

logger = logging.getLogger(__name__)

# =============================================================================
# Shared config constants (used across sub-modules)
# =============================================================================

# Feature flags
USE_SCORECARD_GENERATION = os.getenv("USE_SCORECARD_GENERATION", "true").lower() == "true"
USE_OUTFIT_VARIABILITY = os.getenv("USE_OUTFIT_VARIABILITY", "true").lower() == "true"
VARIABILITY_LOOKBACK_DAYS = int(os.getenv("VARIABILITY_LOOKBACK_DAYS", "7"))
VARIABILITY_TEMPERATURE = float(os.getenv("VARIABILITY_TEMPERATURE", "0.5"))

# Phase 2 attach thresholds
PHASE2_ATTACH_MIN_DELTA = float(os.getenv("PHASE2_ATTACH_MIN_DELTA", "0.03"))
PHASE2_CATEGORY_DELTAS = {
    "accent": 0.08,
    "feet": 0.05,
    "mid": 0.05,
    "outer": 0.05,
    "base": 0.06,
    "bottom": 0.06,
    "under": 0.04,
}
ACCENT_INCLUSION_FLOOR = float(os.getenv("ACCENT_INCLUSION_FLOOR", "0.4"))
ACCENT_DIP_TOLERANCE = float(os.getenv("ACCENT_DIP_TOLERANCE", "0.02"))


def _effective_accent_floor(pool_size: int) -> float:
    """Lower the accent inclusion floor for small accessory collections.

    Users with few accessories shouldn't get zero accessories in every outfit
    just because their items score below the default floor. The dip tolerance
    check remains the real safety valve.
    """
    if pool_size <= 3:
        return 0.15
    if pool_size <= 5:
        return 0.20
    return ACCENT_INCLUSION_FLOOR


FORMAL_OCCASIONS: frozenset = frozenset({"formal", "interview", "wedding", "gala"})
MAX_TOP_K = int(os.getenv("MAX_CANDIDATE_TOP_K", "30"))
NEUTRAL_COLORS = frozenset({"black", "white", "grey", "gray", "cream", "beige", "tan", "navy"})

# Optional: Set seed for reproducible debugging
VARIABILITY_SEED = os.getenv("VARIABILITY_SEED")
if VARIABILITY_SEED:
    np.random.seed(int(VARIABILITY_SEED))
    random.seed(int(VARIABILITY_SEED))
    logger.info(f"[VARIABILITY] Debug seed set: {VARIABILITY_SEED}")

# Model config
OUTFIT_TARGET_MODEL = os.getenv("OUTFIT_TARGET_MODEL", "gpt-4o-mini")
OUTFIT_SCORING_MODEL = os.getenv("OUTFIT_SCORING_MODEL", "gpt-4o-mini")

# Styling profile toggle
USE_STYLING_PROFILE = os.getenv("USE_STYLING_PROFILE", "true").lower() == "true"
if USE_STYLING_PROFILE:
    logger.info(
        "[STYLING_PROFILE] Feature enabled: outfit generation will use style dials, color palette, and fit preferences"
    )

# =============================================================================
# Shared singletons
# =============================================================================

# Lazy singleton for compatibility graph DB access
_COMPAT_DB = None


def _get_compat_db():
    global _COMPAT_DB
    if _COMPAT_DB is None:
        from services.storage.closet_db import ClosetDatabase

        _COMPAT_DB = ClosetDatabase()
    return _COMPAT_DB


# Backward-compat re-export: tests assert hasattr(methods.generation, 'PerfTimer')
from utils.perf import PerfTimer, perf_logger

from .anchor import calculate_item_boldness, determine_anchor, get_overall_boldness
from .complementary import suggest_complementary_items

# =============================================================================
# Re-exports from sub-modules (public API + externally-used symbols only)
# For internal symbols, import directly from the sub-module:
#   from methods.generation.vibes import _CANONICAL_VIBES
# =============================================================================
# Public API
from .core import create_outfit, create_outfit_options

# Used by controller/handlers (semi-public)
from .profiles import _normalize_occasion, _taste_ledger_to_profile
from .scoring import (
    _BATCH_TOKENS_PER_CANDIDATE,
    _LLM_SCORING_TIMEOUT,
    _adaptive_blend,
    _apply_deterministic_scores,
    _hard_exclude,
    _should_skip_llm_scoring,
    _try_parse_partial_scores,
    score_item_against_targets,
    score_outfit_against_targets,
    score_outfits_batch,
)
from .targets import (
    FAST_PATH_TARGETS,
    _LRUCacheTTL,
    _target_cache,
    filter_candidates_with_scorecard,
    infer_formality_from_semantics,
    infer_outfit_targets,
    try_fast_path_targets,
)

# Used by tests via `from methods.generation import ...` (backward compat)
from .vibes import (
    _CANONICAL_VIBES,
    _VIBE_INCOMPATIBLE,
    _get_vibe_embeddings,
    precompute_vibe_embeddings,
    vibe_embedding_similarity,
)
