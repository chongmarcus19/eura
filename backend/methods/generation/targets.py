"""Target inference — fast-path deterministic targets + LLM-based target inference."""

import copy as _copy
import json
import logging
import re as _re
import threading as _threading
import time as _time_mod
from typing import Any

from utils.toon_encoder import toon_encode

from .profiles import (
    _build_taste_prior,
    _normalize_occasion,
)

logger = logging.getLogger(__name__)

# =============================================================================
# 2.11: FAST-PATH DETERMINISTIC TARGETS
# =============================================================================
# Maps occasion keywords → pre-defined target dicts. Eliminates Call #1 for unambiguous requests.

FAST_PATH_TARGETS: dict[str, dict] = {
    "casual": {
        "target_formality": 3,
        "target_vibes": ["casual", "relaxed"],
        "target_palette": ["navy", "white", "gray", "olive"],
        "risk_tolerance": 0.2,
        "occasion": "casual",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": None,
        "anchor_confidence": 0.0,
        "anchor_reason": "",
        "explicit_color_requested": False,
    },
    "work": {
        "target_formality": 6,
        "target_vibes": ["polished", "professional"],
        "target_palette": ["navy", "white", "gray", "black"],
        "risk_tolerance": 0.1,
        "occasion": "work",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": "top",
        "anchor_confidence": 0.5,
        "anchor_reason": "professional_setting",
        "explicit_color_requested": False,
    },
    "date": {
        "target_formality": 6,
        "target_vibes": ["romantic", "elegant", "polished"],
        "target_palette": ["black", "navy", "burgundy", "cream"],
        "risk_tolerance": 0.4,
        "occasion": "date",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": "top",
        "anchor_confidence": 0.6,
        "anchor_reason": "evening_event",
        "explicit_color_requested": False,
    },
    "gym": {
        "target_formality": 1,
        "target_vibes": ["sporty", "athletic", "functional"],
        "target_palette": ["black", "gray", "navy"],
        "risk_tolerance": 0.1,
        "occasion": "gym",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": None,
        "anchor_confidence": 0.0,
        "anchor_reason": "",
        "explicit_color_requested": False,
    },
    "dinner": {
        "target_formality": 7,
        "target_vibes": ["elegant", "sophisticated"],
        "target_palette": ["black", "navy", "cream", "burgundy"],
        "risk_tolerance": 0.3,
        "occasion": "dinner",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": "top",
        "anchor_confidence": 0.6,
        "anchor_reason": "evening_dining",
        "explicit_color_requested": False,
    },
    "brunch": {
        "target_formality": 4,
        "target_vibes": ["cute", "put-together", "relaxed"],
        "target_palette": ["white", "cream", "light blue", "olive"],
        "risk_tolerance": 0.3,
        "occasion": "brunch",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": None,
        "anchor_confidence": 0.0,
        "anchor_reason": "",
        "explicit_color_requested": False,
    },
    "interview": {
        "target_formality": 8,
        "target_vibes": ["professional", "polished", "classic"],
        "target_palette": ["navy", "white", "gray", "black"],
        "risk_tolerance": 0.0,
        "occasion": "interview",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": "top",
        "anchor_confidence": 0.7,
        "anchor_reason": "formal_occasion",
        "explicit_color_requested": False,
    },
    "wedding": {
        "target_formality": 8,
        "target_vibes": ["elegant", "sophisticated", "polished"],
        "target_palette": ["navy", "charcoal", "burgundy", "cream"],
        "risk_tolerance": 0.2,
        "occasion": "wedding",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": "top",
        "anchor_confidence": 0.7,
        "anchor_reason": "formal_occasion",
        "explicit_color_requested": False,
    },
    "travel": {
        "target_formality": 3,
        "target_vibes": ["casual", "comfortable", "versatile"],
        "target_palette": ["navy", "gray", "black", "olive"],
        "risk_tolerance": 0.2,
        "occasion": "travel",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": None,
        "anchor_confidence": 0.0,
        "anchor_reason": "",
        "explicit_color_requested": False,
    },
    "party": {
        "target_formality": 6,
        "target_vibes": ["fun", "bold", "stylish"],
        "target_palette": ["black", "red", "gold", "navy"],
        "risk_tolerance": 0.6,
        "occasion": "party",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": None,
        "anchor_confidence": 0.0,
        "anchor_reason": "",
        "explicit_color_requested": False,
    },
    "errand": {
        "target_formality": 2,
        "target_vibes": ["casual", "comfortable"],
        "target_palette": ["gray", "navy", "black", "white"],
        "risk_tolerance": 0.1,
        "occasion": "casual",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": None,
        "anchor_confidence": 0.0,
        "anchor_reason": "",
        "explicit_color_requested": False,
    },
}

