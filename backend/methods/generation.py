"""
Generation methods for Mira closet system.
Provides outfit creation and complementary item suggestions.
"""

import json
import logging
import numpy as np
import asyncio
from typing import List, Dict, Optional, Any, Tuple

import os
_SLOT_FETCH_CONCURRENCY = 5  # Cap concurrent DB-hitting threads for slot fetching
import itertools
from pathlib import Path
import sys
from utils.toon_encoder import toon_encode, format_outfit_candidates_toon

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from methods.retrieval import get_matching_items, get_semantic_candidates, get_item_by_id, get_closet_items, get_user_outfits, count_active_items
from methods.rating import score_outfit_from_items
from services.llm import OpenAIClient
from services.computer_vision import tones_compatible, load_fashionclip_model, generate_text_embedding
from services.styling_profile.scoring import (
    score_personal_color_palette,
    score_fit_preference,
    score_dial_alignment,
    score_taste_alignment,
    adjust_targets_with_dials,
)
from services.styling_profile.color_utils import colors_similar, color_perceptual_similarity
from utils.perf import PerfTimer, perf_logger

logger = logging.getLogger(__name__)
quality_logger = logging.getLogger("eura.quality")

# Lazy singleton for compatibility graph DB access inside generation functions.
# Avoids creating a new ClosetDatabase() (and TCP connection) on every
# get_candidates_for_layer() / suggest_complementary_items() call.
_COMPAT_DB = None

def _get_compat_db():
    global _COMPAT_DB
    if _COMPAT_DB is None:
        from services.storage.closet_db import ClosetDatabase
        _COMPAT_DB = ClosetDatabase()
    return _COMPAT_DB

# ── Embedding-based vibe matching (Issue #22) ────────────────────────────
# Pre-compute FashionCLIP text embeddings for canonical vibe terms.
# Loaded lazily on first use to avoid slowing startup.
_CANONICAL_VIBES = [
    'elegant', 'romantic', 'polished', 'casual', 'classic', 'sporty',
    'edgy', 'bohemian', 'minimalist', 'cozy', 'colorful', 'vibrant',
    'fun', 'bold', 'playful', 'chill', 'dressy', 'effortless', 'preppy',
    'streetwear', 'chic', 'rugged', 'feminine', 'masculine', 'retro',
    'glam', 'loungy', 'sophisticated', 'urban', 'artsy',
    # Breadth fix 4: cover gaps for date/mood/expression aesthetics
    'sexy', 'sultry', 'confident', 'powerful', 'professional', 'modest',
]
_VIBE_EMBEDDINGS: dict | None = None  # {vibe_name: np.ndarray(512,)}
_VIBE_EXTRAS: dict = {}  # Non-canonical vibes cached on the fly (capped)
_VIBE_EXTRAS_MAX = 200   # Cap non-canonical cache to prevent unbounded growth
import threading as _threading
_VIBE_LOCK = _threading.Lock()

# Override map: known-incompatible vibe pairs that FashionCLIP's text encoder
# scores too high due to co-occurrence in product captions. Returns 0.0 for
# these pairs regardless of embedding similarity.
# See: backend/reports/vibe_embedding_analysis_2026_03_16.md
_VIBE_INCOMPATIBLE = {
    # --- Formality clashes ---
    frozenset({'casual', 'dressy'}),        # 0.895 — near-opposites in outfit context
    frozenset({'casual', 'polished'}),       # relaxed ≠ put-together
    frozenset({'casual', 'elegant'}),       # relaxed ≠ refined
    frozenset({'loungy', 'dressy'}),        # 0.829 — loungewear ≠ elevated
    frozenset({'loungy', 'polished'}),       # loungewear ≠ put-together
    frozenset({'loungy', 'elegant'}),       # loungewear ≠ refined
    frozenset({'chill', 'polished'}),        # relaxed ≠ put-together
    frozenset({'chill', 'dressy'}),         # relaxed ≠ elevated
    frozenset({'chill', 'elegant'}),        # relaxed ≠ refined
    frozenset({'effortless', 'glam'}),      # understated ≠ statement

    # --- Athletic vs. elevated ---
    frozenset({'sporty', 'glam'}),          # 0.766 — athletic ≠ glamorous
    frozenset({'sporty', 'dressy'}),        # 0.796 — athletic ≠ elevated
    frozenset({'sporty', 'elegant'}),       # 0.749 — athletic ≠ refined
    frozenset({'sporty', 'romantic'}),      # athletic ≠ soft/delicate
    frozenset({'sporty', 'polished'}),      # athletic ≠ put-together
    frozenset({'sporty', 'sophisticated'}), # athletic ≠ refined

    # --- Rugged/utility vs. refined ---
    frozenset({'rugged', 'glam'}),          # 0.718 — utility ≠ glamorous
    frozenset({'rugged', 'romantic'}),      # 0.726 — tough ≠ soft/delicate
    frozenset({'rugged', 'elegant'}),       # tough ≠ refined
    frozenset({'rugged', 'dressy'}),        # tough ≠ elevated
    frozenset({'rugged', 'chic'}),          # tough ≠ polished

    # --- Soft vs. hard ---
    frozenset({'cozy', 'edgy'}),            # 0.821 — knitwear ≠ leather/punk
    frozenset({'romantic', 'edgy'}),        # soft ≠ hard

    # --- Gendered opposites ---
    frozenset({'feminine', 'masculine'}),   # 0.803 — opposite styling directions

    # --- Maximal vs. minimal ---
    frozenset({'minimalist', 'glam'}),      # 0.729 — understated ≠ sparkly/maximal
    frozenset({'minimalist', 'colorful'}),  # 0.684 — understated ≠ bold color
    frozenset({'minimalist', 'bohemian'}),  # 0.711 — clean ≠ eclectic
    frozenset({'minimalist', 'bold'}),      # restrained ≠ bold

    # --- Bohemian vs. structured ---
    frozenset({'bohemian', 'polished'}),    # free-flowing ≠ tailored

    # --- Retro vs. modern ---
    frozenset({'retro', 'urban'}),          # throwback ≠ modern city

    # --- Playful vs. serious ---
    frozenset({'playful', 'polished'}),     # quirky ≠ put-together
    frozenset({'fun', 'sophisticated'}),    # carefree ≠ refined

    # --- Breadth fix 4: new vibe incompatibilities ---
    frozenset({'sexy', 'modest'}),          # opposites
    frozenset({'sexy', 'cozy'}),            # allure ≠ comfort
    frozenset({'sexy', 'sporty'}),          # allure ≠ athletic
    frozenset({'sultry', 'sporty'}),        # allure ≠ athletic
    frozenset({'sultry', 'cozy'}),          # allure ≠ comfort
    frozenset({'professional', 'loungy'}),  # work ≠ loungewear
    frozenset({'professional', 'sporty'}),  # work ≠ athletic
    frozenset({'modest', 'bold'}),          # covered ≠ statement
}

# Non-canonical vibes that GPT assigns but carry no discriminative signal.
# These match nearly everything at 0.85+ (e.g., "versatile"↔"casual" 0.888,
# "practical"↔"dressy" 0.863). Stripped from item_vibes before matching.
_VIBE_TOO_GENERIC = {'versatile', 'practical', 'simple', 'modern', 'clean'}


def _adaptive_blend(target_composite: float, llm_score: float) -> float:
    """Blend deterministic and LLM scores with confidence-adaptive weighting.

    High deterministic confidence → less LLM influence (reduces noise).
    Low deterministic confidence → more LLM influence (leverages reasoning).

    # PROVISIONAL — validate 0.85/0.70 cutoffs against Phase 0 composite distribution.
    # If >60% of outfits score above 0.85, raise cutoff to 0.90.
    """
    if target_composite >= 0.85:
        tier = 'det_dominant'
        result = 0.75 * target_composite + 0.25 * llm_score
    elif target_composite >= 0.70:
        tier = 'balanced'
        result = 0.60 * target_composite + 0.40 * llm_score
    else:
        tier = 'llm_dominant'
        result = 0.45 * target_composite + 0.55 * llm_score

    logger.debug(f"[BLEND] tier={tier} det={target_composite:.3f} llm={llm_score:.3f} final={result:.3f}")
    return result


def _hard_exclude(outfit: dict, targets: dict) -> str | None:
    """Pre-LLM gate: return exclusion reason string, or None if outfit passes.

    Gate 1: Sporty + formal clash — requires >=2 items on each side to avoid
    false positives from mixed-style wardrobes (e.g., one sneaker + one blazer).
    Gate 2: Severe weather mismatch — majority of items from wrong season.
    """
    items = outfit.get('item_details', outfit.get('items', []))
    if not items:
        return None

    # Collect per-item vibes
    sporty_item_count = 0
    formal_item_count = 0
    for item in items:
        sem = item.get('semantic_data', {}) if isinstance(item.get('semantic_data'), dict) else {}
        item_vibes = sem.get('vibes', sem.get('style_vibes', []))
        if isinstance(item_vibes, str):
            item_vibes = [item_vibes]
        if isinstance(item_vibes, list):
            lowered = {v.lower() for v in item_vibes}
            if lowered & {'sporty', 'athletic', 'athleisure'}:
                sporty_item_count += 1
            if lowered & {'formal', 'dressy', 'elegant', 'glam'}:
                formal_item_count += 1

    # Gate 1: Sporty + formal clash — require >=2 items on each side
    if sporty_item_count >= 2 and formal_item_count >= 2:
        return f"sporty_formal_clash: {sporty_item_count} sporty + {formal_item_count} formal items"

    # Gate 2: Severe weather mismatch
    target_weather = targets.get('weather', '').lower()
    if target_weather in ('cold', 'freezing'):
        summer_count = sum(
            1 for it in items
            if (it.get('semantic_data', {}) if isinstance(it.get('semantic_data'), dict) else {})
               .get('season', '').lower() in ('summer', 'hot')
        )
        if summer_count > len(items) / 2:
            return f"weather_mismatch: {summer_count}/{len(items)} summer items for {target_weather}"
    elif target_weather in ('hot', 'sweltering'):
        winter_count = sum(
            1 for it in items
            if (it.get('semantic_data', {}) if isinstance(it.get('semantic_data'), dict) else {})
               .get('season', '').lower() in ('winter', 'cold')
        )
        if winter_count > len(items) / 2:
            return f"weather_mismatch: {winter_count}/{len(items)} winter items for {target_weather}"

    return None


def _get_vibe_embeddings() -> dict | None:
    """Lazily compute and cache FashionCLIP text embeddings for canonical vibes."""
    global _VIBE_EMBEDDINGS
    if _VIBE_EMBEDDINGS is not None:
        return _VIBE_EMBEDDINGS
    with _VIBE_LOCK:
        if _VIBE_EMBEDDINGS is not None:
            return _VIBE_EMBEDDINGS
        try:
            model, processor = load_fashionclip_model()
            embeddings = {}
            for vibe in _CANONICAL_VIBES:
                emb = generate_text_embedding(f"{vibe} fashion style", model, processor)
                embeddings[vibe] = emb / (np.linalg.norm(emb) + 1e-9)
            _VIBE_EMBEDDINGS = embeddings
            logger.info(f"[VIBE_EMBEDDINGS] Loaded {len(embeddings)} canonical vibe embeddings")
            return _VIBE_EMBEDDINGS
        except Exception as e:
            logger.warning(f"[VIBE_EMBEDDINGS] Failed to load: {e}, falling back to synonym matching")
            return None


def vibe_embedding_similarity(vibe1: str, vibe2: str) -> float:
    """Return 0-1 cosine similarity between two vibe terms using FashionCLIP embeddings.

    Falls back to 0.0 if embeddings are unavailable.
    Known-incompatible pairs (from _VIBE_INCOMPATIBLE) return 0.0 immediately.
    """
    v1 = vibe1.lower().strip()
    v2 = vibe2.lower().strip()
    if v1 == v2:
        return 1.0

    # Check override map before computing embedding similarity
    if frozenset({v1, v2}) in _VIBE_INCOMPATIBLE:
        return 0.0

    embeddings = _get_vibe_embeddings()
    if embeddings is None:
        return 0.0

    emb1 = embeddings.get(v1)
    if emb1 is None:
        emb1 = _VIBE_EXTRAS.get(v1)
    emb2 = embeddings.get(v2)
    if emb2 is None:
        emb2 = _VIBE_EXTRAS.get(v2)

    # If either vibe isn't in canonical set, generate on the fly (capped)
    if emb1 is None or emb2 is None:
        try:
            model, processor = load_fashionclip_model()
            # Generate embeddings outside lock (slow ML inference)
            if emb1 is None:
                e = generate_text_embedding(f"{v1} fashion style", model, processor)
                emb1 = e / (np.linalg.norm(e) + 1e-9)
            if emb2 is None:
                e = generate_text_embedding(f"{v2} fashion style", model, processor)
                emb2 = e / (np.linalg.norm(e) + 1e-9)
            # Only hold lock for dict mutation
            with _VIBE_LOCK:
                if v1 not in _VIBE_EXTRAS and len(_VIBE_EXTRAS) < _VIBE_EXTRAS_MAX:
                    _VIBE_EXTRAS[v1] = emb1
                if v2 not in _VIBE_EXTRAS and len(_VIBE_EXTRAS) < _VIBE_EXTRAS_MAX:
                    _VIBE_EXTRAS[v2] = emb2
        except Exception:
            return 0.0

    sim = float(np.dot(emb1, emb2))
    return max(0.0, sim)  # Clamp negative similarities

# Feature flags
import random
import math
from datetime import datetime, timedelta

# ENABLED: Testing scorecard integration with real scenarios (Feb 4, 2026)
USE_SCORECARD_GENERATION = os.getenv('USE_SCORECARD_GENERATION', 'true').lower() == 'true'

# VARIABILITY: Adds variety to outfit generation to avoid repetitive suggestions
USE_OUTFIT_VARIABILITY = os.getenv('USE_OUTFIT_VARIABILITY', 'true').lower() == 'true'
VARIABILITY_LOOKBACK_DAYS = int(os.getenv('VARIABILITY_LOOKBACK_DAYS', '7'))
VARIABILITY_TEMPERATURE = float(os.getenv('VARIABILITY_TEMPERATURE', '0.5'))

# Phase 2 attach: minimum composite_score improvement required to add a suggested/optional item.
# Prevents marginal items from being attached when they barely help.
PHASE2_ATTACH_MIN_DELTA = float(os.getenv('PHASE2_ATTACH_MIN_DELTA', '0.03'))
# Category-specific attachment thresholds (accessories need higher delta to justify inclusion)
PHASE2_CATEGORY_DELTAS = {
    'accent': 0.08,     # Accessories must meaningfully improve the outfit
    'feet': 0.05,       # Footwear is important but lower bar
    'mid': 0.05,        # Mid-layers (cardigans, vests)
    'outer': 0.05,      # Outerwear
    'base': 0.06,       # Base layers (t-shirts, shirts)
    'bottom': 0.06,     # Bottoms (pants, skirts)
    'under': 0.04,      # Undergarments — low bar
}
# Accent (accessory) attachment: use absolute floor instead of delta improvement.
# Accessories are completeness items — the question is "is this not wrong?" not "does this improve the score?"
ACCENT_INCLUSION_FLOOR = float(os.getenv('ACCENT_INCLUSION_FLOOR', '0.4'))
ACCENT_DIP_TOLERANCE = float(os.getenv('ACCENT_DIP_TOLERANCE', '0.02'))
# Occasions that require accent slot in completeness scoring (formality >= 7 OR occasion in this set)
FORMAL_OCCASIONS: frozenset = frozenset({'formal', 'interview', 'wedding', 'gala'})
# Cap on top_k inflation from excluded_item_ids to prevent retrieval explosion
MAX_TOP_K = int(os.getenv('MAX_CANDIDATE_TOP_K', '30'))
# Neutral colors score 0.0 via CIEDE2000 against any chromatic palette (e.g., black
# vs red → de>50 → similarity=0.0). These are universal mixing agents and should
# never be penalised below 0.5 on the palette dimension.
NEUTRAL_COLORS = frozenset({'black', 'white', 'grey', 'gray', 'cream', 'beige', 'tan', 'navy'})
# Optional: Set seed for reproducible debugging (e.g., VARIABILITY_SEED=42)
VARIABILITY_SEED = os.getenv('VARIABILITY_SEED')
if VARIABILITY_SEED:
    np.random.seed(int(VARIABILITY_SEED))
    random.seed(int(VARIABILITY_SEED))
    logger.info(f"[VARIABILITY] Debug seed set: {VARIABILITY_SEED}")

# TARGET MODEL: Used for target inference (Call #1) — the pipeline foundation.
# Default gpt-4o-mini: validated for structured output at low temperature.
# Override to gpt-4o via env var if target quality degrades.
OUTFIT_TARGET_MODEL = os.getenv('OUTFIT_TARGET_MODEL', 'gpt-4o-mini')
# SCORING MODEL: Used for batch scoring (Call #2) — cost-sensitive, many calls per generation.
# Default gpt-4o-mini validated via regression harness (100% winner agreement with gpt-4o).
OUTFIT_SCORING_MODEL = os.getenv('OUTFIT_SCORING_MODEL', 'gpt-4o-mini')

# STYLING PROFILE: Use style dials, color palette, and fit preferences in scoring (Phase 2)
USE_STYLING_PROFILE = os.getenv('USE_STYLING_PROFILE', 'true').lower() == 'true'
if USE_STYLING_PROFILE:
    logger.info("[STYLING_PROFILE] Feature enabled: outfit generation will use style dials, color palette, and fit preferences")

# =============================================================================
# 2.11: FAST-PATH DETERMINISTIC TARGETS
# =============================================================================
# Maps occasion keywords → pre-defined target dicts. Eliminates Call #1 for unambiguous requests.
import re as _re
import copy as _copy
import time as _time_mod

FAST_PATH_TARGETS: Dict[str, Dict] = {
    'casual': {
        'target_formality': 3, 'target_vibes': ['casual', 'relaxed'],
        'target_palette': ['navy', 'white', 'gray', 'olive'],
        'risk_tolerance': 0.2, 'occasion': 'casual', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': None, 'anchor_confidence': 0.0, 'anchor_reason': '',
        'explicit_color_requested': False,
    },
    'work': {
        'target_formality': 6, 'target_vibes': ['polished', 'professional'],
        'target_palette': ['navy', 'white', 'gray', 'black'],
        'risk_tolerance': 0.1, 'occasion': 'work', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': 'top', 'anchor_confidence': 0.5, 'anchor_reason': 'professional_setting',
        'explicit_color_requested': False,
    },
    'date': {
        'target_formality': 6, 'target_vibes': ['romantic', 'elegant', 'polished'],
        'target_palette': ['black', 'navy', 'burgundy', 'cream'],
        'risk_tolerance': 0.4, 'occasion': 'date', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': 'top', 'anchor_confidence': 0.6, 'anchor_reason': 'evening_event',
        'explicit_color_requested': False,
    },
    'gym': {
        'target_formality': 1, 'target_vibes': ['sporty', 'athletic', 'functional'],
        'target_palette': ['black', 'gray', 'navy'],
        'risk_tolerance': 0.1, 'occasion': 'gym', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': None, 'anchor_confidence': 0.0, 'anchor_reason': '',
        'explicit_color_requested': False,
    },
    'dinner': {
        'target_formality': 7, 'target_vibes': ['elegant', 'sophisticated'],
        'target_palette': ['black', 'navy', 'cream', 'burgundy'],
        'risk_tolerance': 0.3, 'occasion': 'dinner', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': 'top', 'anchor_confidence': 0.6, 'anchor_reason': 'evening_dining',
        'explicit_color_requested': False,
    },
    'brunch': {
        'target_formality': 4, 'target_vibes': ['cute', 'put-together', 'relaxed'],
        'target_palette': ['white', 'cream', 'light blue', 'olive'],
        'risk_tolerance': 0.3, 'occasion': 'brunch', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': None, 'anchor_confidence': 0.0, 'anchor_reason': '',
        'explicit_color_requested': False,
    },
    'interview': {
        'target_formality': 8, 'target_vibes': ['professional', 'polished', 'classic'],
        'target_palette': ['navy', 'white', 'gray', 'black'],
        'risk_tolerance': 0.0, 'occasion': 'interview', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': 'top', 'anchor_confidence': 0.7, 'anchor_reason': 'formal_occasion',
        'explicit_color_requested': False,
    },
    'wedding': {
        'target_formality': 8, 'target_vibes': ['elegant', 'sophisticated', 'polished'],
        'target_palette': ['navy', 'charcoal', 'burgundy', 'cream'],
        'risk_tolerance': 0.2, 'occasion': 'wedding', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': 'top', 'anchor_confidence': 0.7, 'anchor_reason': 'formal_occasion',
        'explicit_color_requested': False,
    },
    'travel': {
        'target_formality': 3, 'target_vibes': ['casual', 'comfortable', 'versatile'],
        'target_palette': ['navy', 'gray', 'black', 'olive'],
        'risk_tolerance': 0.2, 'occasion': 'travel', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': None, 'anchor_confidence': 0.0, 'anchor_reason': '',
        'explicit_color_requested': False,
    },
    'party': {
        'target_formality': 6, 'target_vibes': ['fun', 'bold', 'stylish'],
        'target_palette': ['black', 'red', 'gold', 'navy'],
        'risk_tolerance': 0.6, 'occasion': 'party', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': None, 'anchor_confidence': 0.0, 'anchor_reason': '',
        'explicit_color_requested': False,
    },
    'errand': {
        'target_formality': 2, 'target_vibes': ['casual', 'comfortable'],
        'target_palette': ['gray', 'navy', 'black', 'white'],
        'risk_tolerance': 0.1, 'occasion': 'casual', 'season': 'All seasons', 'weather': 'Mild',
        'anchor_category': None, 'anchor_confidence': 0.0, 'anchor_reason': '',
        'explicit_color_requested': False,
    },
}

# Regex patterns that map to fast-path occasion keys
# Ordered by specificity — most specific first
_FAST_PATH_PATTERNS: list = [
    (_re.compile(r'\b(gym|workouts?|exercise|training|athletic)\b', _re.I), 'gym', None),
    (_re.compile(r'\b(interview|job interview)\b', _re.I), 'interview', None),
    (_re.compile(r'\b(wedding|ceremony)\b', _re.I), 'wedding', None),
    (_re.compile(r'\b(date|date night)\b', _re.I), 'date', None),
    (_re.compile(r'\b(dinner|restaurant|dining)\b', _re.I), 'dinner', None),
    (_re.compile(r'\b(brunch|breakfast out|lunch out)\b', _re.I), 'brunch', None),
    (_re.compile(r'\b(party|club|night out|going out)\b', _re.I), 'party', None),
    (_re.compile(r'\b(work|office|business)\b', _re.I), 'work', None),
    (_re.compile(r'\b(travel|airport|flight|road trip)\b', _re.I), 'travel', None),
    (_re.compile(r'\b(errands?|grocery|shopping)\b', _re.I), 'errand', None),
    (_re.compile(r'\b(casual|chill|hang|hanging out|relaxed)\b', _re.I), 'casual', None),
]

# Two-tier color keyword matching:
# Tier 1: Simple neutrals — can be fast-pathed with palette override
_SIMPLE_COLOR_OVERRIDES = {
    'black': ['black', 'charcoal', 'gray'],
    'white': ['white', 'cream', 'ivory'],
    'navy': ['navy', 'blue', 'indigo'],
    'gray': ['gray', 'charcoal', 'black'],
    'grey': ['gray', 'charcoal', 'black'],
}

# Tier 2: Complex/subjective colors — need LLM interpretation
_COMPLEX_COLOR_KEYWORDS = _re.compile(
    r'\b(red|blue|green|yellow|pink|purple|orange|brown|'
    r'burgundy|olive|teal|coral|gold|silver|pastel|bright|colorful|monochrome|'
    r'earth tone|neutral|neon|muted)\b', _re.I
)

# Tier 1 detection: "black outfit", "all black", "something in navy"
_SIMPLE_COLOR_PATTERN = _re.compile(
    r'\b(all\s+)?(black|white|navy|gray|grey)\b', _re.I
)

# Disqualifier: multi-intent or complex qualifier requests.
# Note: \band\b catches multi-occasion ("work and dinner") but also false-positives
# like "gym and workout" or "casual and comfortable". These fall through to the LLM
# safely — the tradeoff is ~5-10% reduced fast-path coverage for zero quality risk.
_COMPLEX_QUALIFIER = _re.compile(r'\b(but|however|except|although|and)\b', _re.I)

# --- 2.12: Target inference cache ---
# Module-level LRU cache instead of session-level cache on MiraController.
# Achieves same goal (multi-outfit reuse) with lower blast radius.
class _LRUCacheTTL:
    """Simple thread-safe LRU cache with TTL expiration for target inference results."""
    def __init__(self, max_items: int = 100, ttl_seconds: int = 600):
        self._max = max_items
        self._ttl = ttl_seconds
        self._cache: Dict[str, tuple] = {}  # key → (value, timestamp)
        self._lock = _threading.Lock()

    def get(self, key: str):
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            value, ts = entry
            if _time_mod.monotonic() - ts > self._ttl:
                del self._cache[key]
                return None
            return value

    def put(self, key: str, value):
        with self._lock:
            if len(self._cache) >= self._max and key not in self._cache:
                oldest_key = min(self._cache, key=lambda k: self._cache[k][1])
                del self._cache[oldest_key]
            self._cache[key] = (value, _time_mod.monotonic())

_target_cache = _LRUCacheTTL(max_items=100, ttl_seconds=600)


def _normalize_occasion(text: str) -> str:
    """Normalize request text to a canonical cache key."""
    t = text.lower().strip()
    t = _re.sub(r'^(make me |give me |put together |i need |i want |create |build )', '', t)
    t = _re.sub(r'\b(an?|the|some|a)\b', '', t)
    t = _re.sub(r'\s+', ' ', t).strip()
    return t


# --- 2.15: Taste context for target inference ---
_EXPLORATION_KEYWORDS = _re.compile(
    r'\b(surprise me|something different|switch it up|try something new|'
    r'something unexpected|change it up|mix it up|out of my comfort)\b',
    _re.IGNORECASE,
)

def _build_taste_prior(user_profile: Dict, request_text: str = '') -> str:
    """Build a compact taste context block for target inference prompts.

    Returns a prompt fragment (~50-80 tokens) that provides soft style priors.
    Returns empty string if no taste data is available, or if the request is
    an exploration request ("surprise me", "something different").

    The block is framed as a SOFT PRIOR that the request always overrides.
    """
    if not user_profile:
        return ''

    # Exploration bypass: suppress taste for "surprise me" requests
    # BUT preserve formality range (occasion constraints > taste)
    is_exploration = bool(_EXPLORATION_KEYWORDS.search(request_text))

    style_prefs = user_profile.get('style_preferences') or {}
    color_prefs = user_profile.get('color_preferences') or {}

    parts = []

    # Vibes / style (skip for exploration)
    if not is_exploration:
        preferred_vibes = style_prefs.get('preferred_vibes') or style_prefs.get('pattern_preferences') or []
        if isinstance(preferred_vibes, list) and preferred_vibes:
            parts.append(f"- Preferred vibes: {', '.join(preferred_vibes[:4])}")

        fit = style_prefs.get('fit_preference')
        if fit:
            parts.append(f"- Fit preference: {fit}")

    # Color preferences (skip for exploration)
    if not is_exploration:
        gravitates = color_prefs.get('gravitates_toward') or []
        if isinstance(gravitates, list) and gravitates:
            parts.append(f"- Preferred colors: {', '.join(gravitates[:4])}")

        avoids = color_prefs.get('avoids') or []
        if isinstance(avoids, list) and avoids:
            parts.append(f"- Avoid these colors: {', '.join(avoids[:3])}")

    # Formality range (ALWAYS include, even for exploration — occasion > taste)
    formality_range = style_prefs.get('formality_range') or {}
    if formality_range:
        low = formality_range.get('low', '')
        high = formality_range.get('high', '')
        if low or high:
            parts.append(f"- Formality sweet spot: {low} to {high}")

    if not parts:
        return ''

    header = ("USER STYLE CONTEXT (soft prior — the user's request ALWAYS overrides this. "
              "If the request specifies a color, occasion, or formality, use those exactly. "
              "This context only fills in gaps when the request is vague):")
    return header + '\n' + '\n'.join(parts)


# --- 2.17 / 2B: Adapter to transform taste ledger format → score_taste_alignment() input ---
_FORMALITY_LABEL_MAP = {
    'very_casual': 1, 'gym': 2, 'casual': 3, 'smart_casual': 5,
    'business_casual': 5, 'dressy': 6, 'formal': 7, 'business_formal': 8,
    'black_tie': 9, 'gala': 10,
}

def _taste_ledger_to_profile(user_profile: Dict) -> Optional[Dict]:
    """Transform taste ledger data into score_taste_alignment() input format.

    Taste ledger (user_style_dna):
        color_preferences: {gravitates_toward: [...], avoids: [...]}
        style_preferences: {fit_preference, formality_range: {low, high}, ...}

    score_taste_alignment() expects:
        {colors: [{name, count}], vibes: [{name, percentage}], formality: {min, max, avg}}

    Returns None if insufficient data for meaningful scoring.
    """
    if not user_profile:
        return None

    color_prefs = user_profile.get('color_preferences') or {}
    style_prefs = user_profile.get('style_preferences') or {}

    gravitates = color_prefs.get('gravitates_toward') or []
    formality_range = style_prefs.get('formality_range') or {}

    # Need at least colors OR formality to be useful
    if not gravitates and not formality_range:
        return None

    # Map colors: use count=3 (moderate weight — not as strong as Pinterest frequency)
    colors = [{"name": c, "count": 3} for c in gravitates[:8]]

    # Map vibes from preferred_vibes or pattern_preferences
    preferred_vibes = style_prefs.get('preferred_vibes') or style_prefs.get('pattern_preferences') or []
    vibes = [{"name": v, "percentage": 30} for v in preferred_vibes[:5]]

    # Map formality: string labels → int 1-10
    f_low = _FORMALITY_LABEL_MAP.get(formality_range.get('low', ''), 3)
    f_high = _FORMALITY_LABEL_MAP.get(formality_range.get('high', ''), 5)
    formality = {"min": f_low, "max": f_high, "avg": (f_low + f_high) / 2}

    _mapped = sum(1 for x in [colors, vibes, formality_range] if x)
    _total = 3
    logger.debug(f"[TASTE_ADAPTER] mapped {_mapped}/{_total} fields")

    return {
        "colors": colors,
        "vibes": vibes,
        "formality": formality,
    }


# --- 2.13: Skip LLM scoring for high-confidence results ---
# Shadow mode: log skip decisions without actually skipping. Set to 'true' after backtest validation.
SKIP_LLM_SCORING_LIVE = os.getenv('SKIP_LLM_SCORING', 'false').lower() == 'true'

# --- 2.14: Max candidates for LLM scoring ---
MAX_LLM_SCORING_CANDIDATES = int(os.getenv('MAX_LLM_SCORING_CANDIDATES', '5'))

# --- Token budget for batch LLM scoring (output tokens per candidate) ---
# Derived from: score_outfit_from_items uses max_tokens=1000 for 1 candidate (via analyze_with_vision).
# Batch scoring asks for lighter output (~150-180 tokens/candidate observed). 200 provides 25% headroom.
_BATCH_TOKENS_PER_CANDIDATE = int(os.getenv('BATCH_TOKENS_PER_CANDIDATE', '200'))

# --- LLM scoring timeout (seconds) ---
_LLM_SCORING_TIMEOUT = float(os.getenv('LLM_SCORING_TIMEOUT', '8.0'))

# --- Semantic retrieval toggle ---
# CLIP retrieval already fetches visually similar items per slot. The semantic query adds
# formality/vibe pre-filtering which is redundant with score_item_against_targets().
# For small-medium closets (<200 items), CLIP and semantic retrieve heavily overlapping sets.
# Disabling semantic halves DB round-trips from 14 to 7 per generation.
_USE_SEMANTIC_RETRIEVAL = os.getenv('USE_SEMANTIC_RETRIEVAL', 'true').lower() == 'true'

# --- 3A: Post-selection scorecard audit (sync, logging-only) ---
# When enabled, runs OutfitScorecard.evaluate() on the winning outfit after selection.
# Adds ~2s latency (GPT-4o call). Off by default — enable for quality data collection.
_ENABLE_SCORECARD_AUDIT = os.getenv('ENABLE_SCORECARD_AUDIT', 'false').lower() == 'true'

