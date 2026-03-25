"""Taste/occasion profiling — occasion weight profiles, taste ledger adapters, variability helpers."""

import logging
import math
import re as _re
from datetime import datetime, timedelta
from typing import List, Dict, Optional

import numpy as np

logger = logging.getLogger(__name__)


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
    # Import here to avoid circular — VARIABILITY_TEMPERATURE is in __init__
    from . import VARIABILITY_TEMPERATURE as _default_temp

    if len(candidates) <= k:
        return candidates.copy() if candidates else []

    if k == 0:
        return []

    temp = temperature if temperature is not None else _default_temp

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