# Regex patterns that map to fast-path occasion keys
# Ordered by specificity — most specific first
_FAST_PATH_PATTERNS: list = [
    (_re.compile(r"\b(gym|workouts?|exercise|training|athletic)\b", _re.I), "gym", None),
    (_re.compile(r"\b(interview|job interview)\b", _re.I), "interview", None),
    (_re.compile(r"\b(wedding|ceremony)\b", _re.I), "wedding", None),
    (_re.compile(r"\b(date|date night)\b", _re.I), "date", None),
    (_re.compile(r"\b(dinner|restaurant|dining)\b", _re.I), "dinner", None),
    (_re.compile(r"\b(brunch|breakfast out|lunch out)\b", _re.I), "brunch", None),
    (_re.compile(r"\b(party|club|night out|going out)\b", _re.I), "party", None),
    (_re.compile(r"\b(work|office|business)\b", _re.I), "work", None),
    (_re.compile(r"\b(travel|airport|flight|road trip)\b", _re.I), "travel", None),
    (_re.compile(r"\b(errands?|grocery|shopping)\b", _re.I), "errand", None),
    (_re.compile(r"\b(casual|chill|hang|hanging out|relaxed)\b", _re.I), "casual", None),
]

# Two-tier color keyword matching:
# Tier 1: Simple neutrals — can be fast-pathed with palette override
_SIMPLE_COLOR_OVERRIDES = {
    "black": ["black", "charcoal", "gray"],
    "white": ["white", "cream", "ivory"],
    "navy": ["navy", "blue", "indigo"],
    "gray": ["gray", "charcoal", "black"],
    "grey": ["gray", "charcoal", "black"],
}

# Tier 2: Complex/subjective colors — need LLM interpretation
_COMPLEX_COLOR_KEYWORDS = _re.compile(
    r"\b(red|blue|green|yellow|pink|purple|orange|brown|"
    r"burgundy|olive|teal|coral|gold|silver|pastel|bright|colorful|monochrome|"
    r"earth tone|neutral|neon|muted)\b",
    _re.I,
)

# Tier 1 detection: "black outfit", "all black", "something in navy"
_SIMPLE_COLOR_PATTERN = _re.compile(r"\b(all\s+)?(black|white|navy|gray|grey)\b", _re.I)

# Disqualifier: multi-intent or complex qualifier requests.
# Note: \band\b catches multi-occasion ("work and dinner") but also false-positives
# like "gym and workout" or "casual and comfortable". These fall through to the LLM
# safely — the tradeoff is ~5-10% reduced fast-path coverage for zero quality risk.
_COMPLEX_QUALIFIER = _re.compile(r"\b(but|however|except|although|and)\b", _re.I)


# --- 2.12: Target inference cache ---
# Module-level LRU cache instead of session-level cache on EuraController.
# Achieves same goal (multi-outfit reuse) with lower blast radius.
class _LRUCacheTTL:
    """Simple thread-safe LRU cache with TTL expiration for target inference results."""

    def __init__(self, max_items: int = 100, ttl_seconds: int = 600):
        self._max = max_items
        self._ttl = ttl_seconds
        self._cache: dict[str, tuple] = {}  # key → (value, timestamp)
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


# =============================================================================
# SCORECARD INTEGRATION
# =============================================================================