# --- Feature flags for scoring changes (Waves 1-3) ---
# Enable binary-search regression debugging by flipping individual flags.
# Remove these post-TestFlight once changes are validated.
_ENABLE_NEUTRAL_FLOOR = True          # 1D: neutrals score min 0.5 on palette
_ENABLE_TONE_ALL_PAIRS = True         # 1C: set-based warm/cool check
_ENABLE_COLOR_HARMONY_PENALTY = True  # 2D: penalize 3+ non-neutral colors
_ENABLE_COHERENCE_REWARDS = True      # 3B: fitted+wide, tonal, accent bonuses


# =============================================================================
# OCCASION-AWARE SCORING WEIGHTS
# =============================================================================
# Each profile redistributes weights to prioritize what matters for that occasion type.
# All profiles MUST sum to 1.0 — enforced at startup.
OCCASION_WEIGHT_PROFILES = {
    "athletic": {"formality": 0.20, "vibe": 0.40, "palette": 0.10, "weather": 0.15, "profile": 0.15},
    "formal":   {"formality": 0.40, "vibe": 0.20, "palette": 0.15, "weather": 0.10, "profile": 0.15},
    "date":     {"formality": 0.30, "vibe": 0.30, "palette": 0.15, "weather": 0.10, "profile": 0.15},
    "outdoor":  {"formality": 0.15, "vibe": 0.30, "palette": 0.15, "weather": 0.25, "profile": 0.15},
    "default":  {"formality": 0.30, "vibe": 0.30, "palette": 0.20, "weather": 0.10, "profile": 0.10},
}

# Occasion keyword → profile mapping
OCCASION_TO_PROFILE = {
    "gym": "athletic", "workout": "athletic", "exercise": "athletic", "run": "athletic",
    "yoga": "athletic", "training": "athletic", "sport": "athletic",
    "formal": "formal", "wedding": "formal", "gala": "formal", "interview": "formal",
    "business": "formal", "meeting": "formal", "presentation": "formal",
    "date": "date", "dinner": "date", "evening": "date", "cocktail": "date",
    "hike": "outdoor", "hiking": "outdoor", "camping": "outdoor", "outdoor": "outdoor",
    "beach": "outdoor", "picnic": "outdoor",
}

# Startup validation
for _profile_name, _weights in OCCASION_WEIGHT_PROFILES.items():
    _total = sum(_weights.values())
    assert abs(_total - 1.0) < 1e-6, f"Weight profile '{_profile_name}' sums to {_total}, must be 1.0"


def blend_weight_profiles(profiles: List[tuple]) -> Dict[str, float]:
    """Blend multiple weight profiles by confidence.

    Args:
        profiles: List of (profile_name, confidence) tuples where confidence is 0-1.

    Returns:
        Blended weight dict summing to 1.0.
    """
    if not profiles:
        return OCCASION_WEIGHT_PROFILES["default"].copy()

    keys = list(OCCASION_WEIGHT_PROFILES["default"].keys())
    blended = {k: 0.0 for k in keys}
    total_weight = sum(conf for _, conf in profiles)

    if total_weight < 1e-6:
        return OCCASION_WEIGHT_PROFILES["default"].copy()

    for profile_name, confidence in profiles:
        profile = OCCASION_WEIGHT_PROFILES.get(profile_name, OCCASION_WEIGHT_PROFILES["default"])
        norm_conf = confidence / total_weight
        for k in keys:
            blended[k] += profile[k] * norm_conf

    return blended


def get_occasion_weight_profile(occasion: str) -> Dict[str, float]:
    """Resolve occasion string to a weight profile, blending when multiple profiles match."""
    occasion_lower = occasion.lower()

    matched_profiles = []
    for keyword, profile_name in OCCASION_TO_PROFILE.items():
        if keyword in occasion_lower:
            matched_profiles.append((profile_name, 1.0))

    # Deduplicate profile names (keep highest confidence)
    seen = {}
    for name, conf in matched_profiles:
        if name not in seen or conf > seen[name]:
            seen[name] = conf
    unique_profiles = [(name, conf) for name, conf in seen.items()]

    if not unique_profiles:
        logger.debug(f"[WEIGHTS] Occasion '{occasion}' no keyword match -> default profile")
        return OCCASION_WEIGHT_PROFILES["default"].copy()

    if len(unique_profiles) == 1:
        profile_name = unique_profiles[0][0]
        logger.debug(f"[WEIGHTS] Occasion '{occasion}' -> single profile '{profile_name}'")
        return OCCASION_WEIGHT_PROFILES[profile_name].copy()

    blended = blend_weight_profiles(unique_profiles)
    profile_names = [p[0] for p in unique_profiles]
    logger.debug(f"[WEIGHTS] Occasion '{occasion}' -> blended profiles {profile_names}")
    return blended


# Occasion → preferred clothing styles for semantic pool injection
OCCASION_STYLES = {
    "athletic": ["sporty", "athletic", "activewear"],
    "formal":   ["formal", "professional", "classic", "elegant"],
    "date":     ["smart_casual", "elegant", "polished", "classic"],
    "outdoor":  ["sporty", "casual", "outdoor", "rugged"],
    "default":  ["casual", "smart_casual"],
}

def _get_preferred_styles_for_occasion(occasion: str) -> List[str]:
    """Map occasion to preferred clothing styles for semantic filtering."""
    occasion_lower = occasion.lower()
    for keyword, profile_name in OCCASION_TO_PROFILE.items():
        if keyword in occasion_lower:
            return OCCASION_STYLES.get(profile_name, OCCASION_STYLES["default"])
    return OCCASION_STYLES["default"]


# =============================================================================
# VARIABILITY HELPERS
# =============================================================================

def weighted_sample(
    candidates: List[Dict],
    k: int,
    score_key: str = 'composite_score',
    temperature: float = None
) -> List[Dict]:
    """
    Sample k items with probability proportional to softmax(scores/temperature).

    Uses numpy for efficient sampling without replacement.

    Sampling temperature calibration:
    - 0.3: top item wins ~70% (conservative)
    - 0.5: top item wins ~50% (balanced) <- default
    - 1.0: nearly uniform (chaotic)

    Args:
        candidates: List of scored items
        k: Number of items to sample
        score_key: Key containing the score to use for weighting
        temperature: Controls randomness (lower = more deterministic).
                     If None, uses VARIABILITY_TEMPERATURE env var.

    Returns:
        List of k sampled items (may be fewer if candidates < k)
    """
    if len(candidates) <= k:
        return candidates.copy() if candidates else []

    if k == 0:
        return []

    temp = temperature if temperature is not None else VARIABILITY_TEMPERATURE

    # Extract scores, ensure non-negative
    scores = np.array([max(c.get(score_key, 0), 0.01) for c in candidates])

    # Softmax with temperature
    weights = np.exp((scores - scores.max()) / temp)
    probs = weights / weights.sum()

    # Sample without replacement using numpy
    indices = np.random.choice(len(candidates), size=k, replace=False, p=probs)
    return [candidates[i] for i in indices]


def compute_adaptive_half_life(recent_outfits: List[Dict]) -> float:
    """Compute adaptive recency half-life based on user's generation frequency.

    Daily users get a shorter half-life (~2 days) so items rotate faster.
    Weekly users get a longer half-life (~5-7 days) to avoid penalizing their small set.
    Falls back to 3.0 if insufficient data (< 3 outfits).

    Returns: half-life in days, clamped to [1.5, 7.0].
    """
    if len(recent_outfits) < 3:
        return 3.0

    dates = []
    for outfit in recent_outfits:
        created_at = outfit.get('created_at')
        if not created_at:
            continue
        if isinstance(created_at, str):
            try:
                created_at = datetime.fromisoformat(created_at.replace('Z', '+00:00'))
            except (ValueError, TypeError):
                continue
        if hasattr(created_at, 'replace'):
            created_at = created_at.replace(tzinfo=None)
        dates.append(created_at)

    if len(dates) < 3:
        return 3.0

    dates.sort(reverse=True)
    intervals = [(dates[i] - dates[i + 1]).total_seconds() / 86400
                 for i in range(min(len(dates) - 1, 10))]

    if not intervals:
        return 3.0

    avg_interval = sum(intervals) / len(intervals)
    half_life = max(1.5, min(7.0, avg_interval * 1.5))
    return round(half_life, 1)


def calculate_item_recency_penalty(
    item_id: str,
    recent_outfits: List[Dict],
    half_life_days: float = 3.0,
    max_penalty: float = 0.15
) -> float:
    """
    Calculate item-level recency penalty with exponential decay.

    Items worn recently get higher penalty; penalty decays over time.
    This is applied at composite_score calculation for item-level variety.

    Decay calibration:
    - half_life_days=3: penalty halves every 3 days
    - max_penalty=0.15: noticeable but not disqualifying

    Args:
        item_id: Item to check
        recent_outfits: List of recent outfit dicts with 'item_ids' and 'created_at'
        half_life_days: Days for penalty to decay by 50%
        max_penalty: Maximum penalty amount

    Returns:
        Penalty amount (0.0 to max_penalty)
    """
    now = datetime.now()

    for outfit in recent_outfits:
        item_ids = outfit.get('item_ids', [])
        if not item_ids:
            continue

        # Check if this item was in this outfit
        if str(item_id) in [str(iid) for iid in item_ids]:
            created_at = outfit.get('created_at')
            if not created_at:
                continue

            # Handle both datetime and string formats
            if isinstance(created_at, str):
                try:
                    created_at = datetime.fromisoformat(created_at.replace('Z', '+00:00'))
                except (ValueError, TypeError):
                    continue

            # Remove timezone info for comparison
            if hasattr(created_at, 'replace'):
                created_at = created_at.replace(tzinfo=None)

            # Use fractional days for finer granularity
            days_since = (now - created_at).total_seconds() / 86400

            # True half-life decay: penalty * exp(-ln(2) * days / half_life)
            # At half_life days, penalty is exactly 50% of max
            return max_penalty * math.exp(-math.log(2) * days_since / half_life_days)

    return 0.0


# =============================================================================
# CACHED SINGLETONS
# =============================================================================

# Global cache for OpenAI client (avoid re-initialization overhead)
_openai_client_cache = None


def get_openai_client():
    """
    Get cached OpenAI client instance.
    Avoids re-initialization overhead on repeated calls.
    
    Returns:
        OpenAIClient instance
    """
    global _openai_client_cache
    
    if _openai_client_cache is None:
        _openai_client_cache = OpenAIClient()
    
    return _openai_client_cache


# =============================================================================
# SCORECARD INTEGRATION
# =============================================================================

def filter_candidates_with_scorecard(
    candidates: List[Dict],
    targets: Dict,
    min_gate_cap: float = 3.5,   # Tightened: was 3.0 (off-by-one meant gates at 3.0 never filtered)
    max_penalty: float = 4.0,    # Start loose, tighten based on metrics
    recent_outfit_item_ids: set = None,  # For recency penalty
    anchor_item_ids: set = None          # Exempt from recency penalty
) -> List[Dict]:
    """
    Fast deterministic filtering using gates + penalties.

    Runs BEFORE any LLM call to reduce candidates.
    Zero LLM cost - pure deterministic checks.

    Threshold Tuning Guide:
    - Week 1: min_gate_cap=3.0, max_penalty=4.0 (expect ~20-30% filter rate)
    - Week 2: min_gate_cap=3.5, max_penalty=3.5 (expect ~40-50% filter rate)
    - Week 3+: min_gate_cap=4.0, max_penalty=3.0 (expect ~50-60% filter rate)

    ⚠️ If filter_rate > 70%, thresholds are too strict!
    """
    try:
        from methods.scorecard_gates import ScorecardGates
        from methods.scorecard_penalties import ScorecardPenalties
        from methods.scorecard_adapter import normalize_outfit
    except ImportError as e:
        logger.warning(f"Scorecard modules not available: {e}. Skipping filter.")
        return candidates
    
    # Ensure targets has 'formality' on 1-10 scale for scorecard gates
    scorecard_targets = dict(targets)  # Copy to avoid mutation
    if 'formality' not in scorecard_targets and 'target_formality' in scorecard_targets:
        scorecard_targets['formality'] = scorecard_targets['target_formality']  # Already 1-10
    
    gates = ScorecardGates()
    penalties = ScorecardPenalties()
    
    filtered = []
    for idx, candidate in enumerate(candidates):
        try:
            items = normalize_outfit(candidate['item_details'])
        except (ValueError, KeyError) as e:
            logger.error(f"Scorecard normalization failed for candidate {idx}: {e}")
            logger.error(f"  Item details keys: {[list(item.keys()) for item in candidate['item_details']]}")
            # Skip this candidate but continue with others
            continue
        except Exception as e:
            # Catch Pydantic ValidationError and other exceptions - show FULL error
            import traceback
            logger.error(f"Scorecard normalization error for candidate {idx}:")
            logger.error(f"  Error type: {type(e).__name__}")
            logger.error(f"  Full message: {str(e)}")
            # Log first item's actual values for debugging
            if candidate.get('item_details'):
                first_item = candidate['item_details'][0]
                logger.error(f"  First item sample: item_id={first_item.get('item_id')}, category={first_item.get('category')}, semantic_data type={type(first_item.get('semantic_data'))}")
            # Skip this candidate but continue with others
            continue
        
        # Check gates - use scorecard_targets with converted formality
        gate_results = gates.check_all_gates(items, scorecard_targets)
        gate_cap = min(g.score_cap for g in gate_results)
        
        # Log gate details for debugging
        triggered_gates = [g for g in gate_results if g.triggered]
        if triggered_gates:
            logger.info(f"[SCORECARD] Candidate {idx}: gates triggered: {[(g.gate_name.value, g.score_cap) for g in triggered_gates]}")
        
        # Skip if hard gate triggered with low cap
        if gate_cap <= min_gate_cap:
            logger.debug(f"Filtered out: gate_cap={gate_cap}")
            continue
        
        # Check penalties (including recency penalty for variability)
        penalty_results = penalties.check_all_penalties(
            items,
            scorecard_targets,
            recent_outfit_item_ids=recent_outfit_item_ids,
            anchor_item_ids=anchor_item_ids
        )
        total_penalty = sum(p.penalty_amount for p in penalty_results if p.triggered)
        
        # Skip if too many penalties
        if total_penalty > max_penalty:
            logger.debug(f"Filtered out: penalty={total_penalty}")
            continue
        
        # Store for ranking later
        candidate['_gate_cap'] = gate_cap
        candidate['_total_penalty'] = total_penalty
        filtered.append(candidate)
    
    # Telemetry for threshold tuning - use WARNING to ensure visibility
    filter_rate = 1 - len(filtered) / len(candidates) if candidates else 0
    if filtered:
        avg_gate_cap = sum(c['_gate_cap'] for c in filtered) / len(filtered)
        logger.warning(f"[FILTER_STATS] total={len(candidates)} "
                       f"filtered={len(candidates)-len(filtered)} "
                       f"filter_rate={filter_rate:.1%} "
                       f"avg_gate_cap={avg_gate_cap:.1f}")
    else:
        logger.warning(f"[FILTER_STATS] total={len(candidates)}, ALL FILTERED OUT!")
    
    return filtered


# =============================================================================
# OUTFIT TARGET INFERENCE
# =============================================================================

# Formality mappings for inferring from existing semantic data
_STYLE_TO_FORMALITY = {
    'formal': 8, 'business': 7, 'professional': 7, 'elegant': 8,
    'smart casual': 6, 'smart': 6, 'polished': 6,
    'casual': 4, 'relaxed': 3, 'comfortable': 3,
    'athletic': 2, 'sporty': 2, 'activewear': 2,
    'lounge': 1, 'sleepwear': 1,
    'streetwear': 4, 'urban': 4, 'vintage': 5, 'bohemian': 4,
    'preppy': 6, 'classic': 6, 'minimalist': 5,
}

_OCCASION_TO_FORMALITY = {
    'black tie': 10, 'gala': 10, 'wedding': 8, 'formal event': 9,
    'office': 7, 'business': 7, 'interview': 7, 'meeting': 7,
    'date': 6, 'dinner': 6, 'brunch': 5,
    'everyday': 4, 'casual': 4, 'weekend': 3,
    'outdoor': 3, 'travel': 4, 'errands': 3,
    'gym': 2, 'workout': 2, 'lounge': 1, 'home': 1,
}

_FEEL_TO_VIBES = {
    'edgy': ['edgy', 'bold'],
    'cozy': ['cozy', 'comfortable'],
    'smart': ['polished', 'put-together'],
    'professional': ['professional', 'clean'],
    'summer-ready': ['fresh', 'light'],
    'relaxed': ['relaxed', 'easy'],
    'elegant': ['elegant', 'refined'],
    'sporty': ['athletic', 'active'],
    'vintage': ['vintage', 'retro'],
    'minimalist': ['minimal', 'clean'],
    'bold': ['bold', 'statement'],
}


def infer_formality_from_semantics(semantic_data: Dict) -> int:
    """
    Derive formality score (1-10) from existing semantic fields.
    
    Uses style, occasion, and feel to estimate formality level.
    This is a bridge function until we add explicit formality to semantic extraction.
    
    Args:
        semantic_data: Item's semantic_data dict from database
        
    Returns:
        Formality score 1-10 (1=very casual, 10=black tie)
    """
    if not semantic_data:
        return 5  # Default middle
    
    scores = []
    
    # Check style field
    style = semantic_data.get('style', '').lower()
    for key, formality in _STYLE_TO_FORMALITY.items():
        if key in style:
            scores.append(formality)
            break
    
    # Check occasion field
    occasion = semantic_data.get('occasion', '').lower()
    for key, formality in _OCCASION_TO_FORMALITY.items():
        if key in occasion:
            scores.append(formality)
            break
    
    # Check feel field for hints
    feel = semantic_data.get('feel', '').lower()
    if 'professional' in feel or 'elegant' in feel:
        scores.append(7)
    elif 'cozy' in feel or 'relaxed' in feel:
        scores.append(3)
    elif 'edgy' in feel:
        scores.append(4)
    
    if scores:
        return round(sum(scores) / len(scores))
    return 5  # Default middle


def infer_vibes_from_semantics(semantic_data: Dict) -> List[str]:
    """
    Derive vibe tags from existing semantic fields.
    
    Maps style, feel, and occasion to a list of aesthetic vibes.
    This is a bridge function until we add explicit vibes to semantic extraction.
    
    Args:
        semantic_data: Item's semantic_data dict from database
        
    Returns:
        List of 1-3 vibe strings (e.g., ["minimal", "clean"])
    """
    if not semantic_data:
        return ['versatile']
    
    vibes = set()
    
    # Map feel to vibes
    feel = semantic_data.get('feel', '').lower()
    for key, vibe_list in _FEEL_TO_VIBES.items():
        if key in feel:
            vibes.update(vibe_list)
    
    # Map style to vibes
    style = semantic_data.get('style', '').lower()
    if style:
        vibes.add(style)
    
    # Add material-based vibes
    material = (semantic_data.get('material') or '').lower()
    if material in ['leather', 'denim']:
        vibes.add('edgy')
    elif material in ['silk', 'satin', 'velvet']:
        vibes.add('elegant')
    elif material in ['cotton', 'linen']:
        vibes.add('casual')
    elif material in ['wool', 'cashmere']:
        vibes.add('cozy')
    
    # Limit to 3 vibes
    return list(vibes)[:3] if vibes else ['versatile']


# =============================================================================
# 2.11: Fast-path deterministic target resolution
# =============================================================================

def _derive_season_from_temp(temp_f: float) -> str:
    """Derive season from temperature for fast-path targets.
    Matches the season strings used in closet_items.season column
    so SQL WHERE season = %s filters work correctly.
    """
    if temp_f >= 75:
        return 'Summer'
    elif temp_f >= 65:
        return 'Spring'
    elif temp_f >= 55:
        return 'Fall'
    else:
        return 'Winter'


def try_fast_path_targets(request_text: str, context: Dict) -> Optional[Dict]:
    """
    Attempt to resolve outfit targets deterministically from common occasion keywords.
    Returns None if the request is ambiguous, has complex color requests, or doesn't
    match any known pattern — caller should fall through to LLM inference.

    Saves ~1-2s by eliminating Call #1 for unambiguous requests.

    NOTE for task 2.15: When taste context injection is added to infer_outfit_targets(),
    fast-path results will still receive taste personalization via the post-processing
    steps in create_outfit() (adjust_targets_with_dials, color palette merge).
    If 2.15 adds taste injection *inside the LLM prompt* only, a
    _apply_taste_overrides() post-processor should be added to both paths.
    """
    text = request_text.strip()

    # Disqualify: complex/subjective color requests need LLM interpretation
    if _COMPLEX_COLOR_KEYWORDS.search(text):
        logger.info(f"[FAST_PATH] Skipped: complex color in request")
        return None

    # Disqualify: multi-intent or complex qualifier requests
    if _COMPLEX_QUALIFIER.search(text):
        logger.info(f"[FAST_PATH] Skipped: complex qualifier or multi-intent detected")
        return None

    # Disqualify: negative constraints, time pressure, layering, gender expression
    # These need LLM interpretation (rules 7-11 in the prompt)
    _needs_llm = _re.search(
        r"\b(don'?t want|no (pants|dress|skirt|sneakers|heels|jeans|shorts)|"
        r"not wear|without (pants|dress)|"
        r"20 minutes|running late|in a rush|no time|quick|"
        r"layers|layered|peel off|removable|"
        r"feminine|masculine|masc\b|androgynous|gender|"
        r"sexy|sultry|edgy|bold today)\b",
        text, _re.IGNORECASE
    )
    if _needs_llm:
        logger.info(f"[FAST_PATH] Skipped: needs LLM rules ({_needs_llm.group()[:30]})")
        return None

    # Match against patterns (first match wins — patterns ordered by specificity)
    matched_occasion = None
    for pattern, occasion_key, weather_override in _FAST_PATH_PATTERNS:
        if pattern.search(text):
            matched_occasion = occasion_key
            break

    if not matched_occasion:
        logger.info(f"[FAST_PATH] No occasion match for: '{text[:50]}'")
        return None

    # Deep-copy the template to avoid mutating the constant
    targets = _copy.deepcopy(FAST_PATH_TARGETS[matched_occasion])

    # Handle simple color overrides (Tier 1: black, white, navy, gray)
    simple_color_match = _SIMPLE_COLOR_PATTERN.search(text)
    if simple_color_match:
        color = simple_color_match.group(2).lower()
        if color == 'grey':
            color = 'gray'
        override_palette = _SIMPLE_COLOR_OVERRIDES.get(color)
        if override_palette:
            targets['target_palette'] = override_palette
            targets['explicit_color_requested'] = True
            logger.info(f"[FAST_PATH] Simple color override: {color} -> {override_palette}")

    # Derive weather + season from context
    from services.clothing_taxonomy import WEATHER_LAYER_RULES
    weather = targets['weather']

    if context and context.get('weather'):
        ctx_weather = context['weather']
        if isinstance(ctx_weather, dict) and 'conditions' in ctx_weather:
            temp = ctx_weather.get('temp_f')
            if temp is not None:
                if temp >= 85: weather = 'Hot'
                elif temp >= 70: weather = 'Warm'
                elif temp >= 55: weather = 'Mild'
                elif temp >= 40: weather = 'Cool'
                else: weather = 'Cold'
                targets['weather'] = weather
                targets['season'] = _derive_season_from_temp(temp)
        elif isinstance(ctx_weather, str):
            weather = ctx_weather
            targets['weather'] = weather

    rules = WEATHER_LAYER_RULES.get(weather, WEATHER_LAYER_RULES['Mild'])
    all_active = set(rules.get('required', [])) | set(rules.get('suggested', [])) | set(rules.get('pick_one', []))
    targets['weather_layer_rules'] = rules
    targets['layers'] = {
        'top':         any(s in all_active for s in ('base', 'mid', 'under', 'outer')),
        'bottom':      'bottom' in all_active,
        'outer':       'outer' in all_active,
        'shoes':       'feet' in rules.get('required', []),
        'accessories': 'accent' in all_active,
    }

    logger.info(f"[FAST_PATH] Resolved '{matched_occasion}' deterministically: "
                f"formality={targets['target_formality']}, vibes={targets['target_vibes']}, "
                f"weather={weather}, season={targets['season']}")
    return targets


async def infer_outfit_targets(
    user_profile: Dict,
    request_text: str,
    context: Dict,
    llm_client: Any
) -> Dict:
    """
    Convert user's free-text request + profile + context into a structured target outfit spec.
    
    This function uses the LLM to interpret the user's natural language request and
    convert it into actionable numeric targets for the outfit generation pipeline.
    It does NOT fetch any closet items - it only produces a spec describing what
    kind of outfit the user wants.
    
    Args:
        user_profile: User preferences dict with keys like:
            - style_preferences: {"vibes": [...], "avoid": [...]}
            - color_preferences: {"favorites": [...], "avoid": [...]}
            - formality_range: {"min": 3, "max": 7}
        request_text: User's natural language request (e.g., "rooftop date, 60°F, comfy but not sloppy")
        context: Additional context dict with keys like:
            - weather: {"temp_f": 60, "conditions": "clear"}
            - time_of_day: "evening"
            - calendar_event: "date"
        llm_client: Initialized LLM client (e.g., OpenAIClient instance)
        
    Returns:
        Dict with structured outfit targets:
        {
            "target_formality": int (1-10),
            "target_vibes": List[str],
            "target_palette": List[str],
            "layers": {
                "top": bool,
                "bottom": bool,
                "outer": bool,
                "shoes": bool,
                "accessories": bool
            },
            "risk_tolerance": float (0.0-1.0),
            # Backward compatibility fields:
            "occasion": str,
            "season": str,
            "weather": str
        }
    
    Note:
        This is a pure function with no database access. It only interprets
        the request and returns a spec for downstream filtering/scoring.
    """
    # 2.11: Try deterministic fast-path before LLM call
    fast_path_result = try_fast_path_targets(request_text, context)
    if fast_path_result is not None:
        return fast_path_result

    # 2.12: Check target inference cache (for LLM results only — fast-path handles common cases)
    # Include user_id to prevent cross-user cache contamination when taste context is added (2.15)
    _cache_uid = (context or {}).get('user_id', '')
    _cache_key = f"{_cache_uid}:{_normalize_occasion(request_text)}:{(context or {}).get('weather', '')}:{(context or {}).get('season', '')}"
    cached = _target_cache.get(_cache_key)
    if cached is not None:
        logger.info(f"[TARGET_CACHE] Hit for key: '{_cache_key[:50]}'")
        return _copy.deepcopy(cached)

    logger.info(f"Inferring outfit targets from request: '{request_text[:50]}...'")

    # Build the prompt
    system_prompt = """You are a fashion planner for Mira, an AI personal stylist.

Convert the user's outfit request into a precise JSON specification. Do NOT invent clothing items.
Only describe TARGET attributes that the outfit should have.

CRITICAL RULES:
1. EXPLICIT COLOR REQUESTS → Put that color FIRST in target_palette
   - "red outfit" → target_palette: ["red", "burgundy", "black"]
   - "colorful/bright" → target_palette: ["blue", "yellow", "green", "orange"]

2. WEATHER/TEMPERATURE REQUESTS → Set weather appropriately
   - "warm outfit" / "cozy outfit" / "cold weather" → weather: "Cold"
   - "cool/breezy outfit" → weather: "Cool"
   - "summer outfit" / "light outfit" → weather: "Hot"
   - "light layers" / "something I can take off" in warm weather → weather: "Mild" (NOT Hot — user wants removable layers)

3. OCCASION/FORMALITY → Set target_formality correctly
   - "gym/workout/athletic" → 1-2, vibes: ["sporty", "athletic", "functional"]
   - "casual/lounging/errands" → 2-4
   - "brunch/day out/cute outfit" → 4-5, vibes: ["cute", "put-together"]
   - "date/dinner/evening out" → 5-7, vibes: ["romantic", "elegant", "polished"]
   - "work/business casual" → 5-6
   - "formal/interview/wedding" → 7-9
   - "black tie" → 10

4. GYM/ATHLETIC requests MUST have sporty vibes, low formality:
   - "gym outfit" → formality=1-2, vibes=["sporty", "athletic"], NOT "romantic" or "elegant"

5. DATE requests MUST have romantic/elegant vibes, moderate-high formality:
   - "date outfit" → formality=5-7, vibes=["romantic", "elegant", "polished"], NOT "sporty"

6. For VAGUE requests ("make me an outfit"), use neutral defaults

7. NEGATIVE CONSTRAINTS → If the user says they DON'T want a specific clothing type:
   - "no pants" / "don't want pants" → excluded_categories: ["pants", "trousers", "track pants", "joggers", "shorts"]
   - "no dresses" → excluded_categories: ["dress"]
   - "no skirts" → excluded_categories: ["skirt"]
   - "no sneakers" → excluded_categories: ["sneakers"]
   - If no negative constraints mentioned → excluded_categories: []

8. TIME PRESSURE → "20 minutes", "quick", "running late", "in a rush", "just make it work":
   - Lower formality by 1-2 points from what the occasion would normally call for
   - Prefer vibes like "effortless" and "minimal"
   - EXCEPTION: if a formal occasion is also mentioned ("running late to my interview"), keep formal formality

9. LAYERING → "layers", "layered", "peel off", "removable", "throw on a jacket":
   - Set layering_requested=true
   - The outfit MUST include at least a mid-layer (cardigan, light jacket) or outer layer

10. GENDER/STYLE DIRECTION:
   - Feminine cues ("feminine", "girly", "flowy") → preferred_categories: ["dress", "skirt", "blouse"]
   - Masculine cues ("masc", "masculine", "sharp") → preferred_categories: ["blazer", "shirt", "trousers"]
   - Androgynous cues ("androgynous", "gender-neutral") → preferred_categories: ["oversized tops", "straight-leg pants"]
   - No direction → preferred_categories: []

11. STYLE SPECIFICITY → When the user gives a specific style direction, that word MUST appear in target_vibes:
   - "sexy" → include "sexy" (not just "romantic")
   - "edgy" → include "edgy" (not just "minimal")
   - "bold" → include "bold" (not just "classic")
   - "cozy" → include "cozy" (not just "comfortable")
   - "professional but not boring" → include BOTH "professional" AND one risk element like "bold" or "creative"
   - Do NOT replace the user's actual words with safer synonyms"""

    # Helper to serialize datetime objects
    def json_serializer(obj):
        if hasattr(obj, 'isoformat'):
            return obj.isoformat()
        raise TypeError(f'Object of type {type(obj).__name__} is not JSON serializable')

    # 2.15: Inject taste context as soft prior (replaces TEMPORARILY disabled user_profile)
    _taste_block = _build_taste_prior(user_profile, request_text)
    user_content = toon_encode({
        "request": request_text,
        "context": context or {}
    })
    
    response_schema = """{
  "target_formality": <int 1-10, where 1=very casual/loungewear, 5=smart casual, 10=black tie>,
  "target_vibes": [<list of 2-4 aesthetic descriptors like "minimal", "streetwear", "preppy", "edgy", "romantic", "classic">],
  "target_palette": [<list of 2-4 colors that would work well, e.g., "black", "navy", "cream", "olive">],
  "risk_tolerance": <float 0.0-1.0, where 0=very safe/classic, 1=experimental/bold>,
  "occasion": "<occasion category like 'date', 'work', 'casual outing'>",
  "season": "<Spring/Summer/Fall/Winter/All seasons>",
  "weather": "<Hot/Warm/Mild/Cool/Cold>",
  "anchor_category": "<'top' | 'pants' | null - which category should anchor this outfit?",
  "anchor_confidence": <float 0.0-1.0 - how confident? 0.7-0.9=strong contextual clue, 0.4-0.6=weak, <0.4=no preference>,
  "anchor_reason": "<brief explanation like 'formal_occasion', 'athletic_activity'>",
  "explicit_color_requested": <bool - true ONLY if the user explicitly mentioned a specific color in their request, e.g. "red outfit", "something in blue", "all black". False if colors are just inferred from occasion/style.>,
  "excluded_categories": [<list of clothing types the user explicitly doesn't want, e.g. ["pants", "trousers"]. Empty list [] if no exclusions.>],
  "layering_requested": <bool - true if user explicitly asks for layers or removable pieces. False otherwise.>,
  "preferred_categories": [<list of clothing categories to prioritize, e.g. ["dress", "skirt", "blouse"] for feminine requests. Empty list [] if no preference.>]
}

NOTE: For anchor_category, suggest 'top' if tops/shirts should define the look, 'pants' if bottoms should define the look, or null if no clear preference. Do NOT try to detect explicit garment mentions (e.g., 'jeans', 'sweater') - that's handled separately."""

    _taste_section = f"\n\n{_taste_block}" if _taste_block else ""
    full_prompt = f"""{system_prompt}{_taste_section}

USER REQUEST AND CONTEXT:
{user_content}

Respond with ONLY valid JSON matching this exact schema (no additional text):
{response_schema}"""

    # Default fallback values (Mild weather rules as baseline)
    from services.clothing_taxonomy import WEATHER_LAYER_RULES as _WLR
    _mild_rules = _WLR['Mild']
    defaults = {
        "target_formality": 5,
        "target_vibes": ["versatile", "put-together"],
        "target_palette": ["navy", "white", "gray"],
        "weather_layer_rules": _mild_rules,
        "layers": {
            "top": True,
            "bottom": True,
            "outer": False,
            "shoes": True,
            "accessories": False
        },
        "risk_tolerance": 0.3,
        "occasion": "casual",
        "season": "All seasons",
        "weather": "Mild",
        "excluded_categories": [],
        "layering_requested": False,
        "preferred_categories": [],
    }
    
    # Instrumentation: optional tiktoken for token counting
    try:
        import tiktoken as _tiktoken
        _enc = _tiktoken.encoding_for_model(OUTFIT_TARGET_MODEL)
    except Exception:
        _tiktoken = None
        _enc = None

    try:
        # Call LLM with instrumentation
        import time as _time

        _input_tokens = len(_enc.encode(full_prompt)) if _enc else len(full_prompt) // 4

        _call1_model = OUTFIT_TARGET_MODEL
        _call1_start = _time.time()

        result = await llm_client.analyze_with_text_async(
            prompt=full_prompt,
            max_tokens=300,
            temperature=0.3,  # Low temperature for consistent structured output
            model=_call1_model,  # Target inference — use stronger model for pipeline foundation
        )

        _call1_elapsed = _time.time() - _call1_start
        _output_text = str(result)
        _output_tokens = len(_enc.encode(_output_text)) if _enc else len(_output_text) // 4

        _finish_reason = result.pop('_finish_reason', 'unknown') if isinstance(result, dict) else 'unknown'

        logger.info(
            f"[CALL1_PERF] model={_call1_model} input_tokens={_input_tokens} "
            f"output_tokens={_output_tokens} "
            f"api_time={_call1_elapsed:.2f}s "
            f"finish_reason={_finish_reason}"
        )

        # Handle response format
        if isinstance(result, dict):
            if 'response' in result:
                # Raw text response - try to parse JSON
                try:
                    import re
                    response_text = result['response']
                    # Try to extract JSON from markdown code blocks
                    json_match = re.search(r'```json\s*\n?(.*?)\n?```', response_text, re.DOTALL)
                    if json_match:
                        parsed = json.loads(json_match.group(1))
                    else:
                        parsed = json.loads(response_text)
                    result = parsed
                except json.JSONDecodeError as e:
                    logger.warning(f"Failed to parse LLM response as JSON: {e}")
                    return defaults
            
            # Validate and fill missing fields
            targets = {}
            
            # target_formality: int 1-10
            formality = result.get('target_formality')
            if isinstance(formality, (int, float)) and 1 <= formality <= 10:
                targets['target_formality'] = int(formality)
            else:
                targets['target_formality'] = defaults['target_formality']
            
            # target_vibes: list of strings
            vibes = result.get('target_vibes')
            if isinstance(vibes, list) and all(isinstance(v, str) for v in vibes):
                targets['target_vibes'] = vibes[:4]  # Max 4 vibes
            else:
                targets['target_vibes'] = defaults['target_vibes']
            
            # target_palette: list of colors
            palette = result.get('target_palette')
            if isinstance(palette, list) and all(isinstance(c, str) for c in palette):
                targets['target_palette'] = palette[:4]  # Max 4 colors
            else:
                targets['target_palette'] = defaults['target_palette']
            
            # risk_tolerance: float 0-1
            risk = result.get('risk_tolerance')
            if isinstance(risk, (int, float)) and 0 <= risk <= 1:
                targets['risk_tolerance'] = float(risk)
            else:
                targets['risk_tolerance'] = defaults['risk_tolerance']
            
            # Backward compatibility fields
            targets['occasion'] = result.get('occasion', defaults['occasion'])
            targets['season'] = result.get('season', defaults['season'])
            targets['weather'] = result.get('weather', defaults['weather'])
            
            # Derive layer slots from weather via WEATHER_LAYER_RULES (replaces LLM-controlled layers)
            # The old flat `layers` dict is kept for backward compat with Step 4 (to be removed Day 4)
            from services.clothing_taxonomy import WEATHER_LAYER_RULES
            _weather = targets['weather']
            _rules = WEATHER_LAYER_RULES.get(_weather, WEATHER_LAYER_RULES['Mild'])
            _all_active = set(_rules.get('required', [])) | set(_rules.get('suggested', [])) | set(_rules.get('pick_one', []))
            targets['weather_layer_rules'] = _rules  # new: full rules dict for Day 4 Step 4 rewrite
            targets['layers'] = {
                # Map layer slots back to old bool flags for backward compat
                'top':         any(s in _all_active for s in ('base', 'mid', 'under', 'outer')),
                'bottom':      'bottom' in _all_active,
                'outer':       'outer' in _all_active,
                'shoes':       'feet' in _rules.get('required', []),
                'accessories': 'accent' in _all_active,
            }
            
            # Auto-anchor fields (V1.5)
            anchor_category = result.get('anchor_category')
            if anchor_category in ['top', 'pants']:
                targets['anchor_category'] = anchor_category
            else:
                targets['anchor_category'] = None
            
            anchor_confidence = result.get('anchor_confidence')
            if isinstance(anchor_confidence, (int, float)) and 0 <= anchor_confidence <= 1:
                targets['anchor_confidence'] = float(anchor_confidence)
            else:
                targets['anchor_confidence'] = 0.0
            
            targets['anchor_reason'] = result.get('anchor_reason', '')

            # Explicit color request detection (from LLM, not palette heuristic)
            targets['explicit_color_requested'] = bool(result.get('explicit_color_requested', False))

            # New target fields — type-coerce to guard against LLM returning wrong types
            # (e.g., string instead of list, int instead of bool)
            _exc = result.get('excluded_categories', [])
            targets.setdefault('excluded_categories', _exc if isinstance(_exc, list) else [])
            _lay = result.get('layering_requested', False)
            targets.setdefault('layering_requested', bool(_lay))
            _pref = result.get('preferred_categories', [])
            targets.setdefault('preferred_categories', _pref if isinstance(_pref, list) else [])

            # Deterministic fallback: parse negative constraints when LLM missed them
            if not targets.get('excluded_categories'):
                _neg_map = {
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?pants": ['pants', 'trousers', 'track pants', 'joggers', 'wide-leg pants'],
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?(?:a\s+)?dress": ['dress'],
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?(?:a\s+)?skirt": ['skirt'],
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?sneakers": ['sneakers'],
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?jeans": ['jeans'],
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?shorts": ['shorts'],
                }
                _excluded = []
                for _pat, _cats in _neg_map.items():
                    if _re.search(_pat, request_text, _re.IGNORECASE):
                        _excluded.extend(_cats)
                if _excluded:
                    targets['excluded_categories'] = _excluded
                    logger.info(f"[NEGATIVE] Parsed excluded categories from request: {_excluded}")

            logger.info(f"Inferred targets: formality={targets['target_formality']}, "
                       f"vibes={targets['target_vibes']}, risk={targets['risk_tolerance']}, "
                       f"weather={targets['weather']}, outer={targets['layers'].get('outer')}, "
                       f"slots_required={targets['weather_layer_rules'].get('required')}, "
                       f"anchor={targets.get('anchor_category')}:{targets.get('anchor_confidence', 0):.2f}")

            # 2.12: Cache successful LLM inference result
            _target_cache.put(_cache_key, targets)

            return targets
            
        else:
            logger.warning(f"Unexpected LLM response type: {type(result)}")
            return defaults
            
    except Exception as e:
        logger.error(f"Failed to infer outfit targets: {e}")
        return defaults


