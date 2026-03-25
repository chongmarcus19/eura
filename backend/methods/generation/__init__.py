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
USE_SCORECARD_GENERATION = os.getenv('USE_SCORECARD_GENERATION', 'true').lower() == 'true'
USE_OUTFIT_VARIABILITY = os.getenv('USE_OUTFIT_VARIABILITY', 'true').lower() == 'true'
VARIABILITY_LOOKBACK_DAYS = int(os.getenv('VARIABILITY_LOOKBACK_DAYS', '7'))
VARIABILITY_TEMPERATURE = float(os.getenv('VARIABILITY_TEMPERATURE', '0.5'))

# Phase 2 attach thresholds
PHASE2_ATTACH_MIN_DELTA = float(os.getenv('PHASE2_ATTACH_MIN_DELTA', '0.03'))
PHASE2_CATEGORY_DELTAS = {
    'accent': 0.08,
    'feet': 0.05,
    'mid': 0.05,
    'outer': 0.05,
    'base': 0.06,
    'bottom': 0.06,
    'under': 0.04,
}
ACCENT_INCLUSION_FLOOR = float(os.getenv('ACCENT_INCLUSION_FLOOR', '0.4'))
ACCENT_DIP_TOLERANCE = float(os.getenv('ACCENT_DIP_TOLERANCE', '0.02'))
FORMAL_OCCASIONS: frozenset = frozenset({'formal', 'interview', 'wedding', 'gala'})
MAX_TOP_K = int(os.getenv('MAX_CANDIDATE_TOP_K', '30'))
NEUTRAL_COLORS = frozenset({'black', 'white', 'grey', 'gray', 'cream', 'beige', 'tan', 'navy'})

# Optional: Set seed for reproducible debugging
VARIABILITY_SEED = os.getenv('VARIABILITY_SEED')
if VARIABILITY_SEED:
    np.random.seed(int(VARIABILITY_SEED))
    random.seed(int(VARIABILITY_SEED))
    logger.info(f"[VARIABILITY] Debug seed set: {VARIABILITY_SEED}")

# Model config
OUTFIT_TARGET_MODEL = os.getenv('OUTFIT_TARGET_MODEL', 'gpt-4o-mini')
OUTFIT_SCORING_MODEL = os.getenv('OUTFIT_SCORING_MODEL', 'gpt-4o-mini')

# Styling profile toggle
USE_STYLING_PROFILE = os.getenv('USE_STYLING_PROFILE', 'true').lower() == 'true'
if USE_STYLING_PROFILE:
    logger.info("[STYLING_PROFILE] Feature enabled: outfit generation will use style dials, color palette, and fit preferences")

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

# =============================================================================
# Re-exports from sub-modules
# =============================================================================

# vibes.py
from .vibes import (
    _CANONICAL_VIBES,
    _VIBE_INCOMPATIBLE,
    _VIBE_TOO_GENERIC,
    _get_vibe_embeddings,
    vibe_embedding_similarity,
    precompute_vibe_embeddings,
)

# profiles.py
from .profiles import (
    _normalize_occasion,
    _build_taste_prior,
    _taste_ledger_to_profile,
    _EXPLORATION_KEYWORDS,
    OCCASION_WEIGHT_PROFILES,
    OCCASION_TO_PROFILE,
    blend_weight_profiles,
    get_occasion_weight_profile,
    _get_preferred_styles_for_occasion,
    OCCASION_STYLES,
    weighted_sample,
    compute_adaptive_half_life,
    calculate_item_recency_penalty,
)

# targets.py
from .targets import (
    FAST_PATH_TARGETS,
    _LRUCacheTTL,
    _target_cache,
    filter_candidates_with_scorecard,
    infer_formality_from_semantics,
    infer_vibes_from_semantics,
    _derive_season_from_temp,
    try_fast_path_targets,
    infer_outfit_targets,
)

# scoring.py
from .scoring import (
    _adaptive_blend,
    _hard_exclude,
    SKIP_LLM_SCORING_LIVE,
    MAX_LLM_SCORING_CANDIDATES,
    _BATCH_TOKENS_PER_CANDIDATE,
    _LLM_SCORING_TIMEOUT,
    _SLOT_FETCH_CONCURRENCY,
    _USE_SEMANTIC_RETRIEVAL,
    _ENABLE_SCORECARD_AUDIT,
    _ENABLE_NEUTRAL_FLOOR,
    _ENABLE_TONE_ALL_PAIRS,
    _ENABLE_COLOR_HARMONY_PENALTY,
    _ENABLE_COHERENCE_REWARDS,
    get_fashionclip_model,
    _should_skip_llm_scoring,
    _apply_deterministic_scores,
    _try_parse_partial_scores,
    score_item_against_targets,
    score_outfit_against_targets,
    score_outfits_batch,
)

# complementary.py
from .complementary import (
    suggest_complementary_items,
    _get_reference_embedding,
    _get_candidate_items,
)

# anchor.py
from .anchor import (
    PANTS_PATTERN,
    UPPER_PATTERN,
    ACTIVITY_PANTS_OCCASIONS,
    SOCIAL_UPPER_OCCASIONS,
    ANCHOR_CONFIDENCE_THRESHOLD,
    STATEMENT_COLORS,
    STATEMENT_PATTERNS,
    STATEMENT_VIBES,
    BASE_COLORS,
    BASE_PATTERNS,
    BASE_VIBES,
    classify_anchor_type,
    calculate_item_boldness,
    get_overall_boldness,
    calculate_tension_score,
    determine_anchor_direction,
    detect_too_many_anchors,
    _check_explicit_keywords,
    _fallback_policy,
    determine_anchor,
    _infer_preferred_anchor_type,
    merge_and_score_candidates,
    get_candidates_for_layer,
    resolve_pick_one,
    resolve_anchor_with_layers,
)

# composition.py
from .composition import (
    cross_product_required,
    get_flex_candidates,
    _GAP_SLOT_META,
    build_gaps_detected,
)

# core.py
from .core import (
    create_outfit,
    create_outfit_options,
)