def filter_candidates_with_scorecard(
    candidates: list[dict],
    targets: dict,
    min_gate_cap: float = 3.5,  # Tightened: was 3.0 (off-by-one meant gates at 3.0 never filtered)
    max_penalty: float = 4.0,  # Start loose, tighten based on metrics
    recent_outfit_item_ids: set = None,  # For recency penalty
    anchor_item_ids: set = None,  # Exempt from recency penalty
) -> list[dict]:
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
        from methods.scorecard_adapter import normalize_outfit
        from methods.scorecard_gates import ScorecardGates
        from methods.scorecard_penalties import ScorecardPenalties
    except ImportError as e:
        logger.warning(f"Scorecard modules not available: {e}. Skipping filter.")
        return candidates

    # Ensure targets has 'formality' on 1-10 scale for scorecard gates
    scorecard_targets = dict(targets)  # Copy to avoid mutation
    if "formality" not in scorecard_targets and "target_formality" in scorecard_targets:
        scorecard_targets["formality"] = scorecard_targets["target_formality"]  # Already 1-10

    gates = ScorecardGates()
    penalties = ScorecardPenalties()

    filtered = []
    for idx, candidate in enumerate(candidates):
        try:
            items = normalize_outfit(candidate["item_details"])
        except (ValueError, KeyError) as e:
            logger.error(f"Scorecard normalization failed for candidate {idx}: {e}")
            logger.error(f"  Item details keys: {[list(item.keys()) for item in candidate['item_details']]}")
            # Skip this candidate but continue with others
            continue
        except Exception as e:
            # Catch Pydantic ValidationError and other exceptions - show FULL error

            logger.error(f"Scorecard normalization error for candidate {idx}:")
            logger.error(f"  Error type: {type(e).__name__}")
            logger.error(f"  Full message: {e!s}")
            # Log first item's actual values for debugging
            if candidate.get("item_details"):
                first_item = candidate["item_details"][0]
                logger.error(
                    f"  First item sample: item_id={first_item.get('item_id')}, category={first_item.get('category')}, semantic_data type={type(first_item.get('semantic_data'))}"
                )
            # Skip this candidate but continue with others
            continue

        # Check gates - use scorecard_targets with converted formality
        gate_results = gates.check_all_gates(items, scorecard_targets)
        gate_cap = min(g.score_cap for g in gate_results)

        # Log gate details for debugging
        triggered_gates = [g for g in gate_results if g.triggered]
        if triggered_gates:
            logger.info(
                f"[SCORECARD] Candidate {idx}: gates triggered: {[(g.gate_name.value, g.score_cap) for g in triggered_gates]}"
            )

        # Skip if hard gate triggered with low cap
        if gate_cap <= min_gate_cap:
            logger.debug(f"Filtered out: gate_cap={gate_cap}")
            continue

        # Check penalties (including recency penalty for variability)
        penalty_results = penalties.check_all_penalties(
            items, scorecard_targets, recent_outfit_item_ids=recent_outfit_item_ids, anchor_item_ids=anchor_item_ids
        )
        total_penalty = sum(p.penalty_amount for p in penalty_results if p.triggered)

        # Skip if too many penalties
        if total_penalty > max_penalty:
            logger.debug(f"Filtered out: penalty={total_penalty}")
            continue

        # Store for ranking later
        candidate["_gate_cap"] = gate_cap
        candidate["_total_penalty"] = total_penalty
        filtered.append(candidate)

    # Telemetry for threshold tuning - use WARNING to ensure visibility
    filter_rate = 1 - len(filtered) / len(candidates) if candidates else 0
    if filtered:
        avg_gate_cap = sum(c["_gate_cap"] for c in filtered) / len(filtered)
        logger.warning(
            f"[FILTER_STATS] total={len(candidates)} "
            f"filtered={len(candidates) - len(filtered)} "
            f"filter_rate={filter_rate:.1%} "
            f"avg_gate_cap={avg_gate_cap:.1f}"
        )
    else:
        logger.warning(f"[FILTER_STATS] total={len(candidates)}, ALL FILTERED OUT!")

    return filtered


# =============================================================================
# OUTFIT TARGET INFERENCE
# =============================================================================

# Formality mappings for inferring from existing semantic data
_STYLE_TO_FORMALITY = {
    "formal": 8,
    "business": 7,
    "professional": 7,
    "elegant": 8,
    "smart casual": 6,
    "smart": 6,
    "polished": 6,
    "casual": 4,
    "relaxed": 3,
    "comfortable": 3,
    "athletic": 2,
    "sporty": 2,
    "activewear": 2,
    "lounge": 1,
    "sleepwear": 1,
    "streetwear": 4,
    "urban": 4,
    "vintage": 5,
    "bohemian": 4,
    "preppy": 6,
    "classic": 6,
    "minimalist": 5,
}

_OCCASION_TO_FORMALITY = {
    "black tie": 10,
    "gala": 10,
    "wedding": 8,
    "formal event": 9,
    "office": 7,
    "business": 7,
    "interview": 7,
    "meeting": 7,
    "date": 6,
    "dinner": 6,
    "brunch": 5,
    "everyday": 4,
    "casual": 4,
    "weekend": 3,
    "outdoor": 3,
    "travel": 4,
    "errands": 3,
    "gym": 2,
    "workout": 2,
    "lounge": 1,
    "home": 1,
}