def score_item_against_targets(item: Dict, targets: Dict, user_profile: Dict = None) -> Dict[str, float]:
    """
    Score a single item against the target outfit spec using deterministic rules.
    
    This is a pure scoring function that compares item attributes against
    the structured targets from infer_outfit_targets(). No LLM calls.
    
    Args:
        item: Closet item dict with semantic_data
        targets: Target spec from infer_outfit_targets()
        user_profile: Optional user profile with style_preferences and color_preferences
        
    Returns:
        Dict with sub-scores and composite:
        {
            "formality_score": 0.0-1.0,
            "vibe_score": 0.0-1.0,
            "palette_score": 0.0-1.0,
            "profile_score": 0.0-1.0,  # How well item matches user's preferences
            "composite_score": 0.0-1.0
        }
    """
    semantic = item.get('semantic_data', {})
    
    # 1. Formality alignment (how close is item formality to target?)
    # Use explicit formality from semantic_data if available, otherwise fall back to inference
    if 'formality' in semantic and isinstance(semantic['formality'], (int, float)):
        item_formality = int(semantic['formality'])
    else:
        item_formality = infer_formality_from_semantics(semantic)
    
    target_formality = targets.get('target_formality', 5)
    formality_diff = abs(item_formality - target_formality)

    # For athletic occasions, use a tighter formality tolerance.
    # diff=2 (hoodie vs tank top) should create meaningful score separation,
    # not the 0.4 gap from the default scale which CLIP similarity easily overcomes.
    # Tighter scale: diff=1→0.67, diff=2→0.33, diff=3→0.0
    # Default scale: diff=1→0.80, diff=2→0.60, diff=3→0.40
    occasion = targets.get('occasion', '').lower()
    is_athletic = any(kw in occasion for kw in
                      ['gym', 'workout', 'athletic', 'exercise', 'sport', 'training', 'yoga', 'run'])
    formality_scale = 3.0 if is_athletic else 5.0
    formality_score = max(0.0, 1.0 - (formality_diff / formality_scale))

    # For shoes in elevated occasions (date, formal), sharpen formality discrimination.
    # Sneakers (score=0.4) → 0.25, loafers (score=1.0) → 1.0: widens the gap so
    # profile preference for casual footwear can't overcome formality deficit.
    item_cat = item.get('category', '').lower()
    if item_cat == 'shoes':
        occasion_profile = None
        for kw, pn in OCCASION_TO_PROFILE.items():
            if kw in occasion:
                occasion_profile = pn
                break
        if occasion_profile in ('formal', 'date'):
            formality_score = formality_score ** 1.5

    # 2. Vibe alignment (how many target vibes does item match?)
    # Use explicit vibes from semantic_data if available, otherwise fall back to inference
    if 'vibes' in semantic and isinstance(semantic['vibes'], list):
        item_vibes = set(v.lower() for v in semantic['vibes'])
    else:
        item_vibes = set(v.lower() for v in infer_vibes_from_semantics(semantic))
    
    # Add implied vibes based on item type (base_type)
    # This helps when semantic extraction didn't capture obvious vibes
    base_type = semantic.get('base_type', '').lower()
    type_implied_vibes = {
        'sweater': {'cozy', 'warm', 'comfortable'},
        'hoodie': {'cozy', 'casual', 'comfortable', 'sporty'},
        'cardigan': {'cozy', 'classic', 'layered'},
        'blazer': {'polished', 'sophisticated', 'professional'},
        'dress shirt': {'polished', 'professional', 'classic'},
        't-shirt': {'casual', 'relaxed', 'everyday'},
        'jacket': {'layered', 'versatile'},
        'leather jacket': {'edgy', 'cool', 'statement'},
        'trousers': {'polished', 'classic'},
        'jeans': {'casual', 'versatile', 'everyday'},
        'shorts': {'casual', 'relaxed', 'summer'},
    }
    
    for item_type, implied in type_implied_vibes.items():
        if item_type in base_type:
            item_vibes.update(implied)
            break
    
    # Strip generic vibes that match everything (no discriminative signal)
    item_vibes -= _VIBE_TOO_GENERIC

    target_vibes = set(v.lower() for v in targets.get('target_vibes', []))
    if target_vibes:
        # Embedding-based vibe matching (Issue #22): use FashionCLIP cosine
        # similarity between vibe terms for richer semantic matching.
        # Falls back to synonym expansion if embeddings are unavailable.
        vibe_embeddings = _get_vibe_embeddings()

        if vibe_embeddings is not None:
            # Embedding path: for each target vibe, find best-matching item vibe
            # Threshold raised from 0.7 → 0.85 after empirical testing showed
            # 96.3% of pairs exceeded 0.7 (see vibe_embedding_analysis report)
            VIBE_MATCH_THRESHOLD = 0.85
            matched_targets = 0
            for tv in target_vibes:
                best_sim = 0.0
                for iv in item_vibes:
                    sim = vibe_embedding_similarity(tv, iv)
                    best_sim = max(best_sim, sim)
                if best_sim >= VIBE_MATCH_THRESHOLD:
                    matched_targets += 1
            vibe_score = min(1.0, matched_targets / max(1, len(target_vibes)))
        else:
            # Fallback: synonym expansion
            vibe_synonyms = {
                'elegant': {'elegant', 'sophisticated', 'refined', 'classy', 'chic'},
                'romantic': {'romantic', 'elegant', 'feminine', 'soft', 'delicate'},
                'polished': {'polished', 'sophisticated', 'put-together', 'refined', 'classic'},
                'casual': {'casual', 'relaxed', 'everyday', 'laid-back', 'comfortable'},
                'classic': {'classic', 'timeless', 'traditional', 'elegant', 'sophisticated'},
                'sporty': {'sporty', 'athletic', 'activewear', 'gym', 'workout'},
                'edgy': {'edgy', 'bold', 'streetwear', 'urban', 'statement'},
                'bohemian': {'bohemian', 'boho', 'artsy', 'eclectic', 'free-spirited'},
                'minimalist': {'minimalist', 'minimal', 'clean', 'simple', 'understated'},
                'cozy': {'cozy', 'comfortable', 'warm', 'soft', 'relaxed'},
                'colorful': {'colorful', 'vibrant', 'bold', 'playful', 'fun', 'bright'},
                'vibrant': {'vibrant', 'colorful', 'bold', 'bright', 'playful', 'fun'},
                'fun': {'fun', 'playful', 'colorful', 'bold', 'quirky', 'whimsical'},
                'bold': {'bold', 'statement', 'vibrant', 'colorful', 'edgy', 'striking'},
                'playful': {'playful', 'fun', 'quirky', 'colorful', 'whimsical', 'bold'},
                'chill': {'chill', 'casual', 'relaxed', 'laid-back', 'comfortable', 'easy'},
                'dressy': {'dressy', 'formal', 'elegant', 'polished', 'sophisticated'},
                'effortless': {'effortless', 'casual', 'minimal', 'clean', 'relaxed'},
                'preppy': {'preppy', 'classic', 'polished', 'collegiate', 'clean-cut'},
                'streetwear': {'streetwear', 'urban', 'edgy', 'bold', 'casual'},
                'chic': {'chic', 'elegant', 'sophisticated', 'polished', 'refined'},
                'rugged': {'rugged', 'outdoorsy', 'tough', 'utility', 'durable'},
                'feminine': {'feminine', 'soft', 'delicate', 'romantic', 'graceful'},
                'masculine': {'masculine', 'structured', 'strong', 'tailored', 'sharp'},
                'retro': {'retro', 'vintage', 'throwback', 'nostalgic', 'classic'},
                'glam': {'glam', 'glamorous', 'luxe', 'dressy', 'sparkly', 'statement'},
                'loungy': {'loungy', 'cozy', 'comfortable', 'relaxed', 'soft', 'casual'},
            }
            expanded_targets = set()
            for vibe in target_vibes:
                expanded_targets.add(vibe)
                if vibe in vibe_synonyms:
                    expanded_targets.update(vibe_synonyms[vibe])
            expanded_item_vibes = set()
            for vibe in item_vibes:
                expanded_item_vibes.add(vibe)
                if vibe in vibe_synonyms:
                    expanded_item_vibes.update(vibe_synonyms[vibe])
            vibe_overlap = len(expanded_item_vibes & expanded_targets)
            vibe_score = min(1.0, vibe_overlap / max(1, len(target_vibes)))
        
        # PENALTY: Incompatible vibes (e.g., sporty item for romantic occasion)
        sporty_vibes = {'sporty', 'athletic', 'gym', 'workout', 'activewear'}
        romantic_vibes = {'romantic', 'elegant', 'polished', 'date', 'evening'}
        casual_vibes = {'casual', 'relaxed', 'everyday', 'loungewear'}
        formal_vibes = {'formal', 'professional', 'business', 'interview'}
        
        item_is_sporty = bool(item_vibes & sporty_vibes)
        target_is_romantic = bool(target_vibes & romantic_vibes)
        target_is_formal = bool(target_vibes & formal_vibes)
        
        # Sporty items are inappropriate for romantic/formal occasions
        if item_is_sporty and (target_is_romantic or target_is_formal):
            vibe_score = max(0.0, vibe_score - 0.5)  # Heavy penalty
    else:
        vibe_score = 0.5  # Neutral if no target vibes
    
    # 3. Palette alignment (does item color match target palette?)
    item_color = semantic.get('color', semantic.get('primary_color', '')).lower()
    item_color_secondary = semantic.get('secondary_color', '').lower()
    target_palette = [c.lower() for c in targets.get('target_palette', [])]
    
    palette_score = 0.0
    if target_palette:
        # Detect if this is an explicit color request (small palette = strict matching)
        strict_color_match = len(target_palette) <= 2
        
        # The FIRST color in palette is the primary/requested color
        primary_target_color = target_palette[0] if target_palette else None
        
        # SPECIAL CASE: "multicolor" items should score high for colorful/varied palettes
        if item_color in ['multicolor', 'multi-color', 'rainbow', 'colorful']:
            if len(target_palette) >= 3:  # Multiple colors requested = colorful outfit
                palette_score = 1.0  # Multicolor items are perfect for colorful requests
            else:
                palette_score = 0.5  # Neutral for specific color requests
        else:
            # Check if item matches the PRIMARY color (highest priority)
            if primary_target_color:
                if primary_target_color in item_color or item_color in primary_target_color:
                    palette_score = 1.0  # Perfect match to primary color
                else:
                    # Use perceptual color distance for nuanced matching
                    psim = color_perceptual_similarity(item_color, primary_target_color)
                    if psim >= 0.85:
                        palette_score = 0.9   # Very close perceptually
                    elif psim >= 0.65:
                        palette_score = 0.75  # Same family, moderate distance  # PROVISIONAL — validate against Phase 0 palette distribution
                    elif psim >= 0.5:
                        palette_score = 0.60  # Reasonable match — was 0.4, suppressed valid candidates  # PROVISIONAL

            # If not primary, check other colors in palette (lower score)
            if palette_score < 0.5:
                for target_color in target_palette[1:]:  # Skip primary, check secondary colors
                    if target_color in item_color or item_color in target_color:
                        palette_score = 0.6  # Match to secondary palette color
                        break
                    psim = color_perceptual_similarity(item_color, target_color)
                    if psim >= 0.7:
                        palette_score = max(palette_score, 0.60)  # PROVISIONAL — was 0.55
                    elif not strict_color_match and psim >= 0.5:
                        palette_score = max(palette_score, 0.4)
        
        # Bonus for secondary color match
        if item_color_secondary and item_color_secondary not in ['none', 'unknown']:
            for target_color in target_palette:
                if target_color in item_color_secondary:
                    palette_score = min(1.0, palette_score + 0.2)
                    break

        # Neutral color floor: universal mixing agents should never score below 0.5
        if _ENABLE_NEUTRAL_FLOOR and palette_score < 0.5 and item_color in NEUTRAL_COLORS:
            palette_score = 0.5
    else:
        palette_score = 0.5  # Neutral if no target palette
    
    # 3.5 Personal color palette alignment (biological — from selfie analysis)
    color_palette_score = 0.5  # Neutral default
    if USE_STYLING_PROFILE and user_profile and user_profile.get('color_palette'):
        color_palette_score = score_personal_color_palette(
            semantic, user_profile['color_palette']
        )
    
    # 4. User profile alignment (does item match user's style/color preferences?)
    profile_score = 0.5  # Neutral default
    if user_profile:
        style_prefs = user_profile.get('style_preferences', {})
        color_prefs = user_profile.get('color_preferences', {})
        
        profile_bonuses = 0
        profile_checks = 0
        
        # =====================================================
        # NORMALIZE PREFERENCES (support both original and Pinterest formats)
        # Pinterest fields:
        #   overall_style -> preferred_style
        #   color_palette -> color_preferences  
        #   style_keywords -> vibes
        #   preferred_fits -> fits
        # =====================================================
        
        # Get preferred style (original: preferred_style, Pinterest: overall_style)
        user_preferred_style = (
            style_prefs.get('preferred_style', '') or 
            style_prefs.get('overall_style', '')
        ).lower()
        
        # Get vibes (original: vibes, Pinterest: style_keywords)
        user_vibes_list = style_prefs.get('vibes', []) or style_prefs.get('style_keywords', [])
        user_vibes = set(v.lower() for v in user_vibes_list)
        
        # Get color preferences (original: color_preferences, Pinterest: color_palette)
        user_colors_list = style_prefs.get('color_preferences', []) or style_prefs.get('color_palette', [])
        user_colors = set(c.lower() for c in user_colors_list)
        
        # Get preferred fits (Pinterest-specific)
        user_fits = set(f.lower() for f in style_prefs.get('preferred_fits', []))
        
        # =====================================================
        # SCORING CHECKS
        # =====================================================
        
        # Check if item style matches user's preferred style
        item_style = semantic.get('style', '').lower()
        if user_preferred_style and item_style:
            profile_checks += 1
            # Also check against style_keywords for better matching
            style_words = user_preferred_style.split()
            if user_preferred_style in item_style or item_style in user_preferred_style:
                profile_bonuses += 1
            elif any(word in item_style for word in style_words):
                profile_bonuses += 0.5  # Partial match
        
        # Check if item vibes match user's preferred vibes/keywords
        if user_vibes and item_vibes:
            profile_checks += 1
            overlap = item_vibes & user_vibes
            if overlap:
                # Score based on overlap ratio
                profile_bonuses += min(1.0, len(overlap) / 2)  # 2+ matches = full bonus
        
        # Check if item color matches user's color preferences/palette
        if user_colors and item_color:
            profile_checks += 1
            for user_color in user_colors:
                if user_color in item_color or item_color in user_color or colors_similar(item_color, user_color):
                    profile_bonuses += 1
                    break
        
        # Check if item fit matches user's preferred fits (Pinterest-specific)
        item_fit = semantic.get('fit', '').lower()
        if user_fits and item_fit:
            profile_checks += 1
            if item_fit in user_fits or any(f in item_fit for f in user_fits):
                profile_bonuses += 1
        
        # Check warm/cool tone preferences (original format)
        if color_prefs.get('warm_tones') and semantic.get('tone', '').lower() == 'warm':
            profile_checks += 1
            profile_bonuses += 1
        elif color_prefs.get('cool_tones') and semantic.get('tone', '').lower() == 'cool':
            profile_checks += 1
            profile_bonuses += 1
        elif color_prefs.get('neutral') and semantic.get('tone', '').lower() == 'neutral':
            profile_checks += 1
            profile_bonuses += 1
        
        if profile_checks > 0:
            profile_score = profile_bonuses / profile_checks
    
    # 5. Weather appropriateness (critical for warm/cold outfit requests)
    weather_score = 0.5  # Neutral default
    target_weather = targets.get('weather', 'Mild')

    # Determine item warmth — prefer explicit warmth_rating (1-10) from semantic_data,
    # fall back to keyword-based estimation for items analyzed before this field existed.
    item_base_type = semantic.get('base_type', '').lower()
    item_display_name = semantic.get('display_name', '').lower()
    item_category = item.get('category', '').lower()

    item_warmth = semantic.get('warmth_rating')
    if item_warmth is None:
        # Legacy fallback: estimate warmth from keywords
        warm_keywords = {'jacket', 'coat', 'sweater', 'hoodie', 'cardigan', 'blazer', 'fleece', 'parka', 'pullover', 'knit', 'wool', 'leather jacket'}
        cool_keywords = {'t-shirt', 'tee', 'tank', 'shorts', 'short sleeve', 'sleeveless', 'linen', 'sandals'}
        item_is_warm = any(w in item_base_type or w in item_display_name for w in warm_keywords)
        item_is_cool = any(c in item_base_type or c in item_display_name for c in cool_keywords)
        if item_is_warm:
            item_warmth = 7
        elif item_is_cool:
            item_warmth = 2
        else:
            item_warmth = 5  # Neutral
    else:
        item_is_warm = item_warmth >= 7
        item_is_cool = item_warmth <= 3

    # Map target weather to ideal warmth range
    WEATHER_TARGET_WARMTH = {
        'Cold': 8, 'Cool': 6, 'Mild': 5, 'Warm': 3, 'Hot': 1,
    }
    target_warmth = WEATHER_TARGET_WARMTH.get(target_weather, 5)

    # Continuous weather scoring: score decreases with distance from ideal warmth
    warmth_distance = abs(item_warmth - target_warmth)
    weather_score = max(0.05, 1.0 - warmth_distance / 8.0)
    
    # Composite score (weighted average)
    # Start with occasion-aware base weights
    occasion = targets.get('occasion', '')
    base_weights = get_occasion_weight_profile(occasion)
    formality_weight = base_weights['formality']
    vibe_weight = base_weights['vibe']
    palette_weight = base_weights['palette']
    weather_weight = base_weights['weather']
    profile_weight = base_weights['profile']
    color_palette_weight = 0.0  # Only enabled with styling profile

    # Styling profile redistribution (overrides base if active)
    if USE_STYLING_PROFILE and user_profile and user_profile.get('color_palette'):
        # Reduce each weight proportionally to make room for color_palette
        color_palette_weight = 0.15
        reduction = color_palette_weight / 5  # Spread reduction evenly
        formality_weight -= reduction
        vibe_weight -= reduction
        palette_weight -= reduction
        weather_weight -= reduction
        profile_weight -= reduction
    
    # ANCHOR TYPE MODULATION: Adjust weights based on item's role
    # This happens when scoring items that will pair with an anchor
    item_anchor_type = item.get('anchor_type')  # May be set during anchor selection
    
    if item_anchor_type == 'statement':
        # Statement pieces define the outfit - boost palette/vibe alignment
        vibe_weight = 0.30
        palette_weight = 0.15 if color_palette_weight > 0 else 0.25
        formality_weight = 0.20 if color_palette_weight > 0 else 0.25
        color_palette_weight = 0.15 if color_palette_weight > 0 else 0.0
        profile_weight = 0.10
        weather_weight = 0.10
        logger.debug(f"[SCORE] Item {item.get('item_id', '')[:8]} has statement anchor type - boosting vibe/palette")
    elif item_anchor_type == 'identity':
        # Identity pieces are personal favorites - boost profile match
        profile_weight = 0.25
        vibe_weight = 0.20
        formality_weight = 0.20
        palette_weight = 0.15 if color_palette_weight > 0 else 0.25
        color_palette_weight = 0.10 if color_palette_weight > 0 else 0.0
        weather_weight = 0.10
        logger.debug(f"[SCORE] Item {item.get('item_id', '')[:8]} has identity anchor type - boosting profile match")
    # Base items use default weights (versatility is the goal)
    
    # BOOST palette weight for explicit color requests
    # Detection is done by the LLM in infer_outfit_targets (not palette heuristics)
    primary_color = target_palette[0].lower() if target_palette else ''
    explicit_color_request = targets.get('explicit_color_requested', False)

    if explicit_color_request:
        # User explicitly asked for specific color(s) - boost palette importance
        palette_weight = 0.30
        formality_weight = 0.20
        vibe_weight = 0.20
        weather_weight = 0.10
        if color_palette_weight > 0:
            color_palette_weight = 0.10
            profile_weight = 0.10
        else:
            color_palette_weight = 0.0
            profile_weight = 0.20
    
    # Normalize weights to sum to 1.0 (prevents crashes from weight redistribution bugs)
    total_weight = (
        formality_weight + vibe_weight + palette_weight +
        color_palette_weight + profile_weight + weather_weight
    )
    if total_weight > 0 and abs(total_weight - 1.0) > 1e-6:
        logger.warning(
            f"[SCORE] Weights summed to {total_weight:.3f}, normalizing. "
            f"formality={formality_weight}, vibe={vibe_weight}, palette={palette_weight}, "
            f"color_palette={color_palette_weight}, profile={profile_weight}, weather={weather_weight}"
        )
        formality_weight /= total_weight
        vibe_weight /= total_weight
        palette_weight /= total_weight
        color_palette_weight /= total_weight
        profile_weight /= total_weight
        weather_weight /= total_weight
    
    base_composite = (
        formality_weight * formality_score +
        vibe_weight * vibe_score +
        palette_weight * palette_score +
        color_palette_weight * color_palette_score +  # NEW
        profile_weight * profile_score +
        weather_weight * weather_score
    )
    
    # PRIMARY COLOR MULTIPLIER: When user explicitly asks for a color,
    # items that match that color get a boost, others get a penalty
    # This ensures "red outfit" actually selects red items
    if explicit_color_request and primary_color and primary_color not in NEUTRAL_COLORS:
        # Check if this item matches the primary color
        if palette_score >= 0.9:  # Perfect/near-perfect match to primary color
            primary_color_multiplier = 1.2  # 20% boost
        elif palette_score >= 0.6:  # Secondary color match
            primary_color_multiplier = 1.0  # No change
        else:
            primary_color_multiplier = 0.8  # 20% penalty for non-matching colors
        
        base_composite = base_composite * primary_color_multiplier
    
    # STYLING PROFILE: Apply fit preference, dial alignment, and taste alignment as multipliers
    # NOTE: Multipliers can stack: fit (0.3-1.0) × dial (0.85-1.15) × taste (0.85-1.15)
    # Worst case: 0.3 × 0.85 × 0.85 = 0.217 (catastrophically wrong item)
    # Best case: 1.0 × 1.15 × 1.15 = 1.322 (perfect alignment)
    fit_multiplier = 1.0
    dial_multiplier = 1.0
    taste_multiplier = 1.0
    personalization_applied = False

    if USE_STYLING_PROFILE and user_profile:
        # Fit preference penalty (0.3 to 1.0)
        if user_profile.get('fit_preferences'):
            fit_multiplier = score_fit_preference(
                semantic,
                item.get('category', ''),
                user_profile['fit_preferences']
            )
            base_composite *= fit_multiplier
            personalization_applied = True

        # Dial alignment boost/penalty (0.85 to 1.15)
        if user_profile.get('style_dials'):
            dial_multiplier = score_dial_alignment(
                semantic,
                user_profile['style_dials']
            )
            base_composite *= dial_multiplier
            personalization_applied = True

        # Taste profile alignment boost/penalty (0.85 to 1.15)
        # Separate from dials — this scores against Pinterest/upload-derived
        # aspirational preferences (colors, vibes, formality range)
        if user_profile.get('taste_profile'):
            taste_multiplier = score_taste_alignment(
                semantic,
                user_profile['taste_profile']
            )
            base_composite *= taste_multiplier
            personalization_applied = True

        # 2B: Penalise items with avoided colors/vibes from taste ledger.
        # score_taste_alignment() only scores positive affinity — avoided signals
        # need an explicit penalty path.
        _avoided_colors = (user_profile.get('color_preferences') or {}).get('avoids') or []
        _avoided_vibes = (user_profile.get('style_preferences') or {}).get('avoided_vibes') or []
        _item_color = (semantic.get('color') or '').lower()
        _item_vibes = {v.lower() for v in (semantic.get('vibes') or [])}
        if _item_color and any(ac.lower() in _item_color for ac in _avoided_colors):
            base_composite *= 0.88  # Hard penalty for avoided colors
        if _item_vibes and _item_vibes & {v.lower() for v in _avoided_vibes}:
            base_composite *= 0.90  # Penalty for avoided vibes

        # Color palette also counts as personalization
        if user_profile.get('color_palette'):
            personalization_applied = True
    
    # CRITICAL: Apply weather as a MULTIPLIER for cold/hot weather
    # This ensures weather-inappropriate items can't score well regardless of other factors
    if target_weather in ['Cold', 'Cool', 'Hot', 'Warm']:
        # weather_score of 0.1 (t-shirt in cold) becomes a 0.4 multiplier (60% penalty)
        # weather_score of 1.0 (sweater in cold) becomes a 1.0 multiplier (no penalty)
        # weather_score of 0.5 (neutral) becomes a 0.75 multiplier (25% penalty)
        weather_multiplier = 0.3 + (0.7 * weather_score)  # Range: 0.3 to 1.0
        composite = base_composite * weather_multiplier
    else:
        composite = base_composite

    # Clamp to [0.0, 1.0] — multiplier stacking can theoretically exceed 1.0
    composite = max(0.0, min(1.0, composite))

    result = {
        'formality_score': round(formality_score, 3),
        'vibe_score': round(vibe_score, 3),
        'palette_score': round(palette_score, 3),
        'profile_score': round(profile_score, 3),
        'weather_score': round(weather_score, 3),
        'composite_score': round(composite, 3),
        'item_formality': item_formality,
        'item_vibes': list(item_vibes),
        'item_is_warm': item_is_warm,
        'item_is_cool': item_is_cool,
        'base_composite': round(base_composite, 3),
        'personalization_applied': personalization_applied
    }

    # Add styling profile scores only when active and data exists
    if USE_STYLING_PROFILE and user_profile:
        if user_profile.get('color_palette'):
            result['color_palette_score'] = round(color_palette_score, 3)
        if user_profile.get('fit_preferences'):
            result['fit_multiplier'] = round(fit_multiplier, 3)
        if user_profile.get('style_dials'):
            result['dial_multiplier'] = round(dial_multiplier, 3)
        if user_profile.get('taste_profile'):
            result['taste_multiplier'] = round(taste_multiplier, 3)

    return result


# colors_similar moved to services/styling_profile/color_utils.py to avoid circular imports


def score_outfit_against_targets(outfit_items: List[Dict], targets: Dict, user_profile: Dict = None) -> Dict:
    """
    Score a complete outfit combination against target spec.
    
    Combines individual item scores and checks outfit-level coherence.
    
    Args:
        outfit_items: List of item dicts that form the outfit
        targets: Target spec from infer_outfit_targets()
        user_profile: Optional user profile with style_preferences and color_preferences
        
    Returns:
        Dict with outfit scores:
        {
            "item_scores": [score_dict, ...],
            "avg_formality_score": float,
            "avg_vibe_score": float,
            "avg_palette_score": float,
            "avg_profile_score": float,  # How well items match user preferences
            "coherence_score": float,  # How well items work together
            "composite_score": float
        }
    """
    if not outfit_items:
        return {'composite_score': 0.0, 'error': 'No items'}
    
    # Score each item
    item_scores = [score_item_against_targets(item, targets, user_profile) for item in outfit_items]
    
    # Average scores
    avg_formality = sum(s['formality_score'] for s in item_scores) / len(item_scores)
    avg_vibe = sum(s['vibe_score'] for s in item_scores) / len(item_scores)
    avg_palette = sum(s['palette_score'] for s in item_scores) / len(item_scores)
    avg_color_palette = sum(s.get('color_palette_score', 0.5) for s in item_scores) / len(item_scores)
    avg_profile = sum(s.get('profile_score', 0.5) for s in item_scores) / len(item_scores)
    avg_weather = sum(s.get('weather_score', 0.5) for s in item_scores) / len(item_scores)
    
    # Coherence: check that items work together
    coherence_score = 1.0
    
    # Check for category collisions (e.g., two bottoms) and layer conflicts
    categories_seen = []
    _seen_top_layers = set()
    for item in outfit_items:
        category = item.get('category', '').lower()
        base_type = item.get('semantic_data', {}).get('base_type', '').lower()

        # Normalize categories
        bottom_types = {'pants', 'shorts', 'skirt', 'trousers', 'jeans', 'bottoms'}
        top_types = {'shirt', 't-shirt', 'tee', 'blouse', 'top', 'top', 'sweater', 'hoodie'}
        shoe_types = {'shoes', 'sneakers', 'boots', 'heels', 'sandals', 'loafers'}

        if category in bottom_types or any(bt in base_type for bt in bottom_types):
            if 'bottom' in categories_seen:
                logger.warning(f"Category collision: multiple bottoms in outfit")
                coherence_score -= 0.5  # Heavy penalty for two bottoms
            categories_seen.append('bottom')
        elif category in top_types or any(tt in base_type for tt in top_types):
            _item_layer = item.get('layer_position') or '_unknown'
            # Flexed items get synthetic layer keys to avoid false same-layer conflicts.
            # The key value doesn't matter — only uniqueness does. A flannel flexed from
            # base→mid gets "_flexed_base", which won't collide with a real 'base' item.
            # Two items can't both flex to the same target — flex rules are directional
            # and Phase 2's _occupied_positions prevents duplicate slot assignments.
            if item.get('_flex_from'):
                _item_layer = f"_flexed_{item['_flex_from']}"
            if 'top' in categories_seen:
                if _item_layer in _seen_top_layers:
                    # Same layer position = true conflict (e.g., two base-layer tees)
                    coherence_score -= 0.3
                # else: different layer positions = intentional layering, no penalty
            categories_seen.append('top')
            _seen_top_layers.add(_item_layer)
        elif category in shoe_types or 'shoes' in base_type:
            if 'shoes' in categories_seen:
                logger.warning("Category collision: multiple shoes in outfit")
                coherence_score -= 0.5  # Heavy penalty for two shoes
            categories_seen.append('shoes')
    
    # Check formality spread (items should have similar formality)
    formalities = [s['item_formality'] for s in item_scores]
    formality_spread = max(formalities) - min(formalities) if len(formalities) > 1 else 0
    if formality_spread > 3:
        coherence_score -= 0.3  # Penalty for mismatched formality
    
    # Check tone compatibility — set-based: any warm+cool clash triggers penalty
    tones = [item.get('semantic_data', {}).get('tone', 'neutral') for item in outfit_items]
    _non_neutral_tones = {t for t in tones if t and t != 'neutral'}
    if _ENABLE_TONE_ALL_PAIRS and 'warm' in _non_neutral_tones and 'cool' in _non_neutral_tones:
        coherence_score -= 0.2

    # Color harmony: penalize outfits with too many non-neutral saturated colors.
    # 3 non-neutrals = busy, 4+ = rainbow. Skip for intentionally colorful requests.
    _colorful_vibes = {'colorful', 'vibrant', 'bold'}
    _target_vibes_set = {v.lower() for v in targets.get('target_vibes', [])}
    if _ENABLE_COLOR_HARMONY_PENALTY and not (_target_vibes_set & _colorful_vibes):
        _item_colors = {(item.get('semantic_data') or {}).get('color', '').lower()
                        for item in outfit_items}
        _item_colors.discard('')
        _unique_non_neutral = {c for c in _item_colors if c not in NEUTRAL_COLORS}
        if len(_unique_non_neutral) >= 4:
            coherence_score -= 0.10  # Rainbow outfit
        elif len(_unique_non_neutral) >= 3:
            coherence_score -= 0.05  # Busy

    # Check pattern compatibility (max 1 patterned item).
    # Pattern field is often empty — infer from description when missing.
    _pat_keywords = {
        'graphic', 'print', 'logo', 'striped', 'stripe', 'plaid', 'check',
        'floral', 'flower', 'multicolor', 'multi-color', 'colorblock',
        'animal', 'leopard', 'camo', 'geometric', 'abstract',
    }
    patterns = []
    for item in outfit_items:
        sd = item.get('semantic_data', {})
        pattern = (sd.get('pattern') or '').lower()
        if not pattern or pattern in ('none', 'unknown'):
            desc = (sd.get('description') or sd.get('display_name') or '').lower()
            if any(kw in desc for kw in _pat_keywords):
                pattern = 'inferred_pattern'
        if pattern not in ('', 'plain', 'solid', 'none', 'unknown'):
            patterns.append(pattern)
    
    if len(patterns) > 1:
        coherence_score -= 0.5  # Strong penalty for multiple patterns

    # Boldness clash: penalize when 2+ items compete for visual attention.
    # Uses dimensional boldness pre-computed during candidate annotation,
    # with lazy fallback for items scored outside that path.
    bold_color_count = 0
    bold_pattern_count = 0
    for item in outfit_items:
        dim_bold = item.get('dimensional_boldness') or calculate_item_boldness(item)
        if dim_bold.get('color', 0) >= 0.6:
            bold_color_count += 1
        if dim_bold.get('pattern', 0) >= 0.6:
            bold_pattern_count += 1

    if bold_color_count >= 2:
        coherence_score -= 0.3  # Two+ bold colors fighting for attention
    if bold_pattern_count >= 2:
        coherence_score -= 0.3  # Two+ bold patterns fighting for attention

    # Silhouette balance: check proportion harmony between top and bottom fits
    top_fit = None
    bottom_fit = None
    for item in outfit_items:
        sd = item.get('semantic_data', {})
        fit = (sd.get('fit') or '').lower()
        layer = (item.get('layer_position') or '').lower()
        cat = (item.get('category') or '').lower()
        if layer in ('base', 'mid', 'outer') or cat in ('top', 'tops'):
            top_fit = top_fit or fit
        elif layer in ('bottom',) or cat in ('pants', 'skirt', 'shorts', 'bottoms'):
            bottom_fit = bottom_fit or fit

    if not top_fit or not bottom_fit:
        logger.debug(f"[SILHOUETTE] Skipped balance check — top_fit={top_fit!r}, bottom_fit={bottom_fit!r}")
    if top_fit and bottom_fit:
        loose_fits = {'loose', 'oversized', 'relaxed', 'wide'}
        top_loose = top_fit in loose_fits
        bottom_loose = bottom_fit in loose_fits
        # Oversized top + oversized bottom = silhouette imbalance
        if top_loose and bottom_loose:
            coherence_score -= 0.25

    # Focal point: reward exactly-one-statement-piece outfits
    _statement_count = 0
    for _item in outfit_items:
        _dim_bold = _item.get('dimensional_boldness')
        if not _dim_bold:
            logger.debug(f"[FOCAL_POINT] Boldness fallback for item {_item.get('item_id', '?')}")
            _dim_bold = calculate_item_boldness(_item)
        _overall_bold = (
            _dim_bold.get('color', 0) * 0.35 +
            _dim_bold.get('pattern', 0) * 0.30 +
            _dim_bold.get('silhouette', 0) * 0.20 +
            _dim_bold.get('material', 0) * 0.15
        )
        if _overall_bold >= 0.6:
            _statement_count += 1

    if _statement_count == 1:
        coherence_score += 0.05

    # --- Coherence rewards (3B): reward well-styled combinations ---
    if _ENABLE_COHERENCE_REWARDS:
        # Proportion play: fitted top + wide bottom (or vice versa) is intentional styling
        _fitted_fits = {'fitted', 'slim', 'tailored', 'skinny'}
        _wide_fits = {'wide', 'oversized', 'relaxed', 'loose', 'baggy'}
        if top_fit and bottom_fit:
            _has_fitted = top_fit in _fitted_fits or bottom_fit in _fitted_fits
            _has_wide = top_fit in _wide_fits or bottom_fit in _wide_fits
            if _has_fitted and _has_wide:
                coherence_score += 0.08

        # Tonal dressing: ≥3 items with explicit non-neutral tones that all match
        _explicit_tones = [t for t in tones if t and t != 'neutral']
        if len(_explicit_tones) >= 3 and len(set(_explicit_tones)) == 1:
            coherence_score += 0.06

        # Accent completion: outfit includes an accessory (already passed attachment gates)
        if any(
            (item.get('layer_position') or '').lower() == 'accent'
            or (item.get('category') or '').lower() in ('accessories', 'bag')
            for item in outfit_items
        ):
            coherence_score += 0.05

    coherence_score = max(0.0, coherence_score)
    
    # Final composite (item scores + coherence)
    avg_item_composite = sum(s['composite_score'] for s in item_scores) / len(item_scores)
    final_composite = (0.7 * avg_item_composite) + (0.3 * coherence_score)

    # Completeness: gently penalize outfits missing expected slots
    _weather = targets.get('weather', 'Mild')
    _formality = targets.get('target_formality', 5)
    _occasion = targets.get('occasion', 'default')

    _expected_slots = {'base', 'bottom', 'feet'}
    if _weather in ('Cool', 'Cold'):
        _expected_slots.add('outer')
    if _formality >= 7 or _occasion in FORMAL_OCCASIONS:
        _expected_slots.add('accent')

    _filled_slots = set()
    for _item in outfit_items:
        _lp = _item.get('layer_position', '')
        if _lp:
            _filled_slots.add(_lp)
        if _lp == 'full':
            _filled_slots.update({'base', 'bottom'})

    _missing_expected = _expected_slots - _filled_slots
    if _missing_expected:
        _completeness_mult = max(0.85, 1.0 - 0.05 * len(_missing_expected))
        final_composite *= _completeness_mult

    result = {
        'item_scores': item_scores,
        'avg_formality_score': round(avg_formality, 3),
        'avg_vibe_score': round(avg_vibe, 3),
        'avg_palette_score': round(avg_palette, 3),
        'avg_profile_score': round(avg_profile, 3),
        'avg_weather_score': round(avg_weather, 3),
        'coherence_score': round(coherence_score, 3),
        'composite_score': round(final_composite, 3),
        'formality_spread': formality_spread,
        'personalization_applied': any(s.get('personalization_applied') for s in item_scores)
    }
    
    # Add avg_color_palette_score only when personalization is used
    if result['personalization_applied']:
        result['avg_color_palette_score'] = round(avg_color_palette, 3)
    
    return result


# Global cache for FashionCLIP model (loaded once, reused across all calls)
# NOTE: duplicate singleton also exists in services/computer_vision/fashion_clip.py
#       — consolidate to a single location in future cleanup
import threading
_fashionclip_cache = None
_fashionclip_lock = threading.Lock()


def get_fashionclip_model():
    """
    Get cached FashionCLIP model and processor.
    Loads once on first call, then reuses for all subsequent calls.
    Thread-safe via double-checked locking.

    Returns:
        Tuple of (model, processor)

    Performance:
        First call: ~2-3 seconds (loads model)
        Subsequent calls: ~0.001 seconds (returns cached)
    """
    global _fashionclip_cache

    if _fashionclip_cache is not None:
        return _fashionclip_cache  # Fast path — no lock
    with _fashionclip_lock:
        if _fashionclip_cache is None:  # Double-checked locking
            logger.info("Loading FashionCLIP model (first call, will be cached)...")
            _fashionclip_cache = load_fashionclip_model()
            logger.info("FashionCLIP model cached for future use")
        return _fashionclip_cache


# =============================================================================
# 2.13: Skip LLM scoring for high-confidence deterministic results
# =============================================================================

def _should_skip_llm_scoring(candidates: List[Dict]) -> bool:
    """
    Determine if LLM scoring (Call #2) can be skipped.

    Conditions:
    - Top candidate composite >= 0.85 (high confidence)
    - Gap to second candidate > 0.15 (clear winner)
    - At least 2 candidates (single candidate always skips — no ranking needed)
    - Empty list returns empty (nothing to score)
    """
    if not candidates:
        return True  # Nothing to score — caller handles empty list
    if len(candidates) == 1:
        return True
    scores = [c.get('composite_score', 0) for c in candidates]
    scores.sort(reverse=True)
    top, second = scores[0], scores[1]
    return top >= 0.85 and (top - second) > 0.15


def _apply_deterministic_scores(candidates: List[Dict], targets: Dict) -> List[Dict]:
    """
    When LLM scoring is skipped, create synthetic score entries matching
    the expected output format of score_outfits_batch().

    Synthesizes reasoning from pipeline data (occasion, target_scores sub-dimensions)
    so that downstream consumers (format_reasoning_for_api, future 1.19 voice) get
    meaningful text, not hardcoded strings.
    """
    occasion = targets.get('occasion', 'the occasion')
    scored = []
    for i, candidate in enumerate(candidates):
        composite = candidate.get('composite_score', 0.5)
        ts = candidate.get('target_scores', {})

        # Find the strongest sub-dimension to highlight
        sub_dims = {k: v for k, v in ts.items()
                    if isinstance(v, (int, float)) and k != 'composite_score'}
        top_dim = max(sub_dims, key=sub_dims.get) if sub_dims else 'overall'
        top_val = sub_dims.get(top_dim, composite)

        reasoning = (
            f"Strong match for {occasion} — "
            f"{top_dim.replace('_', ' ')} scores {top_val:.0%}, "
            f"overall alignment {composite:.0%}"
        )
        strengths = []
        if ts.get('formality_score', 0) >= 0.7:
            strengths.append(f"Formality fits {occasion}")
        if ts.get('vibe_score', 0) >= 0.7:
            strengths.append(f"Vibe reads {', '.join(targets.get('target_vibes', [])[:2])}")
        if ts.get('avg_palette_score', 0) >= 0.7:
            strengths.append('Colors work well together')
        if not strengths:
            strengths = ['Strong target alignment']

        scored.append({
            **candidate,
            'openai_score': composite * 10.0,  # Scale to 0-10 for compat
            'reasoning': reasoning,
            'strengths': strengths,
            'llm_skipped': True,
        })
    return scored


def _try_parse_partial_scores(result, expected_count: int) -> Optional[list]:
    """Extract complete score objects from a possibly-truncated LLM response.

    When the model hits max_tokens, the JSON array may be cut mid-object.
    Finds all complete {...} blocks, parses each, and validates structure.

    Score objects are mostly flat. The strengths array contains only strings,
    so {[^{}]*} captures through them. If truncation splits inside a string
    containing a literal }, the json.loads + field validation catches it.
    """
    if isinstance(result, list):
        return result  # Already parsed successfully

    text = result.get('response', '') if isinstance(result, dict) else str(result)

    partial = []
    for match in _re.finditer(r'\{[^{}]*\}', text):
        try:
            obj = json.loads(match.group())
            # Validate: must have expected fields with correct types
            if ('outfit_number' in obj and 'score' in obj
                    and isinstance(obj.get('score'), (int, float))
                    and 1 <= obj['score'] <= 10):
                partial.append(obj)
        except json.JSONDecodeError:
            continue

    return partial if partial else None


async def score_outfits_batch(
    candidates: List[Dict],
    occasion: str,
    season: str,
    weather: str,
    targets: Optional[Dict] = None,
    user_profile: Optional[Dict] = None,
    model: str = "gpt-4o",
) -> List[Dict]:
    """
    Score multiple outfit candidates in a single OpenAI API call.

    Args:
        candidates: List of candidate outfits with item_details
        occasion: Event/occasion context
        season: Season context
        weather: Weather context
        targets: Optional target spec for structural context in prompt
        user_profile: Optional user profile for fallback scoring
        model: OpenAI model to use for scoring

    Returns:
        List of scored outfits with OpenAI scores and reasoning
    """
    if not candidates:
        return []

    logger.info(f"Batch scoring {len(candidates)} outfits in single OpenAI call")

    # Build batch prompt using TOON for token-efficient item encoding
    candidates_toon = format_outfit_candidates_toon(candidates, occasion, season, weather)
    prompt = f"You are a professional fashion stylist. Score these {len(candidates)} outfit combinations.\n\n{candidates_toon}\n\n"

    prompt += """Score EACH outfit on THREE dimensions, then compute a final score.

DIMENSIONS (score each 0-10):
1. OCCASION FIT: Does this outfit match the occasion's formality and purpose?
   - 9-10: Perfect match (suit for business meeting, athleisure for gym)
   - 7-8: Appropriate but not ideal (blazer for casual dinner — works but overdone)
   - 4-6: Mismatch visible (hoodie at a formal dinner, heels at the gym)
   - 1-3: Clearly wrong (basketball shorts at a wedding)

2. COLOR HARMONY: Do the colors work together?
   - 9-10: Intentional color story (tonal, complementary, or deliberate contrast)
   - 7-8: Colors don't clash, generally cohesive
   - 4-6: One item feels off — color doesn't relate to the rest
   - 1-3: Multiple clashing colors with no unifying element

3. STYLE COHERENCE: Do the items belong in the same outfit?
   - 9-10: Every piece reinforces the same style direction
   - 7-8: Mostly cohesive with one slightly off-register item
   - 4-6: Mixed signals (sporty top with formal bottom)
   - 1-3: Items from completely different style worlds

FINAL SCORE = average of the three dimensions, adjusted +/-0.5 for exceptional strengths or glaring flaws.

For EACH outfit return:
- occasion_fit: 0-10
- color_harmony: 0-10
- style_coherence: 0-10
- score: 0-10 (weighted average, see above)
- reasoning: 1-2 sentences (lead with the strongest or weakest dimension)
- strengths: 2 brief phrases

Return valid JSON array:
[{"outfit_number": 1, "occasion_fit": 8, "color_harmony": 7.5, "style_coherence": 9, "score": 8.2, "reasoning": "...", "strengths": ["...", "..."]}, ...]
"""

    logger.info(f"[CALL2_PROMPT] toon_len={len(candidates_toon)} full_prompt_len={len(prompt)}")

    # Instrumentation: optional tiktoken for token counting
    try:
        import tiktoken as _tiktoken
        _enc = _tiktoken.encoding_for_model(model)
    except Exception:
        _enc = None

    try:
        import time

        _input_tokens = len(_enc.encode(prompt)) if _enc else len(prompt) // 4

        # Single OpenAI call for all candidates (adaptive token budget)
        # 4D: Bumped from 1200 to 1800 to accommodate enriched item fields
        _token_budget = min(1800, 100 + len(candidates) * _BATCH_TOKENS_PER_CANDIDATE)
        client = get_openai_client()
        _call2_start = time.time()

        try:
            result = await asyncio.wait_for(
                client.analyze_with_text_async(
                    prompt, max_tokens=_token_budget, temperature=0.3, model=model,
                ),
                timeout=_LLM_SCORING_TIMEOUT,
            )
        except asyncio.TimeoutError:
            logger.warning(f"[CALL2_TIMEOUT] LLM scoring timed out after {_LLM_SCORING_TIMEOUT}s for "
                           f"{len(candidates)} candidates, deterministic fallback")
            quality_logger.info(json.dumps({
                "metric": "batch_score_fallback",
                "trigger": "timeout",
                "candidates": len(candidates),
                "model": model,
            }))
            for _to in candidates:
                _tc = _to.get('target_scores', {}).get('composite_score', 0.5)
                _to['openai_score'] = _tc * 10
                _to['score'] = round(_tc * 10, 1)
                _to['reasoning'] = ''  # No LLM reasoning available — let response formatter use strengths or default
                _to['strengths'] = []
                _to['improvements'] = []
                _to['llm_skipped'] = True
                _to['llm_sub_scores'] = {
                    'occasion_fit': None, 'color_harmony': None, 'style_coherence': None,
                }
            return candidates

        _call2_elapsed = time.time() - _call2_start

        _output_text = str(result)
        _output_tokens = len(_enc.encode(_output_text)) if _enc else len(_output_text) // 4

        _finish_reason = result.pop('_finish_reason', 'unknown') if isinstance(result, dict) else 'unknown'

        logger.info(
            f"[CALL2_PERF] model={model} input_tokens={_input_tokens} "
            f"output_tokens={_output_tokens} "
            f"api_time={_call2_elapsed:.2f}s "
            f"finish_reason={_finish_reason} "
            f"candidates={len(candidates)}"
        )

        scores = None

        # ── Truncation recovery ──
        if _finish_reason == 'length':
            logger.warning(
                f"[CALL2_TRUNCATED] Response truncated: {len(candidates)} candidates, "
                f"budget={_token_budget}, output_tokens={_output_tokens}"
            )
            quality_logger.info(json.dumps({
                "metric": "batch_score_fallback",
                "trigger": "truncation",
                "candidates": len(candidates),
                "token_budget": _token_budget,
                "output_tokens": _output_tokens,
                "model": model,
            }))
            scores = _try_parse_partial_scores(result, len(candidates))
            if scores:
                logger.warning(f"[CALL2_TRUNCATED] Recovered {len(scores)}/{len(candidates)} scores")
            else:
                logger.warning("[CALL2_TRUNCATED] No scores recoverable, deterministic fallback")
                return _apply_deterministic_scores(candidates, targets or {})

        # ── Normal parsing (only if truncation recovery didn't set scores) ──
        if scores is None:
            if isinstance(result, list):
                scores = result
            elif isinstance(result, dict) and 'response' in result:
                response_text = result['response']
                json_match = _re.search(r'```json\s*\n(.*?)\n```', response_text, _re.DOTALL)
                if json_match:
                    scores = json.loads(json_match.group(1))
                else:
                    scores = json.loads(response_text)
            else:
                scores = result
        
        # Merge scores back with candidates
        scored_outfits = []
        for i, candidate in enumerate(candidates):
            # Find matching score
            score_data = None
            for s in scores:
                if s.get('outfit_number') == i + 1:
                    score_data = s
                    break
            
            if score_data:
                scored_outfits.append({
                    **candidate,
                    'openai_score': score_data.get('score', 5.0),
                    'score': score_data.get('score', 5.0),
                    'reasoning': score_data.get('reasoning', 'No reasoning provided'),
                    'strengths': score_data.get('strengths', []),
                    'improvements': score_data.get('improvements', []),
                    # Sub-scores for observability (no downstream logic change)
                    'llm_sub_scores': {
                        'occasion_fit': score_data.get('occasion_fit'),
                        'color_harmony': score_data.get('color_harmony'),
                        'style_coherence': score_data.get('style_coherence'),
                    },
                })
            else:
                # Candidate missing from LLM response — use deterministic score
                logger.warning(f"Could not find score for outfit {i+1}, using deterministic fallback")
                scored_outfits.append(
                    _apply_deterministic_scores([candidate], targets or {})[0]
                )
        
        logger.info(f"Successfully batch scored {len(scored_outfits)} outfits")
        return scored_outfits
        
    except Exception as e:
        logger.error(f"Batch scoring failed: {e}", exc_info=True)
        quality_logger.info(json.dumps({
            "metric": "batch_score_fallback",
            "trigger": "exception",
            "error_type": type(e).__name__,
            "error": str(e)[:200],
            "candidates": len(candidates),
            "model": model,
        }))
        return _apply_deterministic_scores(candidates, targets or {})


def _load_prompt(prompt_name: str) -> str:
    """Load prompt template from prompts folder"""
    prompts_dir = Path(__file__).parent / "prompts"
    prompt_path = prompts_dir / f"{prompt_name}.txt"
    
    if not prompt_path.exists():
        raise FileNotFoundError(f"Prompt file not found: {prompt_path}")
    
    with open(prompt_path, 'r') as f:
        return f.read()


def suggest_complementary_items(
    seed_item_id: Optional[str] = None,
    seed_embedding: Optional[List[float]] = None,
    seed_category: Optional[str] = None,
    seed_tone: Optional[str] = None,
    user_id: Optional[str] = None,
    category: Optional[str] = None,
    top_k: int = 5
) -> Dict:
    """
    Find items that complement a seed item.
    
    Args:
        seed_item_id: UUID of the seed item (if from database)
        seed_embedding: Embedding vector (if from frame analysis)
        seed_category: Category of seed item (required if using seed_embedding)
        seed_tone: Tone of seed item (optional, defaults to 'neutral')
        user_id: User ID (required if using seed_embedding)
        category: Optional category filter ('top', 'pants', etc.)
        top_k: Number of suggestions to return
        
    Returns:
        {
            'seed_item': {...} or None,
            'suggestions': [
                {
                    'item_id': str,
                    'category': str,
                    'similarity': float,
                    'tone': str,
                    'tone_compatible': bool,
                    ...
                },
                ...
            ]
        }
    
    Use Cases:
        - "What pants go with this grey hoodie?" (from closet)
        - "What goes well with this?" (holding item to camera)
        - Building outfit piece by piece
    """
    
    # Determine which mode: database item or frame embedding
    if seed_item_id:
        # Mode 1: Using existing closet item
        logger.info(f"Finding complementary items for {seed_item_id[:8]}...")
        
        # Get seed item
        seed_item = get_item_by_id(seed_item_id, include_image=True, include_embedding=True)
        
        if not seed_item:
            logger.error(f"Seed item not found: {seed_item_id}")
            return {
                'seed_item': None,
                'suggestions': [],
                'error': 'Seed item not found'
            }
        
        # Get seed item properties
        seed_embedding = seed_item['image_embedding']
        seed_tone = seed_item.get('semantic_data', {}).get('tone', 'neutral')
        seed_category = seed_item.get('category', '')
        user_id = seed_item.get('user_id')
        
        logger.info(f"Seed item: {seed_category}, tone: {seed_tone}")
        
    elif seed_embedding and seed_category and user_id:
        # Mode 2: Using frame-extracted embedding
        logger.info(f"Finding complementary items for frame-extracted {seed_category}...")
        
        seed_item = None
        seed_tone = seed_tone or 'neutral'
        
        logger.info(f"Seed from frame: {seed_category}, tone: {seed_tone}")
        
    else:
        logger.error("Must provide either seed_item_id OR (seed_embedding + seed_category + user_id)")
        return {
            'seed_item': None,
            'suggestions': [],
            'error': 'Invalid parameters'
        }
    
    # If seed_item_id is available, use the compatibility graph for real
    # multi-dimensional ranking instead of pure embedding similarity.
    if seed_item_id:
        try:
            from services.compatibility import get_top_partners
            graph_candidates = get_top_partners(
                item_id=seed_item_id,
                user_id=user_id,
                db=_get_compat_db(),
                layer=category,
                k=top_k * 2,
            )
            if graph_candidates:
                # Graph returned results — use them, still score tone below
                candidates = graph_candidates
                logger.info(
                    f"Complementary items via graph: {len(candidates)} candidates"
                )
            else:
                raise ValueError("graph returned no results — falling back")
        except Exception as e:
            logger.warning(f"Graph lookup failed, falling back to embedding search: {e}")
            # Fall back: infer category then use embedding search
            if not category:
                if seed_category == 'top':
                    category = 'pants'
                elif seed_category == 'pants':
                    category = 'top'
            candidates = get_matching_items(
                user_id=user_id,
                target_embedding=seed_embedding,
                top_k=top_k * 2,
                category=category,
            )
    else:
        # Frame-embedding mode: no item_id, use embedding search with category hint
        if not category:
            if seed_category == 'top':
                category = 'pants'
            elif seed_category == 'pants':
                category = 'top'
        candidates = get_matching_items(
            user_id=user_id,
            target_embedding=seed_embedding,
            top_k=top_k * 2,
            category=category,
        )

    # Score candidates by tone compatibility
    scored_suggestions = []
    for item in candidates:
        item_tone = item.get('semantic_data', {}).get('tone', 'neutral')
        tone_compatible = tones_compatible(seed_tone, item_tone)
        
        scored_suggestions.append({
            **item,
            'tone': item_tone,
            'tone_compatible': tone_compatible,
            'composite_score': item['similarity'] * (1.2 if tone_compatible else 0.8)
        })
    
    # Sort by composite score and take top K
    scored_suggestions.sort(key=lambda x: x['composite_score'], reverse=True)
    top_suggestions = scored_suggestions[:top_k]
    
    logger.info(f"Found {len(top_suggestions)} complementary items")
    
    return {
        'seed_item': seed_item,  # Will be None if using frame embedding
        'seed_category': seed_category,
        'suggestions': top_suggestions
    }


def _get_reference_embedding(seed_items: List[str], context: Dict, model, processor):
    """
    Get reference embedding for outfit search.
    
    Args:
        seed_items: Optional list of seed item IDs
        context: Extracted context dictionary
        model: FashionCLIP model
        processor: FashionCLIP processor
        
    Returns:
        reference_embedding: List of floats (512-dim)
    """
    if seed_items:
        seed_item = get_item_by_id(seed_items[0], include_embedding=True)
        if not seed_item:
            logger.error("Seed item not found")
            return None
        
        reference_embedding = seed_item['image_embedding']
        logger.info(f"Using seed item: {seed_item.get('category')}")
    else:
        context_text = f"{context['style']} {context['mood']} {context['occasion']}"
        reference_embedding = generate_text_embedding(context_text, model, processor)
        if hasattr(reference_embedding, 'tolist'):
            reference_embedding = reference_embedding.tolist()
        logger.info("Generated embedding from prompt context")
    
    return reference_embedding