_FEEL_TO_VIBES = {
    "edgy": ["edgy", "bold"],
    "cozy": ["cozy", "comfortable"],
    "smart": ["polished", "put-together"],
    "professional": ["professional", "clean"],
    "summer-ready": ["fresh", "light"],
    "relaxed": ["relaxed", "easy"],
    "elegant": ["elegant", "refined"],
    "sporty": ["athletic", "active"],
    "vintage": ["vintage", "retro"],
    "minimalist": ["minimal", "clean"],
    "bold": ["bold", "statement"],
}


def infer_formality_from_semantics(semantic_data: dict) -> int:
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
    style = semantic_data.get("style", "").lower()
    for key, formality in _STYLE_TO_FORMALITY.items():
        if key in style:
            scores.append(formality)
            break

    # Check occasion field
    occasion = semantic_data.get("occasion", "").lower()
    for key, formality in _OCCASION_TO_FORMALITY.items():
        if key in occasion:
            scores.append(formality)
            break

    # Check feel field for hints
    feel = semantic_data.get("feel", "").lower()
    if "professional" in feel or "elegant" in feel:
        scores.append(7)
    elif "cozy" in feel or "relaxed" in feel:
        scores.append(3)
    elif "edgy" in feel:
        scores.append(4)

    if scores:
        return round(sum(scores) / len(scores))
    return 5  # Default middle


def infer_vibes_from_semantics(semantic_data: dict) -> list[str]:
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
        return ["versatile"]

    vibes = set()

    # Map feel to vibes
    feel = semantic_data.get("feel", "").lower()
    for key, vibe_list in _FEEL_TO_VIBES.items():
        if key in feel:
            vibes.update(vibe_list)

    # Map style to vibes
    style = semantic_data.get("style", "").lower()
    if style:
        vibes.add(style)

    # Add material-based vibes
    material = (semantic_data.get("material") or "").lower()
    if material in ["leather", "denim"]:
        vibes.add("edgy")
    elif material in ["silk", "satin", "velvet"]:
        vibes.add("elegant")
    elif material in ["cotton", "linen"]:
        vibes.add("casual")
    elif material in ["wool", "cashmere"]:
        vibes.add("cozy")

    # Limit to 3 vibes
    return list(vibes)[:3] if vibes else ["versatile"]


# =============================================================================
# 2.11: Fast-path deterministic target resolution
# =============================================================================


def _derive_season_from_temp(temp_f: float) -> str:
    """Derive season from temperature for fast-path targets.
    Matches the season strings used in closet_items.season column
    so SQL WHERE season = %s filters work correctly.
    """
    if temp_f >= 75:
        return "Summer"
    elif temp_f >= 65:
        return "Spring"
    elif temp_f >= 55:
        return "Fall"
    else:
        return "Winter"


def try_fast_path_targets(request_text: str, context: dict) -> dict | None:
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
        logger.info("[FAST_PATH] Skipped: complex color in request")
        return None

    # Disqualify: multi-intent or complex qualifier requests
    if _COMPLEX_QUALIFIER.search(text):
        logger.info("[FAST_PATH] Skipped: complex qualifier or multi-intent detected")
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
        text,
        _re.IGNORECASE,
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
        if color == "grey":
            color = "gray"
        override_palette = _SIMPLE_COLOR_OVERRIDES.get(color)
        if override_palette:
            targets["target_palette"] = override_palette
            targets["explicit_color_requested"] = True
            logger.info(f"[FAST_PATH] Simple color override: {color} -> {override_palette}")

    # Derive weather + season from context
    from services.clothing_taxonomy import WEATHER_LAYER_RULES

    weather = targets["weather"]

    if context and context.get("weather"):
        ctx_weather = context["weather"]
        if isinstance(ctx_weather, dict) and "conditions" in ctx_weather:
            temp = ctx_weather.get("temp_f")
            if temp is not None:
                if temp >= 85:
                    weather = "Hot"
                elif temp >= 70:
                    weather = "Warm"
                elif temp >= 55:
                    weather = "Mild"
                elif temp >= 40:
                    weather = "Cool"
                else:
                    weather = "Cold"
                targets["weather"] = weather
                targets["season"] = _derive_season_from_temp(temp)
        elif isinstance(ctx_weather, str):
            weather = ctx_weather
            targets["weather"] = weather

    rules = WEATHER_LAYER_RULES.get(weather, WEATHER_LAYER_RULES["Mild"])
    all_active = set(rules.get("required", [])) | set(rules.get("suggested", [])) | set(rules.get("pick_one", []))
    targets["weather_layer_rules"] = rules
    targets["layers"] = {
        "top": any(s in all_active for s in ("base", "mid", "under", "outer")),
        "bottom": "bottom" in all_active,
        "outer": "outer" in all_active,
        "shoes": "feet" in rules.get("required", []),
        "accessories": "accent" in all_active,
    }

    logger.info(
        f"[FAST_PATH] Resolved '{matched_occasion}' deterministically: "
        f"formality={targets['target_formality']}, vibes={targets['target_vibes']}, "
        f"weather={weather}, season={targets['season']}"
    )
    return targets