def _get_candidate_items(
    user_id: str,
    reference_embedding: List[float],
    seed_items: List[str],
    top_k: int = 3,
    filters: Optional[Dict] = None
) -> Dict[str, List[Dict]]:
    """
    Get candidate items per category with optional filtering.
    
    Args:
        user_id: User's UUID
        reference_embedding: Reference embedding for similarity search
        seed_items: List of seed item IDs to lock categories
        top_k: Number of items to fetch per category
        filters: Optional filters {'exclude_items': [...], 'exclude_colors': [...]}
        
    Returns:
        Dictionary mapping category to list of items
    """
    categories = {
        'top': [],
        'pants': []
    }
    
    # Build seed categories dictionary
    seed_categories = {}
    if seed_items:
        for seed_id in seed_items:
            seed = get_item_by_id(seed_id, include_image=True, include_embedding=True)
            if seed:
                seed_categories[seed['category']] = seed
    
    # Extract filters if provided
    exclude_item_ids = set(filters.get('exclude_items', [])) if filters else set()
    exclude_colors = set(c.lower() for c in filters.get('exclude_colors', [])) if filters else set()
    
    for category in ['top', 'pants']:
        if category in seed_categories:
            # Use seed item for this category
            categories[category] = [seed_categories[category]]
            logger.info(f"Using seed {category}")
        else:
            # Fetch candidates
            fetch_count = top_k * 2 if filters else top_k
            candidates = get_matching_items(
                user_id=user_id,
                target_embedding=reference_embedding,
                top_k=fetch_count,
                category=category
            )
            
            # Apply filters if needed
            if filters and (exclude_item_ids or exclude_colors):
                filtered_candidates = []
                for item in candidates:
                    # Exclude specific items
                    if item['item_id'] in exclude_item_ids:
                        continue
                    
                    # Exclude colors
                    item_color = item.get('color', '').lower()
                    if item_color in exclude_colors:
                        continue
                    
                    filtered_candidates.append(item)
                    
                    if len(filtered_candidates) >= top_k:
                        break
                
                categories[category] = filtered_candidates
                logger.info(f"Found {len(filtered_candidates)} {category} candidates after filtering")
            else:
                categories[category] = candidates
                logger.info(f"Found {len(candidates)} {category} candidates")
    
    return categories


# =============================================================================
# AUTO-ANCHOR DETERMINATION (V1.5)
# =============================================================================

import re

# Regex patterns for keyword detection with word boundaries
PANTS_PATTERN = re.compile(
    r'\b(jeans?|pants?|trousers?|chinos?|shorts?|slacks?|'
    r'sweatpants?|leggings?|denim)\b',
    re.IGNORECASE
)
UPPER_PATTERN = re.compile(
    r'\b(shirts?|sweaters?|jackets?|blazers?|hoodies?|coats?|'
    r'tops?|t-?shirts?|tees?|blouses?)\b',
    re.IGNORECASE
)

# Occasion keywords for fallback policy
ACTIVITY_PANTS_OCCASIONS = {
    'running', 'workout', 'gym', 'exercise', 'hiking',
    'walking', 'errands', 'travel', 'airport', 'flight'
}

SOCIAL_UPPER_OCCASIONS = {
    'date', 'dinner', 'meeting', 'interview', 'presentation',
    'party', 'event', 'wedding', 'coffee', 'brunch'
}

# Configuration constants
ANCHOR_CONFIDENCE_THRESHOLD = 0.6

# Anchor type classification
# Statement items: Bold, attention-grabbing pieces that define the outfit
STATEMENT_COLORS = {'red', 'yellow', 'pink', 'purple', 'orange', 'bright', 'neon'}
STATEMENT_PATTERNS = {'floral', 'geometric', 'animal print', 'bold stripes', 'graphic'}
STATEMENT_VIBES = {'bold', 'dramatic', 'eye-catching', 'statement', 'unique', 'striking'}

# Base items: Foundation pieces, versatile and neutral
BASE_COLORS = {'black', 'white', 'gray', 'grey', 'navy', 'beige', 'tan', 'brown', 'cream'}
BASE_PATTERNS = {'solid', 'plain', None}
BASE_VIBES = {'classic', 'versatile', 'timeless', 'basic', 'essential'}


def classify_anchor_type(
    item: Dict,
    user_history: Optional[List[Dict]] = None,
    wear_frequency_threshold: float = 0.15
) -> str:
    """
    Classify item's role in outfit composition.
    
    Types:
    - Statement: Bold, attention-grabbing (patterned blazer, red dress, graphic tee)
    - Base: Foundation, versatile (black pants, white tee, navy blazer)
    - Identity: Personal signature items (worn frequently, user's favorites)
    
    Args:
        item: Item dict with semantic_data
        user_history: Optional list of past outfit dicts for frequency analysis
        wear_frequency_threshold: Items worn more than this % are considered Identity
        
    Returns:
        "statement" | "base" | "identity"
    """
    semantics = item.get('semantic_data', {})
    item_id = item.get('item_id')
    
    # Priority 1: Identity (based on wear history)
    if user_history and item_id:
        wear_count = sum(1 for outfit in user_history 
                        if item_id in outfit.get('item_ids', []))
        total_outfits = len(user_history)
        
        if total_outfits > 5:  # Need meaningful sample size
            wear_frequency = wear_count / total_outfits
            if wear_frequency >= wear_frequency_threshold:
                logger.debug(f"[ANCHOR TYPE] {item_id[:8]} classified as IDENTITY (worn {wear_frequency:.1%})")
                return 'identity'
    
    # Priority 2: Statement detection (visual dominance)
    color = (semantics.get('color') or '').lower()
    pattern = (semantics.get('pattern') or '').lower()
    vibes = set(v.lower() for v in semantics.get('vibes', []))
    
    is_statement = (
        any(stmt_color in color for stmt_color in STATEMENT_COLORS) or
        any(stmt_pattern in pattern for stmt_pattern in STATEMENT_PATTERNS) or
        bool(vibes & STATEMENT_VIBES)
    )
    
    if is_statement:
        logger.debug(f"[ANCHOR TYPE] {item_id[:8] if item_id else 'unknown'} classified as STATEMENT")
        return 'statement'
    
    # Priority 3: Base (neutrals, solids)
    is_base = (
        any(base_color in color for base_color in BASE_COLORS) and
        pattern in BASE_PATTERNS
    )
    
    if is_base:
        logger.debug(f"[ANCHOR TYPE] {item_id[:8] if item_id else 'unknown'} classified as BASE")
        return 'base'
    
    # Default: Base (safe assumption for unclassified items)
    logger.debug(f"[ANCHOR TYPE] {item_id[:8] if item_id else 'unknown'} defaulting to BASE")
    return 'base'


def calculate_item_boldness(item: Dict) -> Dict[str, float]:
    """
    Calculate dimension-aware boldness scores for an item.
    
    Returns boldness as a dict of dimensions rather than a scalar, enabling:
    - Cross-dimensional reasoning (e.g., "bold color + neutral pattern")
    - Intelligent mixing in Elevated mode ("allow secondary element in DIFFERENT dimension")
    - Tension scoring in Experimental mode (cross-dimensional = 0.8, same = 0.2)
    
    Dimensions:
    - color: Saturation/brightness (red, yellow vs. black, white, grey)
    - pattern: Visual complexity (floral, geometric vs. solid)
    - silhouette: Shape boldness (oversized, structured vs. relaxed, fitted)
    - material: Texture/finish (leather, sequins, velvet vs. cotton, denim)
    
    Args:
        item: Item dict with semantic_data
        
    Returns:
        Dict with keys 'color', 'pattern', 'silhouette', 'material', each 0.0-1.0
        (0 = safe/neutral, 1 = maximum boldness in that dimension)
    """
    semantics = item.get('semantic_data', {})
    color = (semantics.get('color') or item.get('color') or
             semantics.get('primary_color') or '').lower()
    pattern = (semantics.get('pattern') or '').lower()
    vibes = set(v.lower() for v in semantics.get('vibes', []))
    material = (semantics.get('material') or '').lower()
    
    boldness = {
        'color': 0.0,
        'pattern': 0.0,
        'silhouette': 0.0,
        'material': 0.0
    }
    
    # Color boldness (0.0-1.0)
    if any(bold_color in color for bold_color in STATEMENT_COLORS):
        boldness['color'] = 1.0
    elif any(neutral in color for neutral in BASE_COLORS):
        boldness['color'] = 0.0
    elif any(mid in color for mid in {'blue', 'green', 'brown', 'burgundy', 'olive'}):
        boldness['color'] = 0.4  # Mid-tone colors
    else:
        boldness['color'] = 0.5  # Unknown colors default to moderate
    
    # Pattern boldness (0.0-1.0)
    # When pattern field is empty, try to infer from description text.
    if not pattern:
        desc = (semantics.get('description') or semantics.get('display_name') or '').lower()
        _pattern_kw = {
            'graphic': 'graphic', 'print': 'graphic', 'logo': 'graphic',
            'striped': 'stripes', 'stripe': 'stripes',
            'plaid': 'plaid', 'check': 'plaid', 'tartan': 'plaid',
            'floral': 'floral', 'flower': 'floral',
            'multicolor': 'multicolor', 'multi-color': 'multicolor', 'colorblock': 'multicolor',
            'animal': 'animal print', 'leopard': 'animal print', 'camo': 'geometric',
            'geometric': 'geometric', 'abstract': 'geometric',
        }
        for kw, pat in _pattern_kw.items():
            if kw in desc:
                pattern = pat
                break

    if any(bold_pattern in pattern for bold_pattern in STATEMENT_PATTERNS):
        boldness['pattern'] = 1.0
    elif not pattern or pattern in BASE_PATTERNS or 'solid' in pattern or 'plain' in pattern:
        boldness['pattern'] = 0.0  # Unknown defaults to solid/safe
    elif any(subtle in pattern for subtle in {'pinstripe', 'micro', 'subtle', 'tonal'}):
        boldness['pattern'] = 0.3  # Subtle patterns
    else:
        boldness['pattern'] = 0.6  # Moderate patterns (stripes, dots, etc.)
    
    # Silhouette boldness (0.0-1.0) - inferred from vibes and category
    bold_silhouette_vibes = {'oversized', 'structured', 'dramatic', 'statement', 'voluminous', 'architectural'}
    neutral_silhouette_vibes = {'relaxed', 'fitted', 'tailored', 'slim', 'classic'}
    
    if vibes & bold_silhouette_vibes:
        boldness['silhouette'] = 1.0
    elif vibes & neutral_silhouette_vibes:
        boldness['silhouette'] = 0.3  # Fitted/tailored is slightly bold
    else:
        boldness['silhouette'] = 0.5  # Default moderate
    
    # Material boldness (0.0-1.0)
    bold_materials = {'leather', 'sequin', 'velvet', 'silk', 'satin', 'metallic', 'patent', 'fur', 'suede'}
    neutral_materials = {'cotton', 'denim', 'jersey', 'knit', 'linen', 'wool', 'fleece'}
    
    if any(bold_mat in material for bold_mat in bold_materials):
        boldness['material'] = 1.0
    elif any(neutral_mat in material for neutral_mat in neutral_materials):
        boldness['material'] = 0.2  # Basic materials have slight texture
    else:
        boldness['material'] = 0.5  # Unknown materials default to moderate
    
    return boldness


def get_overall_boldness(dimensional_boldness: Dict[str, float]) -> float:
    """
    Calculate scalar boldness from dimensional scores for backward compatibility.
    
    Uses weighted average emphasizing visual impact dimensions (color, pattern).
    
    Args:
        dimensional_boldness: Dict from calculate_item_boldness()
        
    Returns:
        Scalar boldness 0.0-1.0
    """
    weights = {
        'color': 0.35,      # Most visually dominant
        'pattern': 0.30,    # Second most impactful
        'silhouette': 0.20, # Shape contributes
        'material': 0.15    # Texture is subtle
    }
    
    return sum(dimensional_boldness[dim] * weights[dim] for dim in weights)


def calculate_tension_score(
    anchor_boldness: Dict[str, float],
    candidate_boldness: Dict[str, float]
) -> float:
    """
    Calculate tension score between anchor and candidate items for Experimental mode.
    
    Tension logic (per spec):
    - Same dimension boldness: Low tension (0.2) - predictable, less interesting
    - Different dimension boldness: High tension (0.8) - creates "legible tension"
    
    Example:
    - Red solid tee (color=1.0, pattern=0.0) + Red floral skirt (color=1.0, pattern=1.0)
      → Same dimension (color) = 0.2 tension (too matchy)
    - Red solid tee (color=1.0, pattern=0.0) + Black floral skirt (color=0.0, pattern=1.0)
      → Different dimensions = 0.8 tension (interesting contrast)
    
    Args:
        anchor_boldness: Dimensional boldness dict for anchor item
        candidate_boldness: Dimensional boldness dict for candidate item
        
    Returns:
        Tension score 0.0-1.0 (higher = more cross-dimensional tension)
    """
    # Find which dimensions are bold (threshold > 0.6)
    BOLD_THRESHOLD = 0.6
    
    anchor_bold_dims = {dim for dim, score in anchor_boldness.items() if score > BOLD_THRESHOLD}
    candidate_bold_dims = {dim for dim, score in candidate_boldness.items() if score > BOLD_THRESHOLD}
    
    # No bold elements = no tension calculation possible
    if not anchor_bold_dims and not candidate_bold_dims:
        return 0.5  # Neutral - both items are neutral
    
    # Count overlap in bold dimensions
    overlap = len(anchor_bold_dims & candidate_bold_dims)
    total_bold = len(anchor_bold_dims | candidate_bold_dims)
    
    if total_bold == 0:
        return 0.5  # Edge case - shouldn't happen given above check
    
    # Tension score: Low overlap = high tension (cross-dimensional)
    # High overlap = low tension (same dimension)
    overlap_ratio = overlap / total_bold
    
    # Invert: 0% overlap → 0.8 tension, 100% overlap → 0.2 tension
    tension = 0.8 - (overlap_ratio * 0.6)
    
    return tension


def determine_anchor_direction(
    targets: Dict,
    user_profile: Optional[Dict] = None,
    anchor_type: Optional[str] = None
) -> str:
    """
    Determine how to build around the anchor item.
    
    Directions:
    - Safe: Everything else neutral, restrained (low risk tolerance, high formality)
    - Elevated: Allow one secondary element of interest (moderate risk, balanced outfit)
    - Experimental: Intentional tension, multiple bold elements (high risk tolerance)
    
    Fashion-informed defaults by anchor type (per spec):
    - Statement anchor → Safe: Bold piece needs careful pairing
    - Base anchor → Elevated: Neutral foundation allows experimentation
    - Identity anchor → Safe: Respect user's established style
    
    Args:
        targets: Outfit targets with formality, risk_tolerance
        user_profile: Optional user profile with style preferences
        anchor_type: Optional anchor classification ("statement"|"base"|"identity")
        
    Returns:
        "safe" | "elevated" | "experimental"
    """
    formality = targets.get('target_formality', 5)
    risk_tolerance = targets.get('risk_tolerance', 0.5)
    
    # High formality always gets Safe treatment
    if formality >= 8:
        return 'safe'
    
    # Direction defaults by anchor type (fashion logic, per spec Section 3.3)
    if anchor_type:
        if anchor_type == 'statement' and risk_tolerance < 0.7:
            # Statement pieces need restraint unless user explicitly wants Experimental
            return 'safe'
        elif anchor_type == 'base' and 0.3 <= risk_tolerance <= 0.7:
            # Base pieces are safe foundations - encourage elevated styling
            return 'elevated'
        elif anchor_type == 'identity':
            # Identity items represent established style - default to safe
            return 'safe'
    
    # Risk tolerance is primary driver for non-default cases
    if risk_tolerance < 0.3:
        return 'safe'
    elif risk_tolerance > 0.7:
        return 'experimental'
    else:
        return 'elevated'


def detect_too_many_anchors(items: List[Dict], threshold: int = 2) -> Optional[str]:
    """
    Detect when multiple statement pieces create conflict.
    
    Args:
        items: List of items being combined
        threshold: Maximum number of statement pieces allowed
        
    Returns:
        Warning message if conflict detected, None otherwise
    """
    statement_items = [item for item in items if item.get('anchor_type') == 'statement']
    
    if len(statement_items) > threshold:
        item_names = [item.get('semantic_data', {}).get('display_name', 'item') 
                     for item in statement_items]
        return f"Too many statement pieces: {', '.join(item_names[:3])}. Consider choosing one hero item."
    
    return None


def _check_explicit_keywords(prompt: str) -> Optional[Dict[str, Any]]:
    """
    Check if user explicitly mentioned a garment category.
    Uses regex to handle punctuation, plurals, and hyphenation.
    
    Returns category of first-mentioned garment, or None.
    
    Args:
        prompt: User's text prompt
        
    Returns:
        Dict with category, reason, confidence, source or None
    """
    pants_matches = list(PANTS_PATTERN.finditer(prompt))
    upper_matches = list(UPPER_PATTERN.finditer(prompt))
    
    has_pants = len(pants_matches) > 0
    has_upper = len(upper_matches) > 0
    
    if has_pants and not has_upper:
        return {
            "category": "pants",
            "reason": f"keyword:{pants_matches[0].group()}",
            "confidence": 1.0,
            "source": "keyword"
        }
    elif has_upper and not has_pants:
        return {
            "category": "top",
            "reason": f"keyword:{upper_matches[0].group()}",
            "confidence": 1.0,
            "source": "keyword"
        }
    elif has_pants and has_upper:
        # Both mentioned - anchor whichever appears first
        first_pants_pos = pants_matches[0].start()
        first_upper_pos = upper_matches[0].start()
        
        if first_pants_pos < first_upper_pos:
            return {
                "category": "pants",
                "reason": f"keyword:{pants_matches[0].group()}_first",
                "confidence": 1.0,
                "source": "keyword"
            }
        else:
            return {
                "category": "top",
                "reason": f"keyword:{upper_matches[0].group()}_first",
                "confidence": 1.0,
                "source": "keyword"
            }
    
    return None


def _fallback_policy(targets: Dict) -> Dict[str, Any]:
    """
    Fallback anchor determination using occasion + formality.
    
    Activity-based occasions → anchor pants (comfort matters)
    Social occasions → anchor upper (impression matters)
    Then fallback to formality as tiebreaker.
    
    Args:
        targets: Target spec from infer_outfit_targets()
        
    Returns:
        Dict with category, reason, confidence, source
    """
    occasion = (targets.get("occasion") or "").lower()
    formality = targets.get("target_formality") or 5
    
    # Check occasion-specific keywords first
    occasion_words = set(occasion.split())
    
    if occasion_words & ACTIVITY_PANTS_OCCASIONS:
        return {
            "category": "pants",
            "reason": f"activity_occasion:{occasion}",
            "confidence": 0.5,
            "source": "fallback"
        }
    
    if occasion_words & SOCIAL_UPPER_OCCASIONS:
        return {
            "category": "top",
            "reason": f"social_occasion:{occasion}",
            "confidence": 0.5,
            "source": "fallback"
        }
    
    # Fallback to formality-based rules
    if formality >= 6:
        return {
            "category": "top",
            "reason": "formal_default",
            "confidence": 0.5,
            "source": "fallback"
        }
    elif formality <= 4:
        return {
            "category": "pants",
            "reason": "casual_default",
            "confidence": 0.5,
            "source": "fallback"
        }
    else:
        return {
            "category": "top",
            "reason": "neutral_default",
            "confidence": 0.5,
            "source": "fallback"
        }


def determine_anchor(
    user_prompt: str,
    targets: Dict,
    user_profile: Optional[Dict] = None
) -> Optional[Dict]:
    """
    Determine outfit anchor using hybrid 3-tier approach.
    
    Tier 1: Explicit keywords (highest priority) - user said "jeans" or "sweater"
    Tier 2: LLM suggestion (if confident >= 0.6) - contextual understanding
    Tier 3: Deterministic fallback - occasion + formality rules
    
    Enhanced: Now includes guidance on preferred anchor type (statement vs base)
    and direction (safe/elevated/experimental) for building around the anchor.
    
    Args:
        user_prompt: User's natural language request
        targets: Target spec from infer_outfit_targets() (includes anchor fields)
        user_profile: Optional user profile with style preferences
        
    Returns:
        Dict with:
        {
            "category": "top" | "pants",
            "reason": str,
            "confidence": float,
            "source": "llm" | "keyword" | "fallback",
            "preferred_type": "statement" | "base" | None,
            "direction": "safe" | "elevated" | "experimental"  # NEW
        }
        OR None if anchoring should be skipped
    """
    # Determine direction once (applies to all tiers)
    direction = determine_anchor_direction(targets, user_profile)
    
    # Tier 1: Check explicit keywords (highest priority)
    keyword_result = _check_explicit_keywords(user_prompt)
    if keyword_result:
        # Add preferred type based on context
        keyword_result['preferred_type'] = _infer_preferred_anchor_type(targets, user_profile)
        keyword_result['direction'] = direction
        logger.info(f"[ANCHOR] Tier 1 (keyword): {keyword_result['category']} - {keyword_result['reason']} "
                   f"(prefer: {keyword_result['preferred_type']}, direction: {direction})")
        return keyword_result
    
    # Tier 2: Validate and use LLM suggestion if confident
    llm_confidence = targets.get("anchor_confidence", 0)
    llm_category = targets.get("anchor_category")
    llm_reason = targets.get("anchor_reason", "unknown")
    
    # Strict validation
    if (
        isinstance(llm_confidence, (int, float)) and 
        llm_confidence >= ANCHOR_CONFIDENCE_THRESHOLD and
        llm_category in ["top", "pants"]
    ):
        result = {
            "category": llm_category,
            "reason": f"llm:{llm_reason}",
            "confidence": llm_confidence,
            "source": "llm",
            "preferred_type": _infer_preferred_anchor_type(targets, user_profile),
            "direction": direction
        }
        logger.info(f"[ANCHOR] Tier 2 (LLM): {result['category']} - confidence={llm_confidence:.2f}, "
                   f"reason={llm_reason} (prefer: {result['preferred_type']}, direction: {direction})")
        return result
    
    # Tier 3: Fallback to deterministic rules
    result = _fallback_policy(targets)
    result['preferred_type'] = _infer_preferred_anchor_type(targets, user_profile)
    result['direction'] = direction
    logger.info(f"[ANCHOR] Tier 3 (fallback): {result['category']} - {result['reason']} "
               f"(prefer: {result['preferred_type']}, direction: {direction})")
    return result


def _infer_preferred_anchor_type(
    targets: Dict,
    user_profile: Optional[Dict] = None
) -> Optional[str]:
    """
    Infer whether a statement or base anchor is more appropriate.
    
    Logic:
    - High-formality occasions (8+) → prefer base (safe, refined)
    - Low risk tolerance → prefer base (conservative)
    - High risk tolerance + casual → prefer statement (expressive)
    - Default: None (no preference, use best available)
    
    Args:
        targets: Outfit targets with formality, risk_tolerance
        user_profile: Optional user profile with style preferences
        
    Returns:
        "statement" | "base" | None
    """
    formality = targets.get('target_formality', 5)
    risk_tolerance = targets.get('risk_tolerance', 0.5)
    
    # Extract user style preferences if available
    style_prefs = user_profile.get('style_preferences', {}) if user_profile else {}
    overall_style = style_prefs.get('overall_style', '').lower()
    
    # High formality → base anchors (conservative)
    if formality >= 8:
        return 'base'
    
    # Low risk tolerance → base anchors
    if risk_tolerance < 0.3:
        return 'base'
    
    # High risk + casual → statement pieces
    if risk_tolerance > 0.7 and formality <= 4:
        return 'statement'
    
    # User style influences
    if 'minimalist' in overall_style or 'classic' in overall_style:
        return 'base'
    
    if 'bold' in overall_style or 'eclectic' in overall_style:
        return 'statement'
    
    # Default: no strong preference
    return None


# =============================================================================
# LAYER SYSTEM HELPERS (Day 3)
# Functions for slot-based outfit composition using WEATHER_LAYER_RULES
# =============================================================================

def merge_and_score_candidates(
    clip_candidates: List[Dict],
    semantic_candidates: List[Dict],
    targets: Dict,
    excluded_ids: Optional[List[str]] = None,
    user_profile: Optional[Dict] = None,
    outcome_item_scores: Optional[Dict[str, float]] = None,
) -> List[Dict]:
    """
    Union and dedup CLIP + semantic candidates, then score each against targets.

    CLIP candidates take priority; semantic-only items receive median CLIP similarity
    so they compete fairly on target alignment without a similarity advantage.

    If outcome_item_scores is provided, items from 'wore' outfits get a boost
    and items from 'rejected' outfits get a penalty on their composite score.

    Returns list sorted by composite_score descending.
    """
    excluded = set(str(i) for i in (excluded_ids or []))

    clip_sims = sorted([item.get('similarity', 0.0) for item in clip_candidates])
    median_sim = clip_sims[len(clip_sims) // 2] if clip_sims else 0.5

    seen_ids: set = {str(item.get('item_id', '')) for item in clip_candidates}
    candidates = list(clip_candidates)
    for item in semantic_candidates:
        iid = str(item.get('item_id', ''))
        if iid not in seen_ids:
            item['similarity'] = median_sim
            candidates.append(item)
            seen_ids.add(iid)

    if excluded:
        candidates = [c for c in candidates if str(c.get('item_id', '')) not in excluded]

    up = user_profile or {}
    for item in candidates:
        ts = score_item_against_targets(item, targets, up)
        item['target_score'] = ts
        sim = item.get('similarity', 0.5)
        base_composite = (0.2 * sim) + (0.8 * ts['composite_score'])

        # Apply outcome feedback adjustment (wore = boost, rejected = penalty)
        if outcome_item_scores:
            iid = str(item.get('item_id', ''))
            outcome_adj = outcome_item_scores.get(iid, 0.0)
            base_composite += outcome_adj
            if outcome_adj != 0.0:
                item['_outcome_adjustment'] = outcome_adj

        item['composite_score'] = round(max(0.0, min(1.0, base_composite)), 4)

    candidates.sort(key=lambda x: x.get('composite_score', 0.0), reverse=True)
    return candidates


def get_candidates_for_layer(
    user_id: str,
    layer_position: str,
    targets: Dict,
    reference_embedding: Optional[List] = None,
    top_k: int = 10,
    excluded_item_ids: Optional[List[str]] = None,
    item_types: Optional[List[str]] = None,
    user_profile: Optional[Dict] = None,
    locked_items: Optional[Dict] = None,
    outcome_item_scores: Optional[Dict[str, float]] = None,
) -> List[Dict]:
    """
    Retrieve and score candidate items for a specific layer slot.

    Combines CLIP embedding retrieval with semantic soft-filter, deduplicates,
    scores against targets, and returns the merged pool sorted by composite_score.

    Args:
        user_id:            User to retrieve items for.
        layer_position:     One of the 8 canonical positions (under/base/mid/...).
        targets:            Outfit targets dict from infer_outfit_targets().
        reference_embedding: Optional CLIP embedding to guide similarity retrieval.
        top_k:              Max items to fetch via CLIP.
        excluded_item_ids:  Items already in the outfit that should not be repeated.
        item_types:         Optional subcategory filter (future use).
        user_profile:       User styling profile for scoring personalisation.

    Returns:
        List[Dict] of candidate items sorted by composite_score descending.
    """
    from methods.retrieval import get_matching_items_by_layer, get_semantic_candidates_by_layer

    target_formality = targets.get('target_formality', 5)
    target_vibes = targets.get('target_vibes', [])
    occasion_str = targets.get('occasion', '')
    preferred_styles = _get_preferred_styles_for_occasion(occasion_str)

    # 1. CLIP embedding retrieval (visual similarity by layer slot)
    # When semantic retrieval is disabled, bump top_k by 5 to partially compensate
    # for lost candidate diversity (CLIP fetches more items per slot instead).
    _clip_top_k = min(top_k + len(excluded_item_ids or []), MAX_TOP_K)
    if not _USE_SEMANTIC_RETRIEVAL:
        _clip_top_k = min(_clip_top_k + 5, MAX_TOP_K)

    clip_candidates: List[Dict] = []
    if reference_embedding is not None:
        clip_candidates = get_matching_items_by_layer(
            user_id=user_id,
            layer_position=layer_position,
            target_embedding=reference_embedding,
            embedding_type='image',
            top_k=_clip_top_k,
        )
        for item in clip_candidates:
            item['_retrieval_source'] = 'clip'

    # 2. Semantic soft-filter retrieval (formality + vibes by layer slot)
    # Gated by _USE_SEMANTIC_RETRIEVAL. When disabled, CLIP-only retrieval halves
    # DB round-trips from 14 to 7. The scoring step (score_item_against_targets)
    # already filters on formality/vibe/palette, making this pre-filter redundant
    # for small-medium closets where CLIP and semantic results overlap heavily.
    semantic_candidates: List[Dict] = []
    if _USE_SEMANTIC_RETRIEVAL:
        semantic_candidates = get_semantic_candidates_by_layer(
            user_id=user_id,
            layer_position=layer_position,
            styles=preferred_styles,
            vibes=target_vibes,
            formality_min=max(1, target_formality - 2),
            formality_max=min(10, target_formality + 2),
            limit=20,
        )
        for item in semantic_candidates:
            item['_retrieval_source'] = 'semantic'

    logger.debug(
        f"[LAYER:{layer_position}] {len(clip_candidates)} clip + "
        f"{len(semantic_candidates)} semantic candidates"
    )

    candidate_pool = merge_and_score_candidates(
        clip_candidates, semantic_candidates, targets,
        excluded_ids=excluded_item_ids,
        user_profile=user_profile,
        outcome_item_scores=outcome_item_scores,
    )

    # ---- Dislike enforcement: filter items matching user's dislikes_constraints ----
    _disliked_items = ((user_profile or {}).get('dislikes_constraints') or {}).get('items') or []
    if _disliked_items and candidate_pool:
        _norm_dislikes = {d.lower().strip().replace('_', ' ').replace('-', ' ') for d in _disliked_items}
        def _matches_dislike(item: Dict) -> bool:
            sd = item.get('semantic_data') or {}
            fields = [
                (sd.get('base_type') or '').lower().strip(),
                (item.get('item_type') or '').lower().strip(),
            ]
            for field_val in fields:
                if not field_val:
                    continue
                for dl in _norm_dislikes:
                    if dl in field_val:
                        return True
            return False
        _filtered = [c for c in candidate_pool if not _matches_dislike(c)]
        # Pool preservation: never reduce to fewer than 2 candidates
        if len(_filtered) >= 2:
            if len(_filtered) < len(candidate_pool):
                logger.info(
                    f"[LAYER:{layer_position}] Dislike filter: {len(candidate_pool)} → {len(_filtered)} "
                    f"(removed {len(candidate_pool) - len(_filtered)} disliked items)"
                )
            candidate_pool = _filtered

    # ---- Compatibility graph boost (applied when anchor items are locked) ----
    if locked_items and candidate_pool:
        try:
            from services.compatibility import compute_context_boost, MIN_GRAPH_EDGES_FOR_BOOST
            locked_ids = [str(i['item_id']) for i in locked_items.values() if i]
            candidate_ids = [str(c['item_id']) for c in candidate_pool]
            edge_data = _get_compat_db().get_batch_compatibility(candidate_ids, locked_ids, user_id)

            # Only apply boost when enough candidates have real edge data.
            # Below this threshold the graph is too sparse — a near-constant
            # offset would compress scoring range without improving ranking.
            if len(edge_data) >= MIN_GRAPH_EDGES_FOR_BOOST:
                for candidate in candidate_pool:
                    cid = str(candidate['item_id'])
                    edges = edge_data.get(cid)
                    if edges:
                        candidate['_graph_boost'] = compute_context_boost(edges, targets)

                # Soft pre-filter: drop candidates with known poor compatibility.
                # Candidates without graph data (no '_graph_boost') pass through.
                candidate_pool = [
                    c for c in candidate_pool if c.get('_graph_boost', 1.0) >= 0.15
                ]

                # Blend graph boost into composite_score (15% weight) — only for
                # candidates with real edge data; others keep original score.
                graph_weight = 0.15
                original_weight = 1.0 - graph_weight
                for candidate in candidate_pool:
                    if '_graph_boost' in candidate:
                        candidate['composite_score'] = (
                            original_weight * candidate.get('composite_score', 0.0)
                            + graph_weight * candidate['_graph_boost']
                        )
                candidate_pool.sort(key=lambda x: x.get('composite_score', 0.0), reverse=True)
                logger.debug(
                    f"[LAYER:{layer_position}] Graph boost applied to "
                    f"{len(edge_data)} / {len(candidate_pool)} candidates"
                )
            else:
                logger.debug(
                    f"[LAYER:{layer_position}] Graph boost skipped — "
                    f"{len(edge_data)} candidates with edges "
                    f"(need {MIN_GRAPH_EDGES_FOR_BOOST})"
                )
        except Exception as e:
            logger.warning(f"Graph boost failed (non-blocking): {e}")

    return candidate_pool


def resolve_pick_one(
    pick_one_slots: List[str],
    layer_candidates: Dict[str, List[Dict]],
    targets: Dict,
) -> Optional[str]:
    """
    From a mutually-exclusive slot group, return the one whose top candidate
    has the highest composite_score.

    Used for Hot weather's [under, base] pick_one: if the user has a tank top
    scoring 0.82 and a tee scoring 0.71, the tank slot wins and the tee pool
    is dropped from the composition.

    Args:
        pick_one_slots:   List of slot names that are mutually exclusive.
        layer_candidates: Per-slot candidate lists (from get_candidates_for_layer).
        targets:          Outfit targets (not used directly but passed for context).

    Returns:
        Winning slot name, or None if no slot has any candidates.
    """
    best_slot: Optional[str] = None
    best_score: float = -1.0
    for slot in pick_one_slots:
        pool = layer_candidates.get(slot, [])
        if pool:
            top_score = pool[0].get('composite_score', 0.0)
            if top_score > best_score:
                best_score = top_score
                best_slot = slot
    if best_slot:
        logger.debug(f"[PICK_ONE] winner={best_slot!r} (score={best_score:.3f}) "
                     f"from {pick_one_slots}")
    return best_slot


def resolve_anchor_with_layers(
    anchor_item: Dict,
    layer_candidates: Dict[str, List[Dict]],
    rules: Dict,
) -> Tuple[Dict[str, List[Dict]], Dict]:
    """
    Lock an anchor item into its layer slot so Phase 1 cross-product treats it
    as the fixed choice for that position.

    Returns:
        updated_candidates: layer_candidates with anchor's slot replaced by [anchor_item].
        updated_rules:      rules with anchor's slot removed from required/suggested/optional
                            (it's already resolved — no need to cross-product it).
    """
    anchor_layer = anchor_item.get('layer_position', 'base')

    # Ensure composite_score exists on anchor for consistent downstream scoring
    if 'composite_score' not in anchor_item:
        anchor_item['composite_score'] = anchor_item.get('anchor_score', 0.5)

    updated_candidates = dict(layer_candidates)
    updated_candidates[anchor_layer] = [anchor_item]

    # Remove anchor's slot from rule lists so cross_product_required doesn't
    # fetch a competing pool for it
    def _remove(slot_list: List[str]) -> List[str]:
        return [s for s in slot_list if s != anchor_layer]

    updated_rules = {
        # Keep anchor slot IN required — it has exactly one candidate (the anchor)
        # so cross_product_required will pin it without combinatorial explosion.
        # Only remove anchor from suggested/optional/pick_one (no competing pool).
        'required':  rules.get('required', [])[:],
        'suggested': _remove(rules.get('suggested', [])),
        'optional':  _remove(rules.get('optional', [])),
        'pick_one':  _remove(rules.get('pick_one', [])),
        'excluded':  rules.get('excluded', []),
        '_anchor_slot': anchor_layer,
    }

    logger.debug(
        f"[ANCHOR→LAYERS] locked {anchor_item.get('item_id', 'unknown')[:8]} "
        f"into slot={anchor_layer!r}, updated required={updated_rules['required']}"
    )
    return updated_candidates, updated_rules


def cross_product_required(
    required_slots: List[str],
    layer_candidates: Dict[str, List[Dict]],
    targets: Dict,
    user_profile: Optional[Dict] = None,
    max_per_slot: int = 3,
) -> List[Dict]:
    """
    Phase 1 composition: enumerate all combinations across required layer slots,
    score each combo, return sorted list of outfit cores.

    With max_per_slot=3 and 3 required slots (base × bottom × feet) this is
    at most 3³ = 27 score calls — well within O(n³) budget.

    Args:
        required_slots:   Layer positions that MUST be filled (e.g. ['base','bottom','feet']).
        layer_candidates: Dict mapping slot → scored candidate list.
        targets:          Outfit targets for scoring.
        user_profile:     User profile for personalised scoring.
        max_per_slot:     Max candidates to cross-product per slot (default 3).

    Returns:
        List of outfit-core dicts sorted by composite_score descending.
        Each dict: {items, item_details, layer_roles, composite_score, target_scores}
    """
    up = user_profile or {}

    # Gather top N per slot; skip slots with zero candidates (graceful degradation)
    slot_pools: Dict[str, List[Dict]] = {}
    filled_slots: List[str] = []
    for slot in required_slots:
        pool = layer_candidates.get(slot, [])[:max_per_slot]
        if pool:
            slot_pools[slot] = pool
            filled_slots.append(slot)
        else:
            logger.warning(f"[CROSS_PRODUCT] required slot '{slot}' has no candidates — gap signal emitted")

    if not filled_slots:
        return []

    outfit_cores: List[Dict] = []
    for combo in itertools.product(*[slot_pools[s] for s in filled_slots]):
        items = list(combo)
        outfit_score = score_outfit_against_targets(items, targets, up)
        outfit_cores.append({
            'items':         [i['item_id'] for i in items],
            'item_details':  items,
            'layer_roles':   {i['item_id']: i.get('layer_position', filled_slots[idx])
                              for idx, i in enumerate(items)},
            'composite_score': outfit_score['composite_score'],
            'target_scores':   outfit_score,
            '_filled_slots':   filled_slots,
            '_missing_slots':  [s for s in required_slots if s not in slot_pools],
        })

    outfit_cores.sort(key=lambda x: x['composite_score'], reverse=True)
    logger.debug(
        f"[CROSS_PRODUCT] {len(outfit_cores)} cores from "
        f"{[len(slot_pools[s]) for s in filled_slots]} pools × slots {filled_slots}"
    )
    return outfit_cores


def get_flex_candidates(
    user_id: str,
    target_slot: str,
    targets: Dict,
    reference_embedding: Optional[List] = None,
    user_profile: Optional[Dict] = None,
    outcome_item_scores: Optional[Dict[str, float]] = None,
    excluded_item_ids: Optional[List[str]] = None,
) -> List[Dict]:
    """
    Find items from adjacent layer positions that can flex into target_slot.

    Applied when a required slot has no candidates (gap recovery). Uses FLEX_RULES
    to identify which item types can substitute, then fetches them from their actual
    layer_position and applies the flex penalty to composite_score.

    Example: if 'mid' slot is empty and FLEX_RULES says 'base' items can flex into 'mid'
    with a 0.10 penalty, this returns base-layer items with score -= 0.10.

    Args:
        user_id:            User to search.
        target_slot:        The layer slot that needs filling (e.g. 'mid').
        targets:            Outfit targets for scoring.
        reference_embedding: Optional CLIP embedding for similarity search.
        user_profile:       User profile for personalised scoring.
        excluded_item_ids:  Items to exclude (e.g. gender-filtered items).

    Returns:
        List[Dict] of flex candidates with composite_score adjusted for penalty.
    """
    from services.clothing_taxonomy import FLEX_RULES, NO_FLEX

    # Identify source slots that have items which can flex into target_slot
    # FLEX_RULES: {item_type: [(target_position, penalty), ...]}
    # We need the reverse: given target_slot, which (source_slot, penalty) pairs exist?
    # Use a heuristic: the nearby slots per taxonomy order
    LAYER_ORDER = ['under', 'base', 'mid', 'outer']
    idx = LAYER_ORDER.index(target_slot) if target_slot in LAYER_ORDER else -1

    flex_sources: List[Tuple[str, float]] = []
    if idx > 0:
        flex_sources.append((LAYER_ORDER[idx - 1], 0.10))   # layer below can stretch up
    if idx >= 0 and idx < len(LAYER_ORDER) - 1:
        flex_sources.append((LAYER_ORDER[idx + 1], 0.10))   # layer above can stretch down

    flex_candidates: List[Dict] = []
    for source_slot, penalty in flex_sources:
        pool = get_candidates_for_layer(
            user_id=user_id,
            layer_position=source_slot,
            targets=targets,
            reference_embedding=reference_embedding,
            top_k=min(5 + len(excluded_item_ids or []), MAX_TOP_K),
            excluded_item_ids=excluded_item_ids,
            user_profile=user_profile,
            outcome_item_scores=outcome_item_scores,
        )
        for item in pool:
            # Skip NO_FLEX item types
            item_type = (item.get('semantic_data') or {}).get('base_type', '')
            if item_type in NO_FLEX:
                continue
            item = dict(item)  # copy to avoid mutating pool
            item['composite_score'] = round(item.get('composite_score', 0.5) - penalty, 4)
            item['_flex_from'] = source_slot
            item['_flex_penalty'] = penalty
            flex_candidates.append(item)

    flex_candidates.sort(key=lambda x: x.get('composite_score', 0.0), reverse=True)
    logger.debug(
        f"[FLEX] {len(flex_candidates)} flex candidates for slot '{target_slot}' "
        f"from sources {[s for s, _ in flex_sources]}"
    )
    return flex_candidates


# Slot → (human label, example items, suggested Mart search query)
_GAP_SLOT_META: Dict[str, Tuple[str, str, str]] = {
    'under':  ('Base Layer',       'undershirt, thermal, tank top',          'thermal undershirt long sleeve base layer'),
    'base':   ('Top',              't-shirt, shirt, blouse, henley',          't-shirt shirt casual top'),
    'mid':    ('Mid Layer',        'sweater, hoodie, cardigan',               'sweater cardigan hoodie'),
    'outer':  ('Outer Layer',      'jacket, coat, blazer',                    'jacket coat outer layer'),
    'bottom': ('Bottoms',          'pants, jeans, skirt, shorts',             'pants jeans casual bottoms'),
    'full':   ('Dress / Jumpsuit', 'dress or jumpsuit',                       'casual dress jumpsuit'),
    'feet':   ('Shoes',            'sneakers, boots, loafers',                'shoes sneakers casual footwear'),
    'accent': ('Accessory',        'bag, scarf, hat, belt',                   'accessories bag scarf'),
}


def build_gaps_detected(gap_slots: List[str], weather: str) -> List[Dict]:
    """
    Convert raw gap slot names into structured gap signals suitable for the API
    response and frontend display.

    Each entry includes:
    - slot:         layer_position key
    - label:        human-readable name ("Outer Layer")
    - examples:     comma-separated item examples
    - mart_query:   suggested Mart search string
    - weather:      weather tier that triggered this gap
    - message:      one-sentence display string for the frontend
    """
    result = []
    for slot in gap_slots:
        label, examples, mart_query = _GAP_SLOT_META.get(
            slot, (slot.title(), '', slot)
        )
        result.append({
            'slot':       slot,
            'label':      label,
            'examples':   examples,
            'mart_query': mart_query,
            'weather':    weather,
            'message':    (
                f"{'An' if label[0:1].lower() in 'aeiou' else 'A'} {label.lower()} "
                f"would complete this outfit for {weather} weather. Try: {examples}."
            ),
        })
    return result


# =============================================================================
# OUTFIT GENERATION
# =============================================================================

async def create_outfit(
    user_id: str,
    user_prompt: str,
    seed_items: Optional[List[str]] = None,
    anchor: Optional[Dict] = None,
    top_n_candidates: int = 3,
    reference_images: Optional[List[Dict]] = None,
    user_profile: Optional[Dict] = None,
    excluded_item_ids: Optional[List[str]] = None
) -> Dict:
    """
    Create a complete outfit based on user prompt and optional seed items.
    
    Uses a data-driven approach:
    1. Infer structured targets from user request (formality, vibes, palette, layers)
    2. Filter and retrieve items that match targets
    3. Score combinations deterministically against targets
    4. Use LLM only for final ranking refinement and explanations
    
    Args:
        user_id: User's UUID
        user_prompt: Natural language request (e.g., "date night outfit", "casual for rainy day")
        seed_items: Optional list of item IDs to build around
        anchor: Optional anchor constraint: {"type": "item"|"category", "item_id"|"category": str}
                - "item": lock specific item into outfit
                - "category": auto-select best item from category
        top_n_candidates: Number of candidate outfits to score with OpenAI
        reference_images: Optional reference images for style matching
        user_profile: Optional user preferences dict with style_preferences, color_preferences
        excluded_item_ids: Optional list of item IDs to exclude (for refinement/rejection)
        
    Returns:
        {
            'outfit_id': str,
            'items': [
                {'item_id': str, 'category': str, 'role': 'seed'/'suggested', ...},
                ...
            ],
            'score': float,
            'reasoning': str,
            'strengths': List[str],
            'improvements': List[str],
            'targets': {...},  # The inferred target spec
            'target_scores': {...},  # How well outfit matches targets
            'context': {...}
        }
    
    Use Cases:
        - "Create a date night outfit"
        - "Show me something casual for rainy weather"
        - "Build an outfit around my grey hoodie"
        - "Make me an outfit like this reference"
    """
    seed_items = seed_items or []
    import time
    start_time = time.time()
    
    # Input validation
    if not user_prompt or not isinstance(user_prompt, str):
        return {'error': 'user_prompt is required and must be a string'}
    
    if len(user_prompt) > 500:
        return {'error': 'user_prompt must be 500 characters or less'}
    
    # Initialize exclusion set
    # TODO: gender filtering only applied in bridge path (bridge.py:_get_excluded_ids_for_gender).
    # Add to main generation if shared item pools, Mart integration, or "try items you don't own" flows are introduced.
    excluded_ids = set(excluded_item_ids) if excluded_item_ids else set()
    if excluded_ids:
        logger.info(f"[USER:{user_id[:8]}] Excluding {len(excluded_ids)} items from generation")
    
    if not user_id or not isinstance(user_id, str):
        return {'error': 'user_id is required and must be a string'}

    # Minimum closet size check — lightweight COUNT query, no row fetching
    MIN_CLOSET_SIZE = 3
    active_count = count_active_items(user_id)
    if active_count < MIN_CLOSET_SIZE:
        return {
            'error': f'You need at least {MIN_CLOSET_SIZE} active items in your closet to generate outfits. You currently have {active_count}.',
            'success': False
        }

    logger.info(f"[USER:{user_id[:8]}] Creating outfit for: '{user_prompt}'")
    _create_outfit_perf_start = time.monotonic()

    # Initialize LLM client (cached singleton)
    llm_client = get_openai_client()
    
    # Step 1: Infer structured targets from user request
    # This replaces the old _extract_outfit_context with richer structured output
    context = {'user_id': user_id}  # 2.12: user_id in cache key for target inference
    if reference_images:
        # Extract visual context from reference first
        context['reference_images'] = [
            {'type': ref.get('type'), 'description': ref.get('description')}
            for ref in reference_images
        ]
    
    # Run target inference (LLM call) concurrently with user outfit history fetch
    with PerfTimer("target_inference", user_id=user_id):
        targets, user_outfits = await asyncio.gather(
            infer_outfit_targets(
                user_profile=user_profile or {},
                request_text=user_prompt,
                context=context,
                llm_client=llm_client,
            ),
            asyncio.to_thread(get_user_outfits, user_id, 20),
        )
    
    # Phase 2: Post-process targets using user's style dials
    if USE_STYLING_PROFILE and user_profile and user_profile.get('style_dials'):
        color_palette = user_profile.get('color_palette')
        targets = adjust_targets_with_dials(
            targets,
            user_profile['style_dials'],
            color_palette=color_palette
        )
        logger.info(
            f"[USER:{user_id[:8]}] [STYLING_PROFILE] Dial-adjusted targets: "
            f"formality={targets['target_formality']}, "
            f"vibes={targets['target_vibes']}, "
            f"palette={targets['target_palette']}"
        )
    
    # Fix: Explicit color requests shouldn't have taste-shifted formality.
    # "All-black outfit" is about color, not casualness — if taste dragged formality
    # below the neutral default (5), reset it. High-formality color requests
    # ("formal all-black") are preserved because we use max().
    _taste_was_active = bool(_build_taste_prior(user_profile or {}, user_prompt))
    if targets.get('explicit_color_requested') and _taste_was_active:
        _original_f = targets.get('target_formality', 5)
        if _original_f < 5:
            targets['target_formality'] = 5
            logger.info(
                f"[USER:{user_id[:8]}] Formality reset {_original_f} → 5 "
                f"(explicit color request — taste formality prior suppressed)"
            )

    # Merge user color preferences into target_palette when not an explicit color request.
    # The LLM infers palette from the prompt alone — if the user has stated color preferences
    # (via onboarding/profile), weave them into the palette so scoring rewards them.
    if (user_profile and not targets.get('explicit_color_requested', False)):
        _user_colors = (
            (user_profile.get('color_preferences') or {}).get('best_colors')
            or (user_profile.get('color_preferences') or {}).get('palette')
            or (user_profile.get('color_preferences') or {}).get('gravitates_toward')
            or []
        )
        if _user_colors:
            _llm_palette = targets.get('target_palette', [])
            # Interleave: keep LLM's primary color first, then alternate user/LLM colors
            _merged = []
            _seen = set()
            for _color_list in [_llm_palette[:2], _user_colors, _llm_palette[2:]]:
                for c in _color_list:
                    if not isinstance(c, str) or not c.strip():
                        continue
                    _cl = c.lower()
                    if _cl not in _seen:
                        _merged.append(c)
                        _seen.add(_cl)
            targets['target_palette'] = _merged[:6]  # Cap at 6 to avoid dilution

    logger.info(f"[USER:{user_id[:8]}] Targets: formality={targets['target_formality']}, "
               f"vibes={targets['target_vibes']}, palette={targets['target_palette']}")

    # Step 1.4: Load outcome-based item scoring adjustments (wore = boost, rejected = penalty)
    outcome_item_scores = {}
    try:
        outcome_item_scores = await asyncio.to_thread(
            _get_compat_db().get_item_outcome_scores,
            user_id, lookback_days=30, occasion=targets.get('occasion', '')
        )
        if outcome_item_scores:
            logger.info(f"[USER:{user_id[:8]}] Loaded outcome scores for {len(outcome_item_scores)} items")
    except Exception as e:
        logger.warning(f"[USER:{user_id[:8]}] Failed to load outcome scores: {e}")

    # Step 1.5: Auto-anchor determination (decides category only, no item selection yet)
    auto_anchor = False
    anchor_reason = None
    anchor_confidence = None
    anchor_source = None
    
    if anchor is None:
        # Automatically determine anchor using hybrid approach
        anchor_result = determine_anchor(user_prompt, targets, user_profile)
        if anchor_result:
            anchor = {
                "type": "category",
                "category": anchor_result["category"]
            }
            auto_anchor = True
            anchor_reason = anchor_result["reason"]
            anchor_confidence = anchor_result["confidence"]
            anchor_source = anchor_result["source"]
            logger.info(f"[USER:{user_id[:8]}] Auto-anchor: {anchor_result['category']} "
                       f"(source={anchor_source}, confidence={anchor_confidence:.2f})")
    
    # Step 2: Load FashionCLIP model (cached after first call)
    model, processor = await asyncio.to_thread(get_fashionclip_model)
    
    # Step 3: Get reference embedding for similarity search
    # Use target vibes/palette to generate text embedding if no seed items
    if seed_items:
        seed_item = await asyncio.to_thread(get_item_by_id, seed_items[0], False, True)
        if not seed_item:
            return {'error': 'Seed item not found'}
        reference_embedding = seed_item['image_embedding']
        logger.info(f"Using seed item embedding: {seed_item.get('category')}")
    else:
        # Generate embedding from target spec (richer than old context)
        # Add weather-specific terms for better item matching
        weather = targets.get('weather', 'Mild')
        weather_terms = {
            'Cold': 'warm layered jacket sweater coat',
            'Cool': 'layered jacket sweater',
            'Warm': 'lightweight breathable',
            'Hot': 'light breathable summer'
        }
        weather_modifier = weather_terms.get(weather, '')

        context_text = f"{weather_modifier} {' '.join(targets['target_vibes'])} {targets['occasion']} outfit"
        if targets['target_palette']:
            context_text += f" in {', '.join(targets['target_palette'][:2])} colors"
        reference_embedding = await asyncio.to_thread(generate_text_embedding, context_text, model, processor)
        if hasattr(reference_embedding, 'tolist'):
            reference_embedding = reference_embedding.tolist()
        logger.info(f"Generated embedding from targets: '{context_text}'")
    
    # Step 3.5: Anchor resolution (AFTER reference_embedding is available)
    # This locks specific items or categories before general retrieval
    locked_items = {}  # {category: [item_dict, ...] or item_dict}
    resolved_anchor_item_id = None
    resolved_anchor_category = None
    anchor_type = None  # Track the type of anchor selected (statement/base/identity)

    if anchor:
        if anchor.get("type") == "item":
            # HARD ANCHOR: Fetch and lock specific item
            anchor_item = get_item_by_id(anchor["item_id"])
            if anchor_item:
                # Classify the explicitly provided anchor (user_outfits pre-fetched above)
                anchor_type = classify_anchor_type(anchor_item, user_outfits)
                
                # Determine direction based on anchor type (fashion-informed default)
                anchor_direction = determine_anchor_direction(targets, user_profile, anchor_type)
                anchor_item['direction'] = anchor_direction
                anchor_item['anchor_type'] = anchor_type
                
                category = anchor_item["category"]
                locked_items[category] = anchor_item
                resolved_anchor_item_id = anchor_item["item_id"]
                resolved_anchor_category = category
                logger.info(f"[ANCHOR] Locked item {anchor['item_id'][:8]} in slot {category} (type: {anchor_type}, direction: {anchor_direction})")
            else:
                logger.warning(f"[ANCHOR] Item {anchor['item_id']} not found, falling back to normal generation")
        
        elif anchor.get("type") == "category":
            # SOFT ANCHOR: Retrieve candidates, pick best against targets
            anchor_category = anchor["category"]
            preferred_type = anchor.get("preferred_type")  # May be None, 'statement', or 'base'
            
            candidates = get_matching_items(
                user_id=user_id,
                target_embedding=reference_embedding,
                top_k=15,  # Fetch more to allow type filtering
                category=anchor_category
            )

            # Inject semantic candidates into anchor pool so anchor selection
            # sees semantically appropriate items (e.g., tank tops for gym),
            # not just visually similar ones from CLIP.
            anchor_target_vibes = targets.get('target_vibes', [])
            anchor_occasion = targets.get('occasion', '')
            anchor_target_formality = targets.get('target_formality', 5)
            anchor_preferred_styles = _get_preferred_styles_for_occasion(anchor_occasion)

            anchor_semantic = get_semantic_candidates(
                user_id=user_id,
                category=anchor_category,
                styles=anchor_preferred_styles,
                vibes=anchor_target_vibes,
                formality_min=max(1, anchor_target_formality - 2),
                formality_max=min(10, anchor_target_formality + 2),
                limit=20
            )

            # Merge: CLIP candidates keep their similarity, semantic-only get median
            clip_sims = sorted([c.get('similarity', 0) for c in candidates])
            anchor_median_sim = clip_sims[len(clip_sims) // 2] if clip_sims else 0.5
            seen_ids = {str(c.get('item_id', '')) for c in candidates}
            for item in candidates:
                item['_retrieval_source'] = 'clip'
            semantic_new = 0
            for item in anchor_semantic:
                if str(item.get('item_id', '')) not in seen_ids:
                    item['similarity'] = anchor_median_sim
                    item['_retrieval_source'] = 'semantic'
                    candidates.append(item)
                    seen_ids.add(str(item.get('item_id', '')))
                    semantic_new += 1

            logger.info(
                f"[ANCHOR-RETRIEVAL] {anchor_category}: {len(candidates) - semantic_new} clip + "
                f"{len(anchor_semantic)} semantic ({semantic_new} new) -> {len(candidates)} merged"
            )

            # Filter out excluded items from anchor candidates (e.g., wrong-gender items)
            if excluded_ids and candidates:
                pre_filter = len(candidates)
                candidates = [c for c in candidates if str(c.get('item_id', '')) not in excluded_ids]
                if len(candidates) < pre_filter:
                    logger.info(f"[ANCHOR] Filtered {pre_filter - len(candidates)} excluded items from anchor pool")

            if candidates:
                # user_outfits already pre-fetched concurrently with infer_outfit_targets()

                # Classify each candidate's anchor type
                for item in candidates:
                    item['anchor_type'] = classify_anchor_type(item, user_outfits)
                    target_score = score_item_against_targets(item, targets, user_profile)
                    item['anchor_score'] = target_score['composite_score']

                # Graph connectivity boost: items with more cross-layer partners
                # make better anchors — blend 10% connectivity into anchor_score.
                try:
                    from services.compatibility import get_anchor_connectivity
                    candidate_ids = [str(c['item_id']) for c in candidates]
                    connectivity = get_anchor_connectivity(candidate_ids, user_id, db)
                    if connectivity:
                        graph_w = 0.10
                        base_w = 1.0 - graph_w
                        for item in candidates:
                            cid = str(item['item_id'])
                            conn_score = connectivity.get(cid, item.get('anchor_score', 0.5))
                            item['anchor_score'] = (
                                base_w * item['anchor_score'] + graph_w * conn_score
                            )
                        logger.debug(
                            f"[ANCHOR] Graph connectivity boost applied to "
                            f"{len(connectivity)} / {len(candidates)} candidates"
                        )
                except Exception as _ge:
                    logger.debug(f"[ANCHOR] Graph boost skipped (non-blocking): {_ge}")

                # If we have a preferred type, prioritize it
                if preferred_type:
                    preferred_candidates = [c for c in candidates if c['anchor_type'] == preferred_type]
                    
                    if preferred_candidates:
                        logger.info(f"[ANCHOR] Found {len(preferred_candidates)} {preferred_type} items, prioritizing")
                        candidates = preferred_candidates + [c for c in candidates if c['anchor_type'] != preferred_type]
                
                # Before sorting — record original merged retrieval positions
                # NOTE: position is in the merged CLIP+semantic pool, not raw CLIP ranking.
                # Semantic-only candidates may appear at positions beyond the CLIP top_k.
                _original_positions = {c['item_id']: i for i, c in enumerate(candidates)}

                # Sort by score and pick best, applying anchor quality gate
                candidates.sort(key=lambda x: x.get('anchor_score', 0), reverse=True)

                # Anchor quality gate: reject candidates that conflict with occasion
                _target_formality = targets.get('target_formality', 5)
                _risk = targets.get('risk_tolerance', 0.5)
                best_item = None
                for _ac in candidates:
                    _ac_type = _ac.get('anchor_type', 'base')
                    _ac_formality = None
                    _ac_sem = _ac.get('semantic_data', {}) if isinstance(_ac.get('semantic_data'), dict) else {}
                    try:
                        _ac_formality = float(_ac_sem.get('formality')) if _ac_sem.get('formality') is not None else None
                    except (TypeError, ValueError):
                        pass

                    # Statement anchor + high formality target → reject
                    if _ac_type == 'statement' and _target_formality >= 8:
                        logger.info(f"[ANCHOR_GATE] Rejected statement anchor {_ac.get('item_id', '?')[:8]} "
                                    f"for high-formality target ({_target_formality})")
                        continue
                    # Base anchor + high risk tolerance → reject
                    if _ac_type == 'base' and _risk > 0.7:
                        logger.info(f"[ANCHOR_GATE] Rejected base anchor {_ac.get('item_id', '?')[:8]} "
                                    f"for high-risk request ({_risk})")
                        continue
                    # Formality distance check
                    if _ac_formality is not None and abs(_ac_formality - _target_formality) > 4:
                        logger.info(f"[ANCHOR_GATE] Rejected anchor {_ac.get('item_id', '?')[:8]}: "
                                    f"formality {_ac_formality} too far from target {_target_formality}")
                        continue
                    best_item = _ac
                    break

                # Fallback: if all candidates failed gate, use top candidate
                if best_item is None:
                    best_item = candidates[0]
                    logger.warning(f"[ANCHOR_GATE] All {len(candidates)} candidates failed gate, "
                                   f"using top as fallback")

                # Store the classified anchor type
                anchor_type = best_item.get('anchor_type', 'base')

                # Determine direction based on anchor type (fashion-informed default)
                anchor_direction = determine_anchor_direction(targets, user_profile, anchor_type)
                best_item['direction'] = anchor_direction

                # OPTIMIZATION: Reuse this candidate list to avoid duplicate retrieval
                # Include best item + next best alternates for robustness
                locked_items[anchor_category] = candidates[:3]  # Top 3 candidates
                resolved_anchor_item_id = best_item["item_id"]
                resolved_anchor_category = anchor_category

                _orig_pos = _original_positions.get(best_item['item_id'], -1)
                _retrieval_source = best_item.get('_retrieval_source', 'unknown')
                logger.info(
                    f"[ANCHOR] Soft anchor selected {best_item['item_id'][:8]} "
                    f"from {anchor_category} (type: {anchor_type}, direction: {anchor_direction}, "
                    f"score: {best_item.get('anchor_score', 0):.2f}, "
                    f"orig_pos={_orig_pos}/{len(candidates)}, source={_retrieval_source})"
                )
            else:
                logger.warning(f"[ANCHOR] No items found in category {anchor_category}, falling back")
                anchor_type = None
    
    # Step 4: Get candidate items per LAYER SLOT based on WEATHER_LAYER_RULES
    # -----------------------------------------------------------------------
    # Instead of fetching flat category buckets (top/pants/shoes), we now fetch
    # per-slot from the layer_position index so every retrieval call is
    # semantically meaningful: "find me a BASE layer", "find me an OUTER layer" etc.
    #
    # Slot → category mapping (for backward compat later when building outfits)
    # under/base/mid/outer → top  | bottom → pants | feet → shoes | accent → accessories

    from services.clothing_taxonomy import WEATHER_LAYER_RULES as _WLR_STEP4

    _weather = targets.get('weather', 'Mild')
    _rules = targets.get('weather_layer_rules', _WLR_STEP4.get(_weather, _WLR_STEP4['Mild']))

    _required_slots  = list(_rules.get('required', []))
    _suggested_slots = list(_rules.get('suggested', []))
    _optional_slots  = list(_rules.get('optional', []))
    _pick_one_slots  = list(_rules.get('pick_one', []))
    _excluded_slots  = set(_rules.get('excluded', []))

    # user_outfits already pre-fetched concurrently with infer_outfit_targets() above

    # SMALL WARDROBE GUARD: disable lookback for wardrobes under 10 items
    # With few items, recency penalties over-constrain and produce "no outfits found"
    SMALL_WARDROBE_THRESHOLD = 10
    _use_variability = USE_OUTFIT_VARIABILITY and active_count >= SMALL_WARDROBE_THRESHOLD
    if not _use_variability and USE_OUTFIT_VARIABILITY:
        logger.info(f"[VARIABILITY] Small wardrobe ({active_count} items) — lookback disabled")

    # VARIABILITY: Build set of item IDs from recent outfits for recency penalty
    recent_outfit_item_ids: set = set()
    if _use_variability and user_outfits:
        cutoff = datetime.now() - timedelta(days=VARIABILITY_LOOKBACK_DAYS)
        for _outfit in user_outfits:
            _created_at = _outfit.get('created_at')
            if not _created_at:
                continue
            if isinstance(_created_at, str):
                try:
                    _created_at = datetime.fromisoformat(_created_at.replace('Z', '+00:00'))
                except (ValueError, TypeError):
                    continue
            if hasattr(_created_at, 'replace'):
                _created_at = _created_at.replace(tzinfo=None)
            if _created_at >= cutoff:
                for _item_id in _outfit.get('item_ids', []):
                    if _item_id:
                        recent_outfit_item_ids.add(str(_item_id))
        if recent_outfit_item_ids:
            logger.info(
                f"[VARIABILITY] Found {len(recent_outfit_item_ids)} items "
                f"from outfits in last {VARIABILITY_LOOKBACK_DAYS} days"
            )

    # All slots we need to fill (required + suggested + optional + pick_one, minus excluded)
    _all_active_slots = (
        set(_required_slots) | set(_suggested_slots) |
        set(_optional_slots) | set(_pick_one_slots)
    ) - _excluded_slots

    # Start with locked items from anchor pre-resolved above
    # Keys in locked_items are CATEGORIES ('top', 'pants', 'shoes'), not layer slots.
    # Convert them so resolve_anchor_with_layers can match by layer_position.
    layer_candidates: Dict[str, List[Dict]] = {}

    # For each locked (anchor) item, grab its actual layer_position from the item dict
    _locked_layer_slots: set = set()
    for _cat, _locked in locked_items.items():
        _locked_list = _locked if isinstance(_locked, list) else [_locked]
        for _lk_item in _locked_list:
            _lk_slot = _lk_item.get('layer_position') or (
                'outer' if _cat == 'outerwear' else
                'bottom' if _cat in ('pants', 'skirt', 'shorts') else
                'feet'   if _cat == 'shoes' else
                'base'
            )
            layer_candidates.setdefault(_lk_slot, [])
            if _lk_item not in layer_candidates[_lk_slot]:
                layer_candidates[_lk_slot].append(_lk_item)
            _locked_layer_slots.add(_lk_slot)

    # If we have an anchor item, lock it using resolve_anchor_with_layers.
    # Use the resolved item dict (from locked_items), NOT the raw anchor spec dict.
    _resolved_anchor_item = None
    if anchor and 'item_id' in anchor and resolved_anchor_item_id:
        # Find the full item dict that was placed into locked_items earlier
        for _cat, _locked in locked_items.items():
            _locked_list = _locked if isinstance(_locked, list) else [_locked]
            for _lk in _locked_list:
                if str(_lk.get('item_id')) == str(resolved_anchor_item_id):
                    _resolved_anchor_item = _lk
                    break
            if _resolved_anchor_item:
                break

    if _resolved_anchor_item:
        layer_candidates, _rules = resolve_anchor_with_layers(_resolved_anchor_item, layer_candidates, _rules)
        # Update slot lists to reflect anchor removal
        _required_slots  = list(_rules.get('required', []))
        _suggested_slots = list(_rules.get('suggested', []))
        _optional_slots  = list(_rules.get('optional', []))
        _pick_one_slots  = list(_rules.get('pick_one', []))
        _locked_layer_slots.add(_rules.get('_anchor_slot', 'base'))

    # Fetch candidates for each active slot we don't already have locked
    _slots_to_fetch = _all_active_slots - _locked_layer_slots

    # Include 'full' in parallel fetch if not already locked (dresses/jumpsuits)
    if 'full' not in _locked_layer_slots and 'full' not in layer_candidates:
        _slots_to_fetch.add('full')

    # --- Breadth fixes: excluded categories, layering, preferred categories ---
    _raw_exc = targets.get('excluded_categories', [])
    _excluded_categories = {c.lower().replace('_', ' ') for c in _raw_exc} if isinstance(_raw_exc, list) else set()
    _layering_requested = bool(targets.get('layering_requested', False))
    _raw_pref = targets.get('preferred_categories', [])
    _preferred_categories = {c.lower() for c in _raw_pref} if isinstance(_raw_pref, list) else set()

    # Layering: promote mid to suggested if user explicitly asks for layers
    if _layering_requested and 'mid' not in _required_slots and 'mid' not in _suggested_slots:
        _suggested_slots.append('mid')
        logger.info("[LAYERING] Promoted 'mid' to suggested slots (user requested layers)")

    _anchor_for_scoring = _resolved_anchor_item or anchor
    anchor_direction = _anchor_for_scoring.get('direction', 'elevated') if anchor else 'elevated'
    anchor_boldness  = calculate_item_boldness(_anchor_for_scoring) if _resolved_anchor_item else None

    def _fetch_and_score_slot(_slot):
        """Fetch + score candidates for a single layer slot (thread-safe).

        Thread safety: each call gets its own `pool` list from get_candidates_for_layer.
        Mutations (anchor_type, boldness keys) only touch items within that local pool.
        Closed-over variables (targets, user_outfits, etc.) are read-only.
        """
        pool = get_candidates_for_layer(
            user_id=user_id,
            layer_position=_slot,
            targets=targets,
            reference_embedding=reference_embedding,
            top_k=min(10 + len(excluded_item_ids or []), MAX_TOP_K),
            excluded_item_ids=excluded_item_ids,
            user_profile=user_profile,
            outcome_item_scores=outcome_item_scores,
        )

        # Excluded category filter (Fix 1: "no pants" → remove pants from bottom slot)
        # Unlike dislike filtering, category exclusions are HARD — user explicitly said "no pants"
        # so we remove ALL matching items even if it empties the slot (full-body track can take over)
        if _excluded_categories and pool:
            _pre = len(pool)
            _cat_filtered = [
                c for c in pool
                if (c.get('category') or '').lower() not in _excluded_categories
                and ((c.get('semantic_data') or {}).get('base_type') or '').lower() not in _excluded_categories
            ]
            pool = _cat_filtered  # Hard filter — may empty the slot
            if len(pool) < _pre:
                logger.info(f"[LAYER:{_slot}] Category exclusion: {_pre} → {len(pool)}")

        # Preferred category boost (Fix 5: feminine/masc retrieval)
        # Use a temporary sort key to avoid permanently mutating composite_score,
        # which would inflate scores for items shared across slot pools via flex.
        if _preferred_categories and pool:
            for _item in pool:
                _cat = (_item.get('category') or '').lower()
                _bt = ((_item.get('semantic_data') or {}).get('base_type') or '').lower()
                if _cat in _preferred_categories or _bt in _preferred_categories:
                    _item['_pref_boost'] = round(
                        min(1.0, _item.get('composite_score', 0.5) * 1.15), 4
                    )
                else:
                    _item['_pref_boost'] = _item.get('composite_score', 0.5)
            pool.sort(key=lambda x: x.get('_pref_boost', x.get('composite_score', 0.0)), reverse=True)

        # Annotate with anchor-type / boldness for direction-based filtering
        for _item in pool:
            _item['anchor_type'] = classify_anchor_type(_item, user_outfits)
            _item['dimensional_boldness'] = calculate_item_boldness(_item)
            _item['boldness'] = get_overall_boldness(_item['dimensional_boldness'])

        # Direction-based filtering (reuse existing anchor direction logic)
        if anchor_type and anchor_direction == 'safe':
            pool = [i for i in pool if i['boldness'] <= 0.3] or pool
        elif anchor_type and anchor_direction == 'elevated' and anchor_boldness:
            anchor_bold_dims = {d for d, s in anchor_boldness.items() if s > 0.6}
            base_pool = [i for i in pool if i['anchor_type'] == 'base']
            elev_pool  = [i for i in pool
                          if {d for d, s in i['dimensional_boldness'].items() if s > 0.6}
                          and not ({d for d, s in i['dimensional_boldness'].items() if s > 0.6} & anchor_bold_dims)]
            pool = (base_pool + elev_pool[:3]) if (base_pool and elev_pool) else (base_pool or pool)
        elif anchor_type and anchor_direction == 'experimental' and anchor_boldness:
            for _item in pool:
                _item['tension_score'] = calculate_tension_score(anchor_boldness, _item['dimensional_boldness'])
                _item['composite_score'] = round(_item.get('composite_score', 0.5) + 0.25 * _item['tension_score'], 4)
            pool.sort(key=lambda x: x.get('composite_score', 0.0), reverse=True)

        # Formality hard gate: at formality >= 7, exclude athletic subcategory
        # from feet/outer slots. Athletic shoes at a wedding or interview is wrong.
        _target_formality = targets.get('target_formality', 5)
        if _target_formality >= 7 and _slot in ('feet', 'outer'):
            _athletic_styles = {'athletic', 'athleisure'}
            _formal_filtered = [
                i for i in pool
                if i.get('subcategory', '') not in ('athletic',)
                and not (
                    # style can be a string or list depending on ingestion path
                    _athletic_styles & set(i['style']) if isinstance(i.get('style'), list)
                    else i.get('style', '') in _athletic_styles
                )
            ]
            if _formal_filtered:  # Soft gate: keep full pool if no alternatives
                pool = _formal_filtered

        # Variability: apply recency penalty with adaptive half-life
        if _use_variability and recent_outfit_item_ids:
            _adaptive_hl = compute_adaptive_half_life(user_outfits)
            for _item in pool:
                _penalty = calculate_item_recency_penalty(
                    _item.get('item_id', ''),
                    user_outfits,
                    half_life_days=_adaptive_hl,
                    max_penalty=0.15,
                )
                if _penalty > 0:
                    _item['composite_score'] = round(_item.get('composite_score', 0.5) - _penalty, 4)
                    _item['_recency_penalty'] = _penalty
            pool.sort(key=lambda x: x.get('composite_score', 0.0), reverse=True)

        # Weather-appropriate accessory filtering
        if _slot == 'accent':
            _preferred_subs = _rules.get('accent_preferred_subcategories', [])
            if _preferred_subs:
                _preferred = [c for c in pool if c.get('subcategory') in _preferred_subs]
                if _preferred:  # Soft filter: keep full pool as fallback
                    pool = _preferred

            # Fix 6: Cap formality ceiling — caps/beanies are inappropriate at f>=5
            _target_f = targets.get('target_formality', 5)
            if _target_f >= 5:
                _cap_keywords = {'cap', 'baseball', 'beanie', 'bucket hat', 'snapback'}
                _no_caps = [
                    c for c in pool
                    if not any(
                        kw in ((c.get('semantic_data') or {}).get('base_type') or '').lower()
                        or kw in (c.get('item_type') or '').lower()
                        for kw in _cap_keywords
                    )
                ]
                if _no_caps:
                    pool = _no_caps

            # Fix 7: Jewelry injection — ensure jewelry gets into the accent pool
            # at formal occasions even when CLIP retrieval doesn't surface it
            if _target_f >= 5:
                _jewelry_kw = {'necklace', 'earring', 'earrings', 'bracelet', 'ring', 'pendant', 'chain', 'hoop', 'stud'}
                _has_jewelry = any(
                    any(kw in ((c.get('semantic_data') or {}).get('base_type') or '').lower() for kw in _jewelry_kw)
                    for c in pool
                )
                if not _has_jewelry:
                    # Fetch jewelry from the full accent retrieval with a targeted query
                    try:
                        from methods.retrieval import get_closet_items
                        _all_accent = get_closet_items(user_id, category='accessories')
                        _jewelry = [
                            i for i in _all_accent
                            if any(kw in ((i.get('semantic_data') or {}).get('base_type') or i.get('item_type') or '').lower()
                                   for kw in _jewelry_kw)
                        ]
                        if _jewelry:
                            # Score and inject the best jewelry item
                            for j in _jewelry:
                                j['target_score'] = score_item_against_targets(j, targets, user_profile or {})
                                j['composite_score'] = j['target_score']['composite_score']
                            _best_j = max(_jewelry, key=lambda x: x.get('composite_score', 0))
                            pool.append(_best_j)
                            logger.info(f"[ACCENT] Injected jewelry: {_best_j.get('item_type', '?')} (score={_best_j['composite_score']:.2f})")
                    except Exception as e:
                        logger.debug(f"[ACCENT] Jewelry injection failed (non-blocking): {e}")

        # Gap recovery: if pool empty, try flex candidates from adjacent slots
        if not pool:
            logger.warning(f"[GAP] No candidates for slot '{_slot}' — trying flex recovery")
            pool = get_flex_candidates(user_id, _slot, targets, reference_embedding, user_profile, outcome_item_scores=outcome_item_scores, excluded_item_ids=excluded_item_ids)
            if not pool:
                logger.warning(f"[GAP] Slot '{_slot}' unresolvable — outfit may be missing this layer")

        # 4A-lite: Ensure top-3 candidates have color + type diversity.
        # Without this, the cross-product tries 3 variations of the same item
        # (e.g., 3 khaki jeans) producing near-identical outfits.
        if _slot != 'accent' and len(pool) > 3:
            _diverse = [pool[0]]  # Best candidate always included
            _seen_colors = {((pool[0].get('semantic_data') or {}).get('color') or '').lower()}
            _seen_types = {((pool[0].get('semantic_data') or {}).get('base_type') or '').lower()}

            for _c in pool[1:]:
                if len(_diverse) >= 3:
                    break
                _c_color = ((_c.get('semantic_data') or {}).get('color') or '').lower()
                _c_type = ((_c.get('semantic_data') or {}).get('base_type') or '').lower()
                # For feet slot: require different base_type (not just color)
                # For other slots: require different color
                if _slot == 'feet':
                    if _c_type not in _seen_types:
                        _diverse.append(_c)
                        _seen_types.add(_c_type)
                        _seen_colors.add(_c_color)
                else:
                    if _c_color not in _seen_colors:
                        _diverse.append(_c)
                        _seen_colors.add(_c_color)
                        _seen_types.add(_c_type)

            # Backfill if not enough diverse candidates
            for _c in pool[1:]:
                if len(_diverse) >= 3:
                    break
                if _c not in _diverse:
                    _diverse.append(_c)

            pool = _diverse + [c for c in pool if c not in _diverse]

        # Variability sampling: top-7 weighted sample → keep 3
        # Accent is exempt — stochastic sampling can randomly drop the only above-floor
        # candidate, causing accessory misses. Deterministic top-3 is correct here since
        # there's no meaningful "variety" benefit from randomly excluding a good accessory.
        if _slot == 'accent':
            result = pool[:3]
        elif _use_variability and len(pool) > 3:
            result = weighted_sample(pool[:7], k=3, score_key='composite_score')
        else:
            result = pool[:3]

        return _slot, result

    # Fetch all slots concurrently (each makes 2 independent DB round-trips)
    _slot_sem = asyncio.Semaphore(_SLOT_FETCH_CONCURRENCY)

    async def _fetch_slot_bounded(s):
        async with _slot_sem:
            return await asyncio.to_thread(_fetch_and_score_slot, s)

    with PerfTimer("layer_retrieval", user_id=user_id, slots=len(_slots_to_fetch)):
        _slot_results = await asyncio.gather(
            *[_fetch_slot_bounded(s) for s in sorted(_slots_to_fetch)],
            return_exceptions=True,
        )
        for _res in _slot_results:
            if isinstance(_res, Exception):
                logger.error(f"[SLOT_FETCH] Slot fetch failed: {_res}")
                continue
            _slot, _candidates = _res
            layer_candidates[_slot] = _candidates
            if _candidates:
                logger.info(
                    f"[LAYER:{_slot}] {len(_candidates)} candidates "
                    f"(top score: {_candidates[0].get('composite_score', 0):.3f})"
                )

    # Handle pick_one slots — select the single best slot, discard others
    if _pick_one_slots:
        _winner = resolve_pick_one(_pick_one_slots, layer_candidates, targets)
        if _winner:
            for _losers in _pick_one_slots:
                if _losers != _winner:
                    layer_candidates.pop(_losers, None)
            # Move winner into required so cross_product includes it
            if _winner not in _required_slots:
                _required_slots.append(_winner)
        else:
            # No winner — promote first pick_one slot so it gap-signals
            _fallback = _pick_one_slots[0]
            if _fallback not in _required_slots:
                _required_slots.append(_fallback)
            logger.warning(
                f"[PICK_ONE] No winner from {_pick_one_slots} — "
                f"promoted '{_fallback}' to required for gap signalling"
            )
        logger.info(f"[PICK_ONE] winner={_winner!r} from {_pick_one_slots}")

    # Emit gap signals for required slots that have no candidates
    _gap_slots = [s for s in _required_slots if not layer_candidates.get(s)]
    if _gap_slots:
        logger.warning(
            f"[GAP_SIGNAL] Required layer slots with no candidates: {_gap_slots}. "
            f"Consider adding {', '.join(_gap_slots)} items to your closet."
        )

    # Full-body probe: now included in the parallel slot batch above (added to
    # _slots_to_fetch before the asyncio.gather block). No sequential fetch needed.

    # Step 5: 2-Phase layer-aware composition
    # -----------------------------------------------------------------------
    # Phase 1: cross-product of required slots  → scored outfit cores, keep top 10
    # Phase 2: greedy attach suggested/optional  → final scored outfits

    # Determine what's "required" to combine (includes feet/shoes as required)
    _all_required_for_cross = _required_slots[:]  # already excludes anchor slot (updated earlier)

    # CPU-heavy: 100-150 scoring calls — offload to thread
    def _compose_candidates():
        # Cross product required slots → outfit cores
        import time as _comp_time
        _comp_start = _comp_time.time()
        _composition_perf_start = time.monotonic()
    
        outfit_cores = cross_product_required(
            required_slots=_all_required_for_cross,
            layer_candidates=layer_candidates,
            targets=targets,
            user_profile=user_profile,
            max_per_slot=3,
        )
        _xprod_elapsed = _comp_time.time() - _comp_start
    
        # Fallback: if no cores (all required slots empty / user closet very sparse)
        # build a degenerate core from whatever slots we have
        if not outfit_cores and layer_candidates:
            _any_slot = next(iter(layer_candidates))
            _pool = layer_candidates[_any_slot]
            if _pool:
                outfit_cores = [{
                    'items':         [_pool[0]['item_id']],
                    'item_details':  [_pool[0]],
                    'layer_roles':   {_pool[0]['item_id']: _any_slot},
                    'composite_score': _pool[0].get('composite_score', 0.5),
                    'target_scores':  {},
                    '_filled_slots':  [_any_slot],
                    '_missing_slots': [s for s in _all_required_for_cross if s != _any_slot],
                }]
    
        # Keep top 10 cores for Phase 2
        top_cores = outfit_cores[:10]
    
        # Phase 2: greedy attach suggested + optional slots to each core
        _attach_slots = [s for s in (_suggested_slots + _optional_slots)
                         if s not in _locked_layer_slots
                         and layer_candidates.get(s)
                         and s not in _all_required_for_cross]
        _suggested_slots_set = set(_suggested_slots)
    
        candidate_outfits: List[Dict] = []
        for core in top_cores:
            current_items = list(core['item_details'])
            current_layer_roles = dict(core.get('layer_roles', {}))
            current_score = core['composite_score']
    
            # Track which layer_positions are already occupied (to block flex duplicates)
            _occupied_positions: set = {
                item.get('layer_position') for item in current_items
                if item.get('layer_position')
            }
    
            for _slot in _attach_slots:
                # Accent uses absolute-floor inclusion, not delta improvement.
                # The floor gates entry; the dip tolerance gates harm. Both must pass.
                # Accent slot bypassed here via absolute-floor logic — do not double-process
                # with the generic delta path below.
                if _slot == 'accent' and 'accent' not in _occupied_positions:
                    slot_pool = layer_candidates.get(_slot, [])
                    if slot_pool:
                        _best_accent = max(slot_pool, key=lambda x: x.get('composite_score', 0))
                        _accent_comp = _best_accent.get('composite_score', 0)
                        logger.info(
                            f"[ACCENT] Pool: {len(slot_pool)} candidates, "
                            f"best={_accent_comp:.3f} (floor={ACCENT_INCLUSION_FLOOR}), "
                            f"item={str(_best_accent.get('item_id', '?'))[:8]} "
                            f"cat={_best_accent.get('category')}/{_best_accent.get('subcategory')} "
                            f"color={_best_accent.get('color')}"
                        )
                        if _accent_comp >= ACCENT_INCLUSION_FLOOR:
                            trial = current_items + [_best_accent]
                            trial_result = score_outfit_against_targets(trial, targets, user_profile)
                            _dip = current_score - trial_result['composite_score']
                            if trial_result['composite_score'] >= current_score - ACCENT_DIP_TOLERANCE:
                                current_items.append(_best_accent)
                                current_layer_roles[_best_accent['item_id']] = 'accent'
                                current_score = trial_result['composite_score']
                                _occupied_positions.add('accent')
                                logger.info(f"[ACCENT] ATTACHED: dip={_dip:.3f} (tolerance={ACCENT_DIP_TOLERANCE})")
                            else:
                                logger.info(f"[ACCENT] REJECTED: dip={_dip:.3f} exceeds tolerance={ACCENT_DIP_TOLERANCE}")
                        else:
                            logger.info(f"[ACCENT] SKIPPED: best score {_accent_comp:.3f} below floor {ACCENT_INCLUSION_FLOOR}")
                    else:
                        logger.info(f"[ACCENT] No accent candidates in pool")
                    continue
    
                # Suggested slots use lower delta (0.01) — weather rules already determined
                # these are appropriate. Optional slots keep the standard 0.03 bar.
                _delta = 0.01 if _slot in _suggested_slots_set else PHASE2_ATTACH_MIN_DELTA
    
                slot_pool = layer_candidates.get(_slot, [])
                best_addon: Optional[Dict] = None
                # Use category-specific delta threshold (accessories need higher bar)
                slot_delta = PHASE2_CATEGORY_DELTAS.get(_slot, _delta)
                best_addon_score: float = current_score + slot_delta
                for _addon in slot_pool:
                    # Skip if this item's actual layer_position is already in the outfit
                    # (can happen when flex recovery returns items from an adjacent slot)
                    _addon_pos = _addon.get('layer_position') or _addon.get('_flex_from')
                    if _addon_pos and _addon_pos in _occupied_positions:
                        continue
                    trial = current_items + [_addon]
                    trial_score = score_outfit_against_targets(trial, targets, user_profile)
                    if trial_score['composite_score'] > best_addon_score:
                        best_addon = _addon
                        best_addon_score = trial_score['composite_score']
                if best_addon:
                    current_items.append(best_addon)
                    current_layer_roles[best_addon['item_id']] = _slot
                    current_score = best_addon_score
                    _addon_pos = best_addon.get('layer_position') or best_addon.get('_flex_from')
                    if _addon_pos:
                        _occupied_positions.add(_addon_pos)
    
            # Final outfit: re-score complete set
            final_score = score_outfit_against_targets(current_items, targets, user_profile)
            candidate_outfits.append({
                'items':         [i['item_id'] for i in current_items],
                'item_details':  current_items,
                'layer_roles':   current_layer_roles,
                'target_scores': final_score,
                'composite_score': final_score['composite_score'],
                'tones': '+'.join(
                    (i.get('semantic_data') or {}).get('tone', 'neutral')
                    for i in current_items
                ),
                '_gap_slots': _gap_slots,
            })
    
        _total_comp_elapsed = _comp_time.time() - _comp_start
        _greedy_elapsed = _total_comp_elapsed - _xprod_elapsed
        logger.info(
            f"[COMPOSITION] cross_product={len(outfit_cores)} cores in {_xprod_elapsed:.3f}s "
            f"greedy+gate={_greedy_elapsed:.3f}s total={_total_comp_elapsed:.3f}s "
            f"slots={len(_all_required_for_cross)} max_per_slot=3"
        )
    
        # --- Full-body (dress/jumpsuit) composition track ---
        # Builds outfits independently of the separates track and merges into
        # candidate_outfits so they compete on the same composite_score axis.
        if layer_candidates.get('full'):
            # Tights probe: only for Cool/Cold weather
            _tights_pool: List[Dict] = []
            if _weather in ('Cool', 'Cold') and layer_candidates.get('bottom'):
                _tights_pool = [
                    i for i in layer_candidates['bottom']
                    if (i.get('semantic_data') or {}).get('base_type', '')
                    in ('tights', 'stockings', 'leggings')
                ]
    
            # 3C: Cross-product dress with top-2 outer × top-2 feet for competitive coverage.
            # With 3 dresses × 2 outers × 2 feet = 12 candidates (vs. old 3).
            _top_outers = sorted(
                layer_candidates.get('outer', []),
                key=lambda x: x.get('composite_score', 0), reverse=True
            )[:2] if layer_candidates.get('outer') else [None]
            _top_feet = sorted(
                layer_candidates.get('feet', []),
                key=lambda x: x.get('composite_score', 0), reverse=True
            )[:2] if layer_candidates.get('feet') else [None]
            _best_accent = None
            if layer_candidates.get('accent'):
                _acc_sorted = sorted(
                    layer_candidates['accent'],
                    key=lambda x: x.get('composite_score', 0), reverse=True
                )
                if _acc_sorted and _acc_sorted[0].get('composite_score', 0) >= ACCENT_INCLUSION_FLOOR:
                    _best_accent = _acc_sorted[0]
    
            for _dress in layer_candidates['full']:
                for _outer in _top_outers:
                    for _feet in _top_feet:
                        _dress_items: List[Dict] = [_dress]
                        _dress_roles: Dict[str, str] = {_dress['item_id']: 'full'}
    
                        if _outer is not None:
                            _dress_items.append(_outer)
                            _dress_roles[_outer['item_id']] = 'outer'
    
                        # bottom_under: tights/leggings in cool/cold weather
                        if _tights_pool:
                            _dress_items.append(_tights_pool[0])
                            _dress_roles[_tights_pool[0]['item_id']] = 'bottom_under'
    
                        if _feet is not None:
                            _dress_items.append(_feet)
                            _dress_roles[_feet['item_id']] = 'feet'
    
                        # accent: absolute-floor inclusion
                        if _best_accent:
                            _score_with = score_outfit_against_targets(
                                _dress_items + [_best_accent], targets, user_profile
                            )
                            _score_without = score_outfit_against_targets(_dress_items, targets, user_profile)
                            if _score_with['composite_score'] >= _score_without['composite_score'] - ACCENT_DIP_TOLERANCE:
                                _dress_items.append(_best_accent)
                                _dress_roles[_best_accent['item_id']] = 'accent'
    
                        _dress_final = score_outfit_against_targets(_dress_items, targets, user_profile)
                        candidate_outfits.append({
                            'items':           [i['item_id'] for i in _dress_items],
                            'item_details':    _dress_items,
                            'layer_roles':     _dress_roles,
                            'target_scores':   _dress_final,
                            'composite_score': _dress_final['composite_score'],
                            'tones': '+'.join(
                                (i.get('semantic_data') or {}).get('tone', 'neutral')
                                for i in _dress_items
                            ),
                            '_gap_slots':      _gap_slots,
                            '_outfit_track':   'full',
                        })
            logger.info(
                f"[LAYER:full] Added {len(layer_candidates['full'])} dress outfit(s) "
                f"to candidate pool"
            )
    
        perf_logger.info(json.dumps({
            "op": "composition", "user": user_id[:8],
            "ms": round((time.monotonic() - _composition_perf_start) * 1000, 1),
        }))
    
        logger.info(
            f"[USER:{user_id[:8]}] {len(candidate_outfits)} layered outfit candidates "
            f"(weather={_weather}, required={_required_slots}, suggested={_suggested_slots}, "
            f"gaps={_gap_slots})"
        )
        return candidate_outfits

    candidate_outfits = await asyncio.to_thread(_compose_candidates)

    if not candidate_outfits:
        logger.warning("No compatible outfit combinations found")
        return {
            'error': 'No compatible outfit combinations found',
            'targets': targets,
            'gap_slots': _gap_slots,
        }

    # Quality log: dress vs separates track split
    _sep_count = sum(1 for c in candidate_outfits if c.get('_outfit_track') != 'full')
    _full_count = sum(1 for c in candidate_outfits if c.get('_outfit_track') == 'full')
    quality_logger.info(json.dumps({
        "metric": "track_split",
        "user": user_id[:8],
        "separates": _sep_count,
        "full": _full_count,
        "total": len(candidate_outfits),
    }))

    # Sort by composite score and take top N
    candidate_outfits.sort(key=lambda x: x['composite_score'], reverse=True)

    # Phase 2 shoe add-on (backward-compat with scorecard path below)
    # feet slot already handled in layer candidates above — no additional shoe loop needed

    # Step 5.5: Pre-filter with scorecard (OPTIONAL - gated by feature flag)
    # Build anchor_item_ids set for recency exemption
    anchor_item_ids = {resolved_anchor_item_id} if resolved_anchor_item_id else set()

    if USE_SCORECARD_GENERATION:
        logger.warning(f"[SCORECARD] Pre-filtering {len(candidate_outfits)} candidates...")
        # Relax scorecard thresholds for small wardrobes
        _sc_kwargs = {}
        if active_count < SMALL_WARDROBE_THRESHOLD:
            _sc_kwargs = {'min_gate_cap': 2.5, 'max_penalty': 5.0}

        with PerfTimer("scorecard_filter", user_id=user_id, candidates=len(candidate_outfits)):
            filtered_candidates = filter_candidates_with_scorecard(
                candidate_outfits,
                targets,
                recent_outfit_item_ids=recent_outfit_item_ids if _use_variability else None,
                anchor_item_ids=anchor_item_ids if _use_variability else None,
                **_sc_kwargs,
            )
        
        # Fallback if filter too aggressive
        if len(filtered_candidates) < 3:
            logger.warning(f"[SCORECARD] Filter too aggressive ({len(filtered_candidates)} remaining), using top by embedding")
            top_candidates = candidate_outfits[:top_n_candidates]
        else:
            logger.warning(f"[SCORECARD] Filtered to {len(filtered_candidates)} candidates")
            top_candidates = filtered_candidates[:top_n_candidates]

        # Quality log: scorecard filter rate
        _filter_fallback = len(filtered_candidates) < 3
        _effective_post = len(candidate_outfits) if _filter_fallback else len(filtered_candidates)
        quality_logger.info(json.dumps({
            "metric": "scorecard_filter",
            "user": user_id[:8],
            "pre_filter": len(candidate_outfits),
            "post_filter": len(filtered_candidates),
            "effective_post": _effective_post,
            "filter_rate": round(1 - len(filtered_candidates) / len(candidate_outfits), 2) if candidate_outfits else 0,
            "fallback": _filter_fallback,
            "small_wardrobe": active_count < SMALL_WARDROBE_THRESHOLD,
        }))
    else:
        logger.warning(f"[SCORECARD] DISABLED - skipping pre-filter")
        top_candidates = candidate_outfits[:top_n_candidates]
    
    # Step 5.5: Hard exclusion gates (pre-LLM) — uses module-level _hard_exclude()
    _pre_llm_count = len(top_candidates)
    _filtered_for_llm = []
    for _outfit in top_candidates:
        _reason = _hard_exclude(_outfit, targets)
        if _reason:
            logger.info(f"[HARD_EXCLUDE] {_reason}")
        else:
            _filtered_for_llm.append(_outfit)

    # Fallback: if hard exclusions eliminated ALL candidates, pass them through
    # rather than crashing the scoring pipeline. The LLM scorer is the safety net.
    if not _filtered_for_llm and top_candidates:
        logger.warning(f"[HARD_EXCLUDE] All {len(top_candidates)} candidates excluded, "
                       f"passing top candidate through as fallback")
        _filtered_for_llm = [top_candidates[0]]

    if _pre_llm_count != len(_filtered_for_llm):
        logger.info(f"[HARD_EXCLUDE] Removed {_pre_llm_count - len(_filtered_for_llm)}/{_pre_llm_count} "
                    f"candidates pre-LLM")

    top_candidates = _filtered_for_llm

    # 2.14: Cap candidates sent to LLM scoring
    if len(top_candidates) > MAX_LLM_SCORING_CANDIDATES:
        logger.info(f"[USER:{user_id[:8]}] Reducing candidates from {len(top_candidates)} to {MAX_LLM_SCORING_CANDIDATES}")
        top_candidates = top_candidates[:MAX_LLM_SCORING_CANDIDATES]

    # Step 6: Use LLM for final ranking refinement and explanations
    # 2.13: Skip LLM scoring for high-confidence deterministic results (shadow mode)
    _skip_gate_fired = _should_skip_llm_scoring(top_candidates)

    if _skip_gate_fired and SKIP_LLM_SCORING_LIVE:
        # LIVE MODE: actually skip the LLM call
        logger.info(f"[USER:{user_id[:8]}] Skipping LLM scoring (high-confidence, LIVE)")
        scored_outfits = _apply_deterministic_scores(top_candidates, targets)
    else:
        logger.info(f"[USER:{user_id[:8]}] LLM scoring top {len(top_candidates)} candidates")
        with PerfTimer("batch_scoring", user_id=user_id, candidates=len(top_candidates)):
            scored_outfits = await score_outfits_batch(
                candidates=top_candidates,
                occasion=targets.get('occasion', 'Casual'),
                season=targets.get('season', 'All seasons'),
                weather=targets.get('weather', 'Mild'),
                targets=targets,
                user_profile=user_profile,
                model=OUTFIT_SCORING_MODEL,
            )

    # SHADOW LOG: record what would have happened if skip was live (2.13)
    if _skip_gate_fired and not SKIP_LLM_SCORING_LIVE:
        _det_top = max(top_candidates, key=lambda c: c.get('composite_score', 0))
        _llm_top = max(scored_outfits, key=lambda o: o.get('openai_score', 0))
        _det_pick_id = tuple(i['item_id'] for i in _det_top.get('item_details', []))
        _llm_pick_id = tuple(i['item_id'] for i in _llm_top.get('item_details', []))
        quality_logger.info(json.dumps({
            "metric": "skip_llm_shadow",
            "user": user_id[:8],
            "would_skip": True,
            "det_composite": round(_det_top.get('composite_score', 0), 3),
            "llm_agreed": _det_pick_id == _llm_pick_id,
            "llm_top_score": round(_llm_top.get('openai_score', 0), 1),
        }))

    # Capture pre-scorecard winners for re-rank analysis
    _det_winner_idx = None
    _llm_winner_idx = None
    if len(scored_outfits) > 1:
        _det_winner_idx = max(range(len(scored_outfits)),
                              key=lambda i: scored_outfits[i].get('target_scores', {}).get('composite_score', 0))
        _llm_winner_idx = max(range(len(scored_outfits)),
                              key=lambda i: scored_outfits[i].get('openai_score', 0))

    # Step 6.5: Apply scorecard adjustments to LLM scores (OPTIONAL - gated by feature flag)
    if USE_SCORECARD_GENERATION:
        for i, outfit in enumerate(scored_outfits):
            raw_llm_score = outfit.get('openai_score', 5.0)
            gate_cap = top_candidates[i].get('_gate_cap', 10.0)
            total_penalty = top_candidates[i].get('_total_penalty', 0.0)
            
            # Apply scorecard: penalty first, then cap
            final_score = max(0, min(gate_cap, raw_llm_score - total_penalty))
            
            outfit['raw_llm_score'] = raw_llm_score
            outfit['openai_score'] = final_score  # Replace with adjusted score
            outfit['scorecard_adjustment'] = {
                'gate_cap': gate_cap,
                'total_penalty': total_penalty,
                'delta': final_score - raw_llm_score
            }
            
            logger.info(f"[SCORECARD] Outfit {i+1}: raw={raw_llm_score:.1f} → final={final_score:.1f} "
                       f"(cap={gate_cap:.1f}, penalty={total_penalty:.1f})")
    
    # Add metadata to each outfit
    for i, outfit in enumerate(scored_outfits):
        outfit['outfit_id'] = f"generated_{user_id}_{i}"
        outfit['targets'] = targets
        # Mark seed vs suggested vs anchor items
        outfit['items'] = [
            {
                **item,
                'role': 'anchor' if resolved_anchor_item_id and item['item_id'] == resolved_anchor_item_id
                       else ('seed' if item['item_id'] in seed_items else 'suggested')
            }
            for item in outfit['item_details']
        ]
    
    # Step 7: Return best outfit (combine LLM score with target score)
    # Weight: 60% target alignment, 40% LLM reasoning
    for outfit in scored_outfits:
        target_composite = outfit.get('target_scores', {}).get('composite_score', 0.5)
        llm_score = outfit.get('openai_score', 5) / 10.0  # Normalize to 0-1
        outfit['final_score'] = _adaptive_blend(target_composite, llm_score)

    # Quality log: per-candidate scores with sub-scores
    for _qi, _qo in enumerate(scored_outfits):
        _ts = _qo.get('target_scores', {})
        quality_logger.info(json.dumps({
            "metric": "candidate_scores",
            "user": user_id[:8],
            "idx": _qi,
            "target_composite": round(_ts.get('composite_score') or 0, 3),
            "formality": round(_ts.get('avg_formality_score') or 0, 3),
            "vibe": round(_ts.get('avg_vibe_score') or 0, 3),
            "palette": round(_ts.get('avg_palette_score') or 0, 3),
            "weather": round(_ts.get('avg_weather_score') or 0, 3),
            "profile": round(_ts.get('avg_profile_score') or 0, 3),
            "coherence": round(_ts.get('coherence_score') or 0, 3),
            "llm_score": _qo.get('openai_score', 0),
            "final_score": round(_qo.get('final_score', 0), 3),
            "track": _qo.get('_outfit_track', 'separates'),
        }))

    # Log three-way re-rank comparison (deterministic vs LLM vs final blended)
    if _det_winner_idx is not None and len(scored_outfits) > 1:
        _det_scores = sorted(
            [o.get('target_scores', {}).get('composite_score', 0) for o in scored_outfits], reverse=True)
        _llm_scores = sorted(
            [o.get('openai_score', 0) for o in scored_outfits], reverse=True)
        _final_winner_idx = max(range(len(scored_outfits)),
                                key=lambda i: scored_outfits[i].get('final_score', 0))
        logger.info(
            f"[RERANK] det=#{_det_winner_idx+1} "
            f"llm=#{_llm_winner_idx+1} "
            f"final=#{_final_winner_idx+1} "
            f"llm_changed_det={'Y' if _det_winner_idx != _llm_winner_idx else 'N'} "
            f"scorecard_changed_llm={'Y' if _llm_winner_idx != _final_winner_idx else 'N'} "
            f"det_top={_det_scores[0]:.3f} det_spread={_det_scores[0]-_det_scores[-1]:.3f} "
            f"llm_top={_llm_scores[0]:.1f} llm_spread={_llm_scores[0]-_llm_scores[-1]:.1f}"
        )

        # Quality log: rerank agreement
        quality_logger.info(json.dumps({
            "metric": "rerank_agreement",
            "user": user_id[:8],
            "n_candidates": len(scored_outfits),
            "det_winner": _det_winner_idx,
            "llm_winner": _llm_winner_idx,
            "final_winner": _final_winner_idx,
            "llm_changed_det": _det_winner_idx != _llm_winner_idx,
            "det_top": round(_det_scores[0], 3),
            "llm_top": round(_llm_scores[0], 1),
        }))
    else:
        # Single candidate — log degenerate rerank so we can count frequency
        quality_logger.info(json.dumps({
            "metric": "rerank_agreement",
            "user": user_id[:8],
            "n_candidates": len(scored_outfits),
            "det_winner": 0,
            "llm_winner": 0,
            "final_winner": 0,
            "llm_changed_det": False,
        }))

    # VARIABILITY: Use weighted sampling for final selection instead of deterministic max
    if _use_variability and len(scored_outfits) > 1:
        sorted_outfits = sorted(scored_outfits, key=lambda x: x['final_score'], reverse=True)
        top_outfits = sorted_outfits[:min(3, len(sorted_outfits))]
        best_outfit = weighted_sample(top_outfits, k=1, score_key='final_score')[0]
        logger.info(f"[VARIABILITY] Selected outfit via weighted sampling (score: {best_outfit['final_score']:.2f})")
    else:
        best_outfit = max(scored_outfits, key=lambda x: x['final_score'])
    
    # Composite floor check: if the best outfit is below quality floor,
    # attempt a single swap of the weakest non-anchor item with next-best candidate.
    COMPOSITE_FLOOR = float(os.getenv('OUTFIT_COMPOSITE_FLOOR', '0.55'))
    _best_target_score = best_outfit.get('target_scores', {}).get('composite_score', 1.0)
    if _best_target_score < COMPOSITE_FLOOR and best_outfit.get('item_details'):
        logger.warning(
            f"[FLOOR] Outfit composite {_best_target_score:.3f} below floor {COMPOSITE_FLOOR}. "
            f"Attempting weakest-item swap."
        )
        _item_scores = best_outfit.get('target_scores', {}).get('item_scores', [])
        _details = best_outfit.get('item_details', [])

        if _item_scores and len(_item_scores) == len(_details):
            # Find worst non-anchor item
            _worst_idx = -1
            _worst_comp = 1.0
            for _i, _iscore in enumerate(_item_scores):
                _iid = _details[_i].get('item_id', '')
                if _iid == resolved_anchor_item_id:
                    continue  # Don't swap the anchor
                if _iscore.get('composite_score', 1.0) < _worst_comp:
                    _worst_comp = _iscore.get('composite_score', 1.0)
                    _worst_idx = _i

            if _worst_idx >= 0:
                _worst_item = _details[_worst_idx]
                _worst_layer = _worst_item.get('layer_position', '')
                _worst_id = _worst_item.get('item_id', '')

                # Find alternative from layer_candidates that isn't already in outfit
                _outfit_ids = {str(d.get('item_id', '')) for d in _details}
                _alts = [
                    c for c in layer_candidates.get(_worst_layer, [])
                    if str(c.get('item_id', '')) not in _outfit_ids
                ]
                if _alts:
                    _alt = _alts[0]  # Next-best candidate
                    _swapped_items = list(_details)
                    _swapped_items[_worst_idx] = _alt
                    _swap_score = score_outfit_against_targets(_swapped_items, targets, user_profile)
                    if _swap_score['composite_score'] > _best_target_score:
                        logger.info(
                            f"[FLOOR] Swap improved score: {_best_target_score:.3f} → "
                            f"{_swap_score['composite_score']:.3f} "
                            f"(replaced {_worst_layer} item {_worst_id[:8]})"
                        )
                        best_outfit['item_details'] = _swapped_items
                        best_outfit['target_scores'] = _swap_score
                        best_outfit['composite_score'] = _swap_score['composite_score']
                        # Update layer_roles: remove old item, add new item at same layer
                        _existing_roles = best_outfit.get('layer_roles', {})
                        _existing_roles.pop(_worst_id, None)
                        _existing_roles[_alt.get('item_id', '')] = _worst_layer
                        best_outfit['layer_roles'] = _existing_roles
                        best_outfit['items'] = [
                            {
                                **item,
                                'role': 'anchor' if resolved_anchor_item_id and item['item_id'] == resolved_anchor_item_id
                                       else ('seed' if item['item_id'] in seed_items else 'suggested')
                            }
                            for item in _swapped_items
                        ]
                        # Recalculate final_score
                        _llm_score = best_outfit.get('openai_score', 5) / 10.0
                        best_outfit['final_score'] = _adaptive_blend(_swap_score['composite_score'], _llm_score)
                        best_outfit['_floor_swap'] = True
                    else:
                        logger.info(f"[FLOOR] Swap did not improve score, keeping original")

    # 3A: Post-selection scorecard audit (logging only, flag-gated)
    if _ENABLE_SCORECARD_AUDIT:
        try:
            from methods.outfit_scorecard import OutfitScorecard

            _sc = OutfitScorecard()
            _audit_items = best_outfit.get('item_details') or best_outfit.get('items', [])

            _audit_result = await _sc.evaluate(_audit_items, targets=targets)

            if _audit_result:
                quality_logger.info(json.dumps({
                    "metric": "scorecard_audit",
                    "user": user_id[:8],
                    "track": best_outfit.get('_outfit_track', 'separates'),
                    "target_composite": round(best_outfit.get('target_scores', {}).get('composite_score', 0), 3),
                    "final_score": round(best_outfit.get('final_score', 0), 3),
                    "scorecard_overall": round(getattr(_audit_result, 'overall', 0), 2),
                    "context_fit": round(getattr(_audit_result, 'context_fit', 0), 2),
                    "silhouette_balance": round(getattr(_audit_result, 'silhouette_balance', 0), 2),
                    "cohesion": round(getattr(_audit_result, 'cohesion', 0), 2),
                    "item_count": len(_audit_items),
                    "occasion": targets.get('occasion', ''),
                    "floor_swap": best_outfit.get('_floor_swap', False),
                }))
                logger.info(
                    f"[SCORECARD_AUDIT] overall={getattr(_audit_result, 'overall', 0):.1f} "
                    f"context_fit={getattr(_audit_result, 'context_fit', 0):.1f} "
                    f"silhouette={getattr(_audit_result, 'silhouette_balance', 0):.1f} "
                    f"cohesion={getattr(_audit_result, 'cohesion', 0):.1f}"
                )
        except Exception as e:
            logger.warning(f"[SCORECARD_AUDIT] Failed (non-blocking): {e}")

    # Add anchor metadata to response
    best_outfit['anchor_used'] = None
    if anchor and resolved_anchor_item_id:
        best_outfit['anchor_used'] = {
            "type": anchor["type"],
            "item_id": resolved_anchor_item_id,
            "category": resolved_anchor_category,
            "anchor_type": anchor_type  # NEW: Statement/Base/Identity classification
        }
    
    # Add auto-anchor metadata (V1.5)
    best_outfit['auto_anchor'] = auto_anchor
    if auto_anchor:
        best_outfit['anchor_reason'] = anchor_reason
        best_outfit['anchor_confidence'] = anchor_confidence
        best_outfit['anchor_source'] = anchor_source
        best_outfit['anchor_type'] = anchor_type  # Include type in auto-anchor metadata
        best_outfit['anchor_direction'] = anchor.get('direction') if anchor else None  # NEW: Safe/Elevated/Experimental
    
    # Add match quality indicator for UI feedback
    target_score = best_outfit['target_scores']['composite_score']
    if target_score >= 0.7:
        best_outfit['match_quality'] = 'good'
    elif target_score >= 0.5:
        best_outfit['match_quality'] = 'partial'
        # Note what didn't match well
        best_outfit['match_notes'] = []
        if best_outfit['target_scores'].get('palette_score', 1.0) < 0.5:
            best_outfit['match_notes'].append('color')
        if best_outfit['target_scores'].get('formality_score', 1.0) < 0.5:
            best_outfit['match_notes'].append('formality')
        if best_outfit['target_scores'].get('vibe_score', 1.0) < 0.5:
            best_outfit['match_notes'].append('style')
    else:
        best_outfit['match_quality'] = 'poor'
        best_outfit['match_notes'] = ['Limited items in closet match this request']
    
    elapsed = time.time() - start_time
    logger.info(f"[USER:{user_id[:8]}] ✓ Best outfit: target={best_outfit['target_scores']['composite_score']:.2f}, "
               f"llm={best_outfit['openai_score']}/10, final={best_outfit['final_score']:.2f} in {elapsed:.2f}s")

    # Quality log: generation summary
    quality_logger.info(json.dumps({
        "metric": "generation_summary",
        "user": user_id[:8],
        "winner_composite": round(best_outfit['target_scores'].get('composite_score') or 0, 3),
        "winner_llm": best_outfit.get('openai_score') or 0,
        "winner_final": round(best_outfit.get('final_score') or 0, 3),
        "winner_track": best_outfit.get('_outfit_track', 'separates'),
        "match_quality": best_outfit.get('match_quality', 'unknown'),
        "floor_swap": best_outfit.get('_floor_swap', False),
        "n_candidates": len(scored_outfits),
        "occasion": targets.get('occasion', ''),
    }))

    # Attach structured gap signals so the API layer can surface them to the frontend
    _raw_gap_slots = best_outfit.get('_gap_slots', [])
    if _raw_gap_slots:
        best_outfit['gaps_detected'] = build_gaps_detected(
            gap_slots=_raw_gap_slots,
            weather=targets.get('weather', 'Mild'),
        )
    else:
        best_outfit['gaps_detected'] = []

    perf_logger.info(json.dumps({
        "op": "create_outfit_total", "user": user_id[:8],
        "ms": round((time.monotonic() - _create_outfit_perf_start) * 1000, 1),
    }))

    # Persist per-slot candidates (stripped of heavy fields) for fast refinement/rejection.
    # Callers can access via result['_layer_candidates'] to reuse candidates without re-retrieval.
    best_outfit['_layer_candidates'] = {
        slot: [
            {k: c.get(k) for k in (
                'item_id', 'category', 'subcategory', 'composite_score', 'target_score',
                'semantic_data', 'color', 'style', 'layer_position', 'formality',
            )}
            for c in candidates
        ]
        for slot, candidates in layer_candidates.items()
    }

    return best_outfit


async def create_outfit_options(
    user_id: str,
    user_prompt: str,
    num_options: int = 3,
    seed_items: Optional[List[str]] = None,
    filters: Optional[Dict] = None,
    user_profile: Optional[Dict] = None
) -> List[Dict]:
    """
    Generate multiple outfit options for user to choose from.
    
    Uses the same target-based approach as create_outfit for consistent scoring.
    
    Args:
        user_id: User's UUID
        user_prompt: Natural language request (e.g., "date night outfit")
        num_options: Number of distinct outfits to return (1-5, default 3)
        seed_items: Optional list of item IDs to build around
        filters: Optional constraints {
            'exclude_colors': ['red', 'pink'],
            'exclude_items': [item_id1, item_id2],
            'min_score': 7.0
        }
        user_profile: Optional user preferences for personalized scoring
        
    Returns:
        List[Dict]: List of outfit dictionaries, each with same structure as create_outfit()
        Sorted by score (highest first)
    
    Use Cases:
        - "Show me 3 outfit ideas for the wedding"
        - "Give me options for casual Friday"
        - "Multiple looks for date night"
    
    Performance:
        - Generates candidates and scores top num_options
        - Batch scores all in 1 OpenAI call
        - Complexity: 2 OpenAI calls (same as create_outfit)
    """
    seed_items = seed_items or []
    import time
    start_time = time.time()

    # Input validation
    if not user_prompt or not isinstance(user_prompt, str):
        return [{'error': 'user_prompt is required and must be a string'}]
    
    if len(user_prompt) > 500:
        return [{'error': 'user_prompt must be 500 characters or less'}]
    
    if not user_id or not isinstance(user_id, str):
        return [{'error': 'user_id is required and must be a string'}]
    
    logger.info(f"[USER:{user_id[:8]}] Creating {num_options} outfit options for: '{user_prompt}'")
    
    # Validate num_options
    if num_options < 1:
        num_options = 1
    elif num_options > 5:
        logger.warning(f"num_options={num_options} too high, capping at 5")
        num_options = 5
    
    # Step 1: Initialize LLM client and infer targets (consistent with create_outfit)
    llm_client = get_openai_client()

    with PerfTimer("target_inference", user_id=user_id):
        targets = await infer_outfit_targets(
            user_profile=user_profile or {},
            request_text=user_prompt,
            context={'user_id': user_id},  # 2.12: user_id in cache key
            llm_client=llm_client,
        )

    logger.info(f"[USER:{user_id[:8]}] Targets: formality={targets['target_formality']}, "
               f"vibes={targets['target_vibes']}")

    # Step 2: Load FashionCLIP model (cached)
    model, processor = await asyncio.to_thread(get_fashionclip_model)

    # Step 3: Get reference embedding from targets
    if seed_items:
        seed_item = await asyncio.to_thread(get_item_by_id, seed_items[0], False, True)
        if not seed_item:
            return [{'error': 'Seed item not found'}]
        reference_embedding = seed_item['image_embedding']
    else:
        context_text = f"{' '.join(targets['target_vibes'])} {targets['occasion']} outfit"
        if targets['target_palette']:
            context_text += f" in {', '.join(targets['target_palette'][:2])} colors"
        reference_embedding = await asyncio.to_thread(generate_text_embedding, context_text, model, processor)
        if hasattr(reference_embedding, 'tolist'):
            reference_embedding = reference_embedding.tolist()

    # Step 4: Get candidate items per layer slot (layer-aware generation)
    from services.clothing_taxonomy import WEATHER_LAYER_RULES as _WLR_OPT
    _opt_weather = targets.get('weather', 'Mild')
    _opt_rules = targets.get('weather_layer_rules', _WLR_OPT.get(_opt_weather, _WLR_OPT['Mild']))
    _opt_required = list(_opt_rules.get('required', ['base', 'bottom', 'feet']))
    _opt_suggested = list(_opt_rules.get('suggested', []))
    _opt_optional  = list(_opt_rules.get('optional', []))
    _opt_pick_one  = list(_opt_rules.get('pick_one', []))
    _opt_excluded  = set(_opt_rules.get('excluded', []))
    _opt_all_slots = (
        set(_opt_required) | set(_opt_suggested) | set(_opt_optional) | set(_opt_pick_one)
    ) - _opt_excluded

    items_per_category = max(6, num_options + 3)
    exclude_item_ids = set(filters.get('exclude_items', [])) if filters else set()
    exclude_colors   = set(c.lower() for c in filters.get('exclude_colors', [])) if filters else set()

    layer_candidates_opt: Dict[str, List[Dict]] = {}

    def _fetch_opt_slot(slot):
        pool = get_candidates_for_layer(
            user_id=user_id,
            layer_position=slot,
            targets=targets,
            reference_embedding=reference_embedding,
            top_k=items_per_category * 2,
            excluded_item_ids=list(exclude_item_ids),
            user_profile=user_profile,
        )
        if exclude_colors:
            pool = [i for i in pool
                    if i.get('color', '').lower() not in exclude_colors]
        pool.sort(key=lambda x: x.get('composite_score', 0.0), reverse=True)
        return slot, pool[:items_per_category]

    _opt_sem = asyncio.Semaphore(_SLOT_FETCH_CONCURRENCY)

    async def _fetch_opt_slot_bounded(slot):
        async with _opt_sem:
            return await asyncio.to_thread(_fetch_opt_slot, slot)

    _opt_slot_results = await asyncio.gather(
        *[_fetch_opt_slot_bounded(s) for s in sorted(_opt_all_slots)],
        return_exceptions=True,
    )
    for _res in _opt_slot_results:
        if isinstance(_res, Exception):
            logger.error(f"[SLOT_FETCH_OPT] Slot fetch failed: {_res}")
            continue
        _slot, _candidates = _res
        layer_candidates_opt[_slot] = _candidates

    # Handle pick_one slots
    if _opt_pick_one:
        _opt_winner = resolve_pick_one(_opt_pick_one, layer_candidates_opt, targets)
        if _opt_winner:
            for _sl in _opt_pick_one:
                if _sl != _opt_winner:
                    layer_candidates_opt.pop(_sl, None)
            if _opt_winner not in _opt_required:
                _opt_required.append(_opt_winner)
        else:
            _opt_fallback = _opt_pick_one[0]
            if _opt_fallback not in _opt_required:
                _opt_required.append(_opt_fallback)

    # Full-body probe (options path)
    if 'full' not in layer_candidates_opt:
        _full_pool_opt = get_candidates_for_layer(
            user_id=user_id,
            layer_position='full',
            targets=targets,
            reference_embedding=reference_embedding,
            top_k=5,
            excluded_item_ids=list(exclude_item_ids),
            user_profile=user_profile,
        )
        if _full_pool_opt:
            layer_candidates_opt['full'] = _full_pool_opt[:3]
            logger.info(f"[LAYER:full] {len(layer_candidates_opt['full'])} dress/jumpsuit candidates (options path)")

    # Emit gap signals for required slots with no candidates
    _opt_gap_slots = [s for s in _opt_required if not layer_candidates_opt.get(s)]
    if _opt_gap_slots:
        logger.warning(
            f"[GAP_SIGNAL] Options path — required slots with no candidates: {_opt_gap_slots}"
        )

    # CPU-heavy composition — offload to thread
    def _compose_opt_candidates():
        # Step 5: 2-phase layer-aware composition
        outfit_cores_opt = cross_product_required(
            required_slots=_opt_required,
            layer_candidates=layer_candidates_opt,
            targets=targets,
            user_profile=user_profile,
            max_per_slot=min(3, items_per_category),
        )
    
        _attach_opt = [s for s in (_opt_suggested + _opt_optional)
                       if layer_candidates_opt.get(s) and s not in _opt_required]
    
        candidate_outfits = []
        for _core in outfit_cores_opt[:max(num_options * 3, 12)]:
            _curr_items = list(_core['item_details'])
            _curr_roles = dict(_core.get('layer_roles', {}))
            _curr_score = _core['composite_score']
            _occ_pos: set = {i.get('layer_position') for i in _curr_items if i.get('layer_position')}
            for _add_slot in _attach_opt:
                for _addon in layer_candidates_opt.get(_add_slot, []):
                    _addon_pos = _addon.get('layer_position') or _addon.get('_flex_from')
                    if _addon_pos and _addon_pos in _occ_pos:
                        continue
                    _trial = _curr_items + [_addon]
                    _ts = score_outfit_against_targets(_trial, targets, user_profile)
                    if _ts['composite_score'] > _curr_score:
                        _curr_items.append(_addon)
                        _curr_roles[_addon['item_id']] = _add_slot
                        _curr_score = _ts['composite_score']
                        if _addon_pos:
                            _occ_pos.add(_addon_pos)
                        break  # one best addon per slot
    
            _final_score = score_outfit_against_targets(_curr_items, targets, user_profile)
            if _final_score['coherence_score'] < 0.5:
                continue
            candidate_outfits.append({
                'items':         [i['item_id'] for i in _curr_items],
                'item_details':  _curr_items,
                'layer_roles':   _curr_roles,
                'target_scores': _final_score,
                'composite_score': _final_score['composite_score'],
                'tones': '+'.join(
                    (i.get('semantic_data') or {}).get('tone', 'neutral') for i in _curr_items
                ),
            })
    
        # --- Full-body (dress/jumpsuit) composition track (options path) ---
        if layer_candidates_opt.get('full'):
            _tights_pool_opt: List[Dict] = []
            if _opt_weather in ('Cool', 'Cold') and layer_candidates_opt.get('bottom'):
                _tights_pool_opt = [
                    i for i in layer_candidates_opt['bottom']
                    if (i.get('semantic_data') or {}).get('base_type', '')
                    in ('tights', 'stockings', 'leggings')
                ]
    
            for _dress_opt in layer_candidates_opt['full']:
                _do_items: List[Dict] = [_dress_opt]
                _do_roles: Dict[str, str] = {_dress_opt['item_id']: 'full'}
    
                if layer_candidates_opt.get('outer'):
                    _do_outer = max(
                        layer_candidates_opt['outer'], key=lambda x: x.get('composite_score', 0)
                    )
                    _do_items.append(_do_outer)
                    _do_roles[_do_outer['item_id']] = 'outer'
    
                if _tights_pool_opt:
                    _do_items.append(_tights_pool_opt[0])
                    _do_roles[_tights_pool_opt[0]['item_id']] = 'bottom_under'
    
                if layer_candidates_opt.get('feet'):
                    _do_feet = max(
                        layer_candidates_opt['feet'], key=lambda x: x.get('composite_score', 0)
                    )
                    _do_items.append(_do_feet)
                    _do_roles[_do_feet['item_id']] = 'feet'
    
                _do_final = score_outfit_against_targets(_do_items, targets, user_profile)
                if _do_final['coherence_score'] < 0.5:
                    continue
                candidate_outfits.append({
                    'items':           [i['item_id'] for i in _do_items],
                    'item_details':    _do_items,
                    'layer_roles':     _do_roles,
                    'target_scores':   _do_final,
                    'composite_score': _do_final['composite_score'],
                    'tones': '+'.join(
                        (i.get('semantic_data') or {}).get('tone', 'neutral') for i in _do_items
                    ),
                    '_outfit_track': 'full',
                })
    
        logger.info(
            f"[USER:{user_id[:8]}] {len(candidate_outfits)} layered outfit options "
            f"(weather={_opt_weather}, required={_opt_required})"
        )
        return candidate_outfits

    candidate_outfits = await asyncio.to_thread(_compose_opt_candidates)

    if not candidate_outfits:
        logger.warning("No compatible outfit combinations found")
        return [{
            'error': 'No compatible outfit combinations found',
            'targets': targets
        }]
    
    # Step 6: Sort by composite score and take top candidates for LLM scoring
    candidate_outfits.sort(key=lambda x: x['composite_score'], reverse=True)
    # 2.14: Cap candidates sent to LLM scoring
    top_candidates = candidate_outfits[:min(num_options * 2, MAX_LLM_SCORING_CANDIDATES)]

    # Step 7: Batch score all candidates (1 OpenAI call)
    logger.info(f"[USER:{user_id[:8]}] Batch scoring top {len(top_candidates)} candidates")

    # Hard exclusion gates (pre-LLM) — same as create_outfit Step 5.5
    _pre_llm_opt = len(top_candidates)
    _filtered_opt = [o for o in top_candidates if not _hard_exclude(o, targets)]
    if not _filtered_opt and top_candidates:
        _filtered_opt = [top_candidates[0]]
    if _pre_llm_opt != len(_filtered_opt):
        logger.info(f"[HARD_EXCLUDE] options path: removed {_pre_llm_opt - len(_filtered_opt)}/{_pre_llm_opt}")
    top_candidates = _filtered_opt

    # 2.13: Skip LLM scoring for high-confidence deterministic results (shadow mode)
    _skip_gate_fired_opt = _should_skip_llm_scoring(top_candidates)

    if _skip_gate_fired_opt and SKIP_LLM_SCORING_LIVE:
        logger.info(f"[USER:{user_id[:8]}] Skipping LLM scoring for options (high-confidence, LIVE)")
        scored_outfits = _apply_deterministic_scores(top_candidates, targets)
    else:
        with PerfTimer("batch_scoring", user_id=user_id, candidates=len(top_candidates), path="options"):
            scored_outfits = await score_outfits_batch(
                candidates=top_candidates,
                occasion=targets.get('occasion', 'Casual'),
                season=targets.get('season', 'All seasons'),
                weather=targets.get('weather', 'Mild'),
                targets=targets,
                user_profile=user_profile,
                model=OUTFIT_SCORING_MODEL,
            )

    # SHADOW LOG: record what would have happened if skip was live (2.13)
    if _skip_gate_fired_opt and not SKIP_LLM_SCORING_LIVE:
        _det_top_opt = max(top_candidates, key=lambda c: c.get('composite_score', 0))
        _llm_top_opt = max(scored_outfits, key=lambda o: o.get('openai_score', 0))
        _det_pick_id_opt = tuple(i['item_id'] for i in _det_top_opt.get('item_details', []))
        _llm_pick_id_opt = tuple(i['item_id'] for i in _llm_top_opt.get('item_details', []))
        quality_logger.info(json.dumps({
            "metric": "skip_llm_shadow",
            "user": user_id[:8],
            "path": "options",
            "would_skip": True,
            "det_composite": round(_det_top_opt.get('composite_score', 0), 3),
            "llm_agreed": _det_pick_id_opt == _llm_pick_id_opt,
            "llm_top_score": round(_llm_top_opt.get('openai_score', 0), 1),
        }))

    # Add metadata and compute final scores
    for i, outfit in enumerate(scored_outfits):
        outfit['outfit_id'] = f"option_{user_id}_{i}"
        outfit['targets'] = targets
        outfit['items'] = [
            {
                **item,
                'role': 'seed' if item['item_id'] in seed_items else 'suggested'
            }
            for item in outfit['item_details']
        ]
        
        # Compute final score (60% target + 40% LLM)
        target_composite = outfit.get('target_scores', {}).get('composite_score', 0.5)
        llm_score = outfit.get('openai_score', 5) / 10.0
        outfit['final_score'] = _adaptive_blend(target_composite, llm_score)
    
    # Step 8: Apply minimum score filter if specified
    if filters and 'min_score' in filters:
        min_score = filters['min_score']
        scored_outfits = [o for o in scored_outfits if o.get('final_score', 0) >= min_score]
        logger.info(f"Filtered to {len(scored_outfits)} outfits with score >= {min_score}")
    
    # Step 9: Sort by final score, then select diverse top options
    scored_outfits.sort(key=lambda x: x.get('final_score', 0), reverse=True)

    # Diversity filter: ensure selected outfits differ meaningfully (Jaccard < 0.4)
    final_options = []
    for outfit in scored_outfits:
        if len(final_options) >= num_options:
            break
        outfit_item_ids = {str(i.get('item_id', '')) for i in outfit.get('items', [])}
        too_similar = False
        for selected in final_options:
            selected_ids = {str(i.get('item_id', '')) for i in selected.get('items', [])}
            intersection = outfit_item_ids & selected_ids
            union = outfit_item_ids | selected_ids
            jaccard = len(intersection) / max(1, len(union))
            if jaccard > 0.4:
                too_similar = True
                break
        if not too_similar:
            final_options.append(outfit)

    # If diversity filter was too strict, fill remaining slots with best available
    if len(final_options) < num_options:
        for outfit in scored_outfits:
            if outfit not in final_options:
                final_options.append(outfit)
            if len(final_options) >= num_options:
                break

    # Attach gap signals to each option
    _opt_gaps = build_gaps_detected(
        gap_slots=_opt_gap_slots,
        weather=_opt_weather,
    ) if _opt_gap_slots else []
    for _opt in final_options:
        _opt['gaps_detected'] = _opt_gaps

    # Quality log: per-option scores
    for _qi, _qo in enumerate(final_options):
        _ts = _qo.get('target_scores', {})
        quality_logger.info(json.dumps({
            "metric": "candidate_scores",
            "user": user_id[:8],
            "path": "options",
            "idx": _qi,
            "target_composite": round(_ts.get('composite_score') or 0, 3),
            "formality": round(_ts.get('avg_formality_score') or 0, 3),
            "vibe": round(_ts.get('avg_vibe_score') or 0, 3),
            "palette": round(_ts.get('avg_palette_score') or 0, 3),
            "weather": round(_ts.get('avg_weather_score') or 0, 3),
            "profile": round(_ts.get('avg_profile_score') or 0, 3),
            "coherence": round(_ts.get('coherence_score') or 0, 3),
            "llm_score": _qo.get('openai_score', 0),
            "final_score": round(_qo.get('final_score', 0), 3),
            "track": _qo.get('_outfit_track', 'separates'),
        }))

    elapsed = time.time() - start_time
    logger.info(f"[USER:{user_id[:8]}] ✓ Returning {len(final_options)} outfit options in {elapsed:.2f}s")
    for i, opt in enumerate(final_options, 1):
        logger.info(f"[USER:{user_id[:8]}]   Option {i}: target={opt.get('target_scores', {}).get('composite_score', 0):.2f}, "
                   f"llm={opt.get('openai_score', 0)}/10, final={opt.get('final_score', 0):.2f}")
    
    return final_options


# =============================================================================
# 2.21: Pre-warm CLIP vibe embeddings on import
# =============================================================================

def precompute_vibe_embeddings():
    """
    Pre-warm CLIP vibe embeddings at module load time.
    Called at bottom of module to eliminate first-request latency.
    Thread-safe: uses same lock as _get_vibe_embeddings().
    """
    try:
        result = _get_vibe_embeddings()
        if result is not None:
            logger.info(f"[VIBE_PREWARM] Pre-computed {len(result)} vibe embeddings at module load")
        else:
            logger.warning("[VIBE_PREWARM] Failed to pre-compute vibe embeddings (model not available)")
    except Exception as e:
        logger.warning(f"[VIBE_PREWARM] Pre-warm failed (non-fatal): {e}")


# Non-blocking: daemon thread runs concurrently with server startup
_threading.Thread(target=precompute_vibe_embeddings, daemon=True, name="vibe-prewarm").start()