async def infer_outfit_targets(user_profile: dict, request_text: str, context: dict, llm_client: Any) -> dict:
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
    # Import config constants from package init
    from . import OUTFIT_TARGET_MODEL

    # 2.11: Try deterministic fast-path before LLM call
    fast_path_result = try_fast_path_targets(request_text, context)
    if fast_path_result is not None:
        return fast_path_result

    # 2.12: Check target inference cache (for LLM results only — fast-path handles common cases)
    # Include user_id to prevent cross-user cache contamination when taste context is added (2.15)
    _cache_uid = (context or {}).get("user_id", "")
    _cache_key = f"{_cache_uid}:{_normalize_occasion(request_text)}:{(context or {}).get('weather', '')}:{(context or {}).get('season', '')}"
    cached = _target_cache.get(_cache_key)
    if cached is not None:
        logger.info(f"[TARGET_CACHE] Hit for key: '{_cache_key[:50]}'")
        return _copy.deepcopy(cached)

    logger.info(f"Inferring outfit targets from request: '{request_text[:50]}...'")

    # Build the prompt
    system_prompt = """You are a fashion planner for Eura, an AI personal stylist.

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
        if hasattr(obj, "isoformat"):
            return obj.isoformat()
        raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")

    # 2.15: Inject taste context as soft prior (replaces TEMPORARILY disabled user_profile)
    _taste_block = _build_taste_prior(user_profile, request_text)
    user_content = toon_encode({"request": request_text, "context": context or {}})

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

    _mild_rules = _WLR["Mild"]
    defaults = {
        "target_formality": 5,
        "target_vibes": ["versatile", "put-together"],
        "target_palette": ["navy", "white", "gray"],
        "weather_layer_rules": _mild_rules,
        "layers": {"top": True, "bottom": True, "outer": False, "shoes": True, "accessories": False},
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

        _finish_reason = result.pop("_finish_reason", "unknown") if isinstance(result, dict) else "unknown"

        logger.info(
            f"[CALL1_PERF] model={_call1_model} input_tokens={_input_tokens} "
            f"output_tokens={_output_tokens} "
            f"api_time={_call1_elapsed:.2f}s "
            f"finish_reason={_finish_reason}"
        )

        # Handle response format
        if isinstance(result, dict):
            if "response" in result:
                # Raw text response - try to parse JSON
                try:
                    import re

                    response_text = result["response"]
                    # Try to extract JSON from markdown code blocks
                    json_match = re.search(r"```json\s*\n?(.*?)\n?```", response_text, re.DOTALL)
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
            formality = result.get("target_formality")
            if isinstance(formality, (int, float)) and 1 <= formality <= 10:
                targets["target_formality"] = int(formality)
            else:
                targets["target_formality"] = defaults["target_formality"]

            # target_vibes: list of strings
            vibes = result.get("target_vibes")
            if isinstance(vibes, list) and all(isinstance(v, str) for v in vibes):
                targets["target_vibes"] = vibes[:4]  # Max 4 vibes
            else:
                targets["target_vibes"] = defaults["target_vibes"]

            # target_palette: list of colors
            palette = result.get("target_palette")
            if isinstance(palette, list) and all(isinstance(c, str) for c in palette):
                targets["target_palette"] = palette[:4]  # Max 4 colors
            else:
                targets["target_palette"] = defaults["target_palette"]

            # risk_tolerance: float 0-1
            risk = result.get("risk_tolerance")
            if isinstance(risk, (int, float)) and 0 <= risk <= 1:
                targets["risk_tolerance"] = float(risk)
            else:
                targets["risk_tolerance"] = defaults["risk_tolerance"]

            # Backward compatibility fields
            targets["occasion"] = result.get("occasion", defaults["occasion"])
            targets["season"] = result.get("season", defaults["season"])
            targets["weather"] = result.get("weather", defaults["weather"])

            # Derive layer slots from weather via WEATHER_LAYER_RULES (replaces LLM-controlled layers)
            # The old flat `layers` dict is kept for backward compat with Step 4 (to be removed Day 4)
            from services.clothing_taxonomy import WEATHER_LAYER_RULES

            _weather = targets["weather"]
            _rules = WEATHER_LAYER_RULES.get(_weather, WEATHER_LAYER_RULES["Mild"])
            _all_active = (
                set(_rules.get("required", [])) | set(_rules.get("suggested", [])) | set(_rules.get("pick_one", []))
            )
            targets["weather_layer_rules"] = _rules  # new: full rules dict for Day 4 Step 4 rewrite
            targets["layers"] = {
                # Map layer slots back to old bool flags for backward compat
                "top": any(s in _all_active for s in ("base", "mid", "under", "outer")),
                "bottom": "bottom" in _all_active,
                "outer": "outer" in _all_active,
                "shoes": "feet" in _rules.get("required", []),
                "accessories": "accent" in _all_active,
            }

            # Auto-anchor fields (V1.5)
            anchor_category = result.get("anchor_category")
            if anchor_category in ["top", "pants"]:
                targets["anchor_category"] = anchor_category
            else:
                targets["anchor_category"] = None

            anchor_confidence = result.get("anchor_confidence")
            if isinstance(anchor_confidence, (int, float)) and 0 <= anchor_confidence <= 1:
                targets["anchor_confidence"] = float(anchor_confidence)
            else:
                targets["anchor_confidence"] = 0.0

            targets["anchor_reason"] = result.get("anchor_reason", "")

            # Explicit color request detection (from LLM, not palette heuristic)
            targets["explicit_color_requested"] = bool(result.get("explicit_color_requested", False))

            # New target fields — type-coerce to guard against LLM returning wrong types
            # (e.g., string instead of list, int instead of bool)
            _exc = result.get("excluded_categories", [])
            targets.setdefault("excluded_categories", _exc if isinstance(_exc, list) else [])
            _lay = result.get("layering_requested", False)
            targets.setdefault("layering_requested", bool(_lay))
            _pref = result.get("preferred_categories", [])
            targets.setdefault("preferred_categories", _pref if isinstance(_pref, list) else [])

            # Deterministic fallback: parse negative constraints when LLM missed them
            if not targets.get("excluded_categories"):
                _neg_map = {
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?pants": [
                        "pants",
                        "trousers",
                        "track pants",
                        "joggers",
                        "wide-leg pants",
                    ],
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?(?:a\s+)?dress": ["dress"],
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?(?:a\s+)?skirt": ["skirt"],
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?sneakers": ["sneakers"],
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?jeans": ["jeans"],
                    r"(?:don'?t|no|not)\s+(?:want\s+)?(?:to\s+wear\s+)?shorts": ["shorts"],
                }
                _excluded = []
                for _pat, _cats in _neg_map.items():
                    if _re.search(_pat, request_text, _re.IGNORECASE):
                        _excluded.extend(_cats)
                if _excluded:
                    targets["excluded_categories"] = _excluded
                    logger.info(f"[NEGATIVE] Parsed excluded categories from request: {_excluded}")

            logger.info(
                f"Inferred targets: formality={targets['target_formality']}, "
                f"vibes={targets['target_vibes']}, risk={targets['risk_tolerance']}, "
                f"weather={targets['weather']}, outer={targets['layers'].get('outer')}, "
                f"slots_required={targets['weather_layer_rules'].get('required')}, "
                f"anchor={targets.get('anchor_category')}:{targets.get('anchor_confidence', 0):.2f}"
            )

            # 2.12: Cache successful LLM inference result
            _target_cache.put(_cache_key, targets)

            return targets

        else:
            logger.warning(f"Unexpected LLM response type: {type(result)}")
            return defaults

    except Exception as e:
        logger.error(f"Failed to infer outfit targets: {e}")
        return defaults
