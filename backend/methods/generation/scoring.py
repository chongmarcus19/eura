"""Scoring subsystem — item/outfit scoring, LLM batch scoring, deterministic fallbacks."""

import asyncio
import json
import logging
import os
import re as _re
import threading
from itertools import combinations

from services.computer_vision import load_fashionclip_model
from services.styling_profile.color_utils import color_perceptual_similarity, colors_similar
from services.styling_profile.scoring import (
    score_dial_alignment,
    score_fit_preference,
    score_personal_color_palette,
    score_taste_alignment,
)
from utils.toon_encoder import format_outfit_candidates_toon

from .profiles import (
    OCCASION_TO_PROFILE,
    get_occasion_weight_profile,
)
from .targets import infer_formality_from_semantics, infer_vibes_from_semantics
from .vibes import (
    _VIBE_INCOMPATIBLE,
    _VIBE_TOO_GENERIC,
    _get_vibe_embeddings,
    vibe_embedding_similarity,
)

logger = logging.getLogger(__name__)
quality_logger = logging.getLogger("eura.quality")


def _adaptive_blend(target_composite: float, llm_score: float) -> float:
    """Blend deterministic and LLM scores with confidence-adaptive weighting.

    High deterministic confidence → less LLM influence (reduces noise).
    Low deterministic confidence → more LLM influence (leverages reasoning).

    # PROVISIONAL — validate 0.85/0.70 cutoffs against Phase 0 composite distribution.
    # If >60% of outfits score above 0.85, raise cutoff to 0.90.
    """
    if target_composite >= 0.85:
        tier = "det_dominant"
        result = 0.75 * target_composite + 0.25 * llm_score
    elif target_composite >= 0.70:
        tier = "balanced"
        result = 0.60 * target_composite + 0.40 * llm_score
    else:
        tier = "llm_dominant"
        result = 0.45 * target_composite + 0.55 * llm_score

    logger.debug(f"[BLEND] tier={tier} det={target_composite:.3f} llm={llm_score:.3f} final={result:.3f}")
    return result


def _hard_exclude(outfit: dict, targets: dict) -> str | None:
    """Pre-LLM gate: return exclusion reason string, or None if outfit passes.

    Gate 1: Sporty + formal clash — requires >=2 items on each side to avoid
    false positives from mixed-style wardrobes (e.g., one sneaker + one blazer).
    Gate 2: Severe weather mismatch — majority of items from wrong season.
    """
    items = outfit.get("item_details", outfit.get("items", []))
    if not items:
        return None

    # Collect per-item vibes
    sporty_item_count = 0
    formal_item_count = 0
    for item in items:
        sem = item.get("semantic_data", {}) if isinstance(item.get("semantic_data"), dict) else {}
        item_vibes = sem.get("vibes", sem.get("style_vibes", []))
        if isinstance(item_vibes, str):
            item_vibes = [item_vibes]
        if isinstance(item_vibes, list):
            lowered = {v.lower() for v in item_vibes}
            if lowered & {"sporty", "athletic", "athleisure"}:
                sporty_item_count += 1
            if lowered & {"formal", "dressy", "elegant", "glam"}:
                formal_item_count += 1

    # Gate 1: Sporty + formal clash — require >=2 items on each side
    if sporty_item_count >= 2 and formal_item_count >= 2:
        return f"sporty_formal_clash: {sporty_item_count} sporty + {formal_item_count} formal items"

    # Gate 2: Severe weather mismatch
    target_weather = targets.get("weather", "").lower()
    if target_weather in ("cold", "freezing"):
        summer_count = sum(
            1
            for it in items
            if (it.get("semantic_data", {}) if isinstance(it.get("semantic_data"), dict) else {})
            .get("season", "")
            .lower()
            in ("summer", "hot")
        )
        if summer_count > len(items) / 2:
            return f"weather_mismatch: {summer_count}/{len(items)} summer items for {target_weather}"
    elif target_weather in ("hot", "sweltering"):
        winter_count = sum(
            1
            for it in items
            if (it.get("semantic_data", {}) if isinstance(it.get("semantic_data"), dict) else {})
            .get("season", "")
            .lower()
            in ("winter", "cold")
        )
        if winter_count > len(items) / 2:
            return f"weather_mismatch: {winter_count}/{len(items)} winter items for {target_weather}"

    return None


# --- 2.13: Skip LLM scoring for high-confidence results ---
# Shadow mode: log skip decisions without actually skipping. Set to 'true' after backtest validation.
SKIP_LLM_SCORING_LIVE = os.getenv("SKIP_LLM_SCORING", "false").lower() == "true"

# --- 2.14: Max candidates for LLM scoring ---
MAX_LLM_SCORING_CANDIDATES = int(os.getenv("MAX_LLM_SCORING_CANDIDATES", "5"))

# --- Token budget for batch LLM scoring (output tokens per candidate) ---
# Derived from: score_outfit_from_items uses max_tokens=1000 for 1 candidate (via analyze_with_vision).
# Batch scoring asks for lighter output (~150-180 tokens/candidate observed). 200 provides 25% headroom.
_BATCH_TOKENS_PER_CANDIDATE = int(os.getenv("BATCH_TOKENS_PER_CANDIDATE", "200"))

# --- LLM scoring timeout (seconds) ---
_LLM_SCORING_TIMEOUT = float(os.getenv("LLM_SCORING_TIMEOUT", "8.0"))

# --- Concurrency cap for DB-hitting slot fetch threads ---
_SLOT_FETCH_CONCURRENCY = 5

# --- Semantic retrieval toggle ---
_USE_SEMANTIC_RETRIEVAL = os.getenv("USE_SEMANTIC_RETRIEVAL", "true").lower() == "true"

# --- 3A: Post-selection scorecard audit (sync, logging-only) ---
_ENABLE_SCORECARD_AUDIT = os.getenv("ENABLE_SCORECARD_AUDIT", "false").lower() == "true"

# --- Feature flags for scoring changes (Waves 1-3) ---
_ENABLE_NEUTRAL_FLOOR = True  # 1D: neutrals score min 0.5 on palette
_ENABLE_TONE_ALL_PAIRS = True  # 1C: set-based warm/cool check
_ENABLE_COLOR_HARMONY_PENALTY = True  # 2D: penalize 3+ non-neutral colors
_ENABLE_COHERENCE_REWARDS = True  # 3B: fitted+wide, tonal, accent bonuses
_ENABLE_PAIRWISE_COMPATIBILITY = (
    os.getenv("ENABLE_PAIRWISE_COMPATIBILITY", "true").lower() == "true"
)  # 5: per-pair tone, vibe conflict, formality outlier


# Global cache for FashionCLIP model (loaded once, reused across all calls)
# NOTE: duplicate singleton also exists in services/computer_vision/fashion_clip.py
#       — consolidate to a single location in future cleanup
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


def _should_skip_llm_scoring(candidates: list[dict]) -> bool:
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
    scores = [c.get("composite_score", 0) for c in candidates]
    scores.sort(reverse=True)
    top, second = scores[0], scores[1]
    return top >= 0.85 and (top - second) > 0.15


def _apply_deterministic_scores(candidates: list[dict], targets: dict) -> list[dict]:
    """
    When LLM scoring is skipped, create synthetic score entries matching
    the expected output format of score_outfits_batch().

    Synthesizes reasoning from pipeline data (occasion, target_scores sub-dimensions)
    so that downstream consumers (format_reasoning_for_api, future 1.19 voice) get
    meaningful text, not hardcoded strings.
    """
    occasion = targets.get("occasion", "the occasion")
    scored = []
    for i, candidate in enumerate(candidates):
        composite = candidate.get("composite_score", 0.5)
        ts = candidate.get("target_scores", {})

        # Find the strongest sub-dimension to highlight
        sub_dims = {k: v for k, v in ts.items() if isinstance(v, (int, float)) and k != "composite_score"}
        top_dim = max(sub_dims, key=sub_dims.get) if sub_dims else "overall"
        top_val = sub_dims.get(top_dim, composite)

        reasoning = (
            f"Strong match for {occasion} — "
            f"{top_dim.replace('_', ' ')} scores {top_val:.0%}, "
            f"overall alignment {composite:.0%}"
        )
        strengths = []
        if ts.get("formality_score", 0) >= 0.7:
            strengths.append(f"Formality fits {occasion}")
        if ts.get("vibe_score", 0) >= 0.7:
            strengths.append(f"Vibe reads {', '.join(targets.get('target_vibes', [])[:2])}")
        if ts.get("avg_palette_score", 0) >= 0.7:
            strengths.append("Colors work well together")
        if not strengths:
            strengths = ["Strong target alignment"]

        scored.append(
            {
                **candidate,
                "openai_score": composite * 10.0,  # Scale to 0-10 for compat
                "reasoning": reasoning,
                "strengths": strengths,
                "llm_skipped": True,
            }
        )
    return scored


def _try_parse_partial_scores(result, expected_count: int) -> list | None:
    """Extract complete score objects from a possibly-truncated LLM response.

    When the model hits max_tokens, the JSON array may be cut mid-object.
    Finds all complete {...} blocks, parses each, and validates structure.

    Score objects are mostly flat. The strengths array contains only strings,
    so {[^{}]*} captures through them. If truncation splits inside a string
    containing a literal }, the json.loads + field validation catches it.
    """
    if isinstance(result, list):
        return result  # Already parsed successfully

    text = result.get("response", "") if isinstance(result, dict) else str(result)

    partial = []
    for match in _re.finditer(r"\{[^{}]*\}", text):
        try:
            obj = json.loads(match.group())
            # Validate: must have expected fields with correct types
            if (
                "outfit_number" in obj
                and "score" in obj
                and isinstance(obj.get("score"), (int, float))
                and 1 <= obj["score"] <= 10
            ):
                partial.append(obj)
        except json.JSONDecodeError:
            continue

    return partial if partial else None


def score_item_against_targets(item: dict, targets: dict, user_profile: dict = None) -> dict[str, float]:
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
    # Import here to avoid circular at module level
    from . import NEUTRAL_COLORS, USE_STYLING_PROFILE

    semantic = item.get("semantic_data", {})

    # 1. Formality alignment (how close is item formality to target?)
    # Use explicit formality from semantic_data if available, otherwise fall back to inference
    if "formality" in semantic and isinstance(semantic["formality"], (int, float)):
        item_formality = int(semantic["formality"])
    else:
        item_formality = infer_formality_from_semantics(semantic)

    target_formality = targets.get("target_formality", 5)
    formality_diff = abs(item_formality - target_formality)

    # For athletic occasions, use a tighter formality tolerance.
    occasion = targets.get("occasion", "").lower()
    is_athletic = any(
        kw in occasion for kw in ["gym", "workout", "athletic", "exercise", "sport", "training", "yoga", "run"]
    )
    formality_scale = 3.0 if is_athletic else 5.0
    formality_score = max(0.0, 1.0 - (formality_diff / formality_scale))

    # For shoes in elevated occasions (date, formal), sharpen formality discrimination.
    item_cat = item.get("category", "").lower()
    if item_cat == "shoes":
        occasion_profile = None
        for kw, pn in OCCASION_TO_PROFILE.items():
            if kw in occasion:
                occasion_profile = pn
                break
        if occasion_profile in ("formal", "date"):
            formality_score = formality_score**1.5

    # 2. Vibe alignment (how many target vibes does item match?)
    if "vibes" in semantic and isinstance(semantic["vibes"], list):
        item_vibes = set(v.lower() for v in semantic["vibes"])
    else:
        item_vibes = set(v.lower() for v in infer_vibes_from_semantics(semantic))

    # Add implied vibes based on item type (base_type)
    base_type = semantic.get("base_type", "").lower()
    type_implied_vibes = {
        "sweater": {"cozy", "warm", "comfortable"},
        "hoodie": {"cozy", "casual", "comfortable", "sporty"},
        "cardigan": {"cozy", "classic", "layered"},
        "blazer": {"polished", "sophisticated", "professional"},
        "dress shirt": {"polished", "professional", "classic"},
        "t-shirt": {"casual", "relaxed", "everyday"},
        "jacket": {"layered", "versatile"},
        "leather jacket": {"edgy", "cool", "statement"},
        "trousers": {"polished", "classic"},
        "jeans": {"casual", "versatile", "everyday"},
        "shorts": {"casual", "relaxed", "summer"},
    }

    for item_type, implied in type_implied_vibes.items():
        if item_type in base_type:
            item_vibes.update(implied)
            break

    # Strip generic vibes that match everything (no discriminative signal)
    item_vibes -= _VIBE_TOO_GENERIC

    target_vibes = set(v.lower() for v in targets.get("target_vibes", []))
    if target_vibes:
        vibe_embeddings = _get_vibe_embeddings()

        if vibe_embeddings is not None:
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
                "elegant": {"elegant", "sophisticated", "refined", "classy", "chic"},
                "romantic": {"romantic", "elegant", "feminine", "soft", "delicate"},
                "polished": {"polished", "sophisticated", "put-together", "refined", "classic"},
                "casual": {"casual", "relaxed", "everyday", "laid-back", "comfortable"},
                "classic": {"classic", "timeless", "traditional", "elegant", "sophisticated"},
                "sporty": {"sporty", "athletic", "activewear", "gym", "workout"},
                "edgy": {"edgy", "bold", "streetwear", "urban", "statement"},
                "bohemian": {"bohemian", "boho", "artsy", "eclectic", "free-spirited"},
                "minimalist": {"minimalist", "minimal", "clean", "simple", "understated"},
                "cozy": {"cozy", "comfortable", "warm", "soft", "relaxed"},
                "colorful": {"colorful", "vibrant", "bold", "playful", "fun", "bright"},
                "vibrant": {"vibrant", "colorful", "bold", "bright", "playful", "fun"},
                "fun": {"fun", "playful", "colorful", "bold", "quirky", "whimsical"},
                "bold": {"bold", "statement", "vibrant", "colorful", "edgy", "striking"},
                "playful": {"playful", "fun", "quirky", "colorful", "whimsical", "bold"},
                "chill": {"chill", "casual", "relaxed", "laid-back", "comfortable", "easy"},
                "dressy": {"dressy", "formal", "elegant", "polished", "sophisticated"},
                "effortless": {"effortless", "casual", "minimal", "clean", "relaxed"},
                "preppy": {"preppy", "classic", "polished", "collegiate", "clean-cut"},
                "streetwear": {"streetwear", "urban", "edgy", "bold", "casual"},
                "chic": {"chic", "elegant", "sophisticated", "polished", "refined"},
                "rugged": {"rugged", "outdoorsy", "tough", "utility", "durable"},
                "feminine": {"feminine", "soft", "delicate", "romantic", "graceful"},
                "masculine": {"masculine", "structured", "strong", "tailored", "sharp"},
                "retro": {"retro", "vintage", "throwback", "nostalgic", "classic"},
                "glam": {"glam", "glamorous", "luxe", "dressy", "sparkly", "statement"},
                "loungy": {"loungy", "cozy", "comfortable", "relaxed", "soft", "casual"},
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
        sporty_vibes = {"sporty", "athletic", "gym", "workout", "activewear"}
        romantic_vibes = {"romantic", "elegant", "polished", "date", "evening"}
        casual_vibes = {"casual", "relaxed", "everyday", "loungewear"}
        formal_vibes = {"formal", "professional", "business", "interview"}

        item_is_sporty = bool(item_vibes & sporty_vibes)
        target_is_romantic = bool(target_vibes & romantic_vibes)
        target_is_formal = bool(target_vibes & formal_vibes)

        # Sporty items are inappropriate for romantic/formal occasions
        if item_is_sporty and (target_is_romantic or target_is_formal):
            vibe_score = max(0.0, vibe_score - 0.5)  # Heavy penalty
    else:
        vibe_score = 0.5  # Neutral if no target vibes

    # 3. Palette alignment (does item color match target palette?)
    item_color = semantic.get("color", semantic.get("primary_color", "")).lower()
    item_color_secondary = semantic.get("secondary_color", "").lower()
    target_palette = [c.lower() for c in targets.get("target_palette", [])]

    palette_score = 0.0
    if target_palette:
        strict_color_match = len(target_palette) <= 2
        primary_target_color = target_palette[0] if target_palette else None

        if item_color in ["multicolor", "multi-color", "rainbow", "colorful"]:
            if len(target_palette) >= 3:
                palette_score = 1.0
            else:
                palette_score = 0.5
        else:
            if primary_target_color:
                if primary_target_color in item_color or item_color in primary_target_color:
                    palette_score = 1.0
                else:
                    psim = color_perceptual_similarity(item_color, primary_target_color)
                    if psim >= 0.85:
                        palette_score = 0.9
                    elif psim >= 0.65:
                        palette_score = 0.75
                    elif psim >= 0.5:
                        palette_score = 0.60

            if palette_score < 0.5:
                for target_color in target_palette[1:]:
                    if target_color in item_color or item_color in target_color:
                        palette_score = 0.6
                        break
                    psim = color_perceptual_similarity(item_color, target_color)
                    if psim >= 0.7:
                        palette_score = max(palette_score, 0.60)
                    elif not strict_color_match and psim >= 0.5:
                        palette_score = max(palette_score, 0.4)

        if item_color_secondary and item_color_secondary not in ["none", "unknown"]:
            for target_color in target_palette:
                if target_color in item_color_secondary:
                    palette_score = min(1.0, palette_score + 0.2)
                    break

        if _ENABLE_NEUTRAL_FLOOR and palette_score < 0.5 and item_color in NEUTRAL_COLORS:
            palette_score = 0.5
    else:
        palette_score = 0.5

    # 3.5 Personal color palette alignment (biological — from selfie analysis)
    color_palette_score = 0.5
    if USE_STYLING_PROFILE and user_profile and user_profile.get("color_palette"):
        color_palette_score = score_personal_color_palette(semantic, user_profile["color_palette"])

    # 4. User profile alignment
    profile_score = 0.5
    if user_profile:
        style_prefs = user_profile.get("style_preferences", {})
        color_prefs = user_profile.get("color_preferences", {})

        profile_bonuses = 0
        profile_checks = 0

        user_preferred_style = (style_prefs.get("preferred_style", "") or style_prefs.get("overall_style", "")).lower()

        user_vibes_list = style_prefs.get("vibes", []) or style_prefs.get("style_keywords", [])
        user_vibes = set(v.lower() for v in user_vibes_list)

        user_colors_list = style_prefs.get("color_preferences", []) or style_prefs.get("color_palette", [])
        user_colors = set(c.lower() for c in user_colors_list)

        user_fits = set(f.lower() for f in style_prefs.get("preferred_fits", []))

        item_style = semantic.get("style", "").lower()
        if user_preferred_style and item_style:
            profile_checks += 1
            style_words = user_preferred_style.split()
            if user_preferred_style in item_style or item_style in user_preferred_style:
                profile_bonuses += 1
            elif any(word in item_style for word in style_words):
                profile_bonuses += 0.5

        if user_vibes and item_vibes:
            profile_checks += 1
            overlap = item_vibes & user_vibes
            if overlap:
                profile_bonuses += min(1.0, len(overlap) / 2)

        if user_colors and item_color:
            profile_checks += 1
            for user_color in user_colors:
                if user_color in item_color or item_color in user_color or colors_similar(item_color, user_color):
                    profile_bonuses += 1
                    break

        item_fit = semantic.get("fit", "").lower()
        if user_fits and item_fit:
            profile_checks += 1
            if item_fit in user_fits or any(f in item_fit for f in user_fits):
                profile_bonuses += 1

        if (
            (color_prefs.get("warm_tones") and semantic.get("tone", "").lower() == "warm")
            or (color_prefs.get("cool_tones") and semantic.get("tone", "").lower() == "cool")
            or (color_prefs.get("neutral") and semantic.get("tone", "").lower() == "neutral")
        ):
            profile_checks += 1
            profile_bonuses += 1

        if profile_checks > 0:
            profile_score = profile_bonuses / profile_checks

    # 5. Weather appropriateness
    weather_score = 0.5
    target_weather = targets.get("weather", "Mild")

    item_base_type = semantic.get("base_type", "").lower()
    item_display_name = semantic.get("display_name", "").lower()
    item_category = item.get("category", "").lower()

    item_warmth = semantic.get("warmth_rating")
    if item_warmth is None:
        warm_keywords = {
            "jacket",
            "coat",
            "sweater",
            "hoodie",
            "cardigan",
            "blazer",
            "fleece",
            "parka",
            "pullover",
            "knit",
            "wool",
            "leather jacket",
        }
        cool_keywords = {"t-shirt", "tee", "tank", "shorts", "short sleeve", "sleeveless", "linen", "sandals"}
        item_is_warm = any(w in item_base_type or w in item_display_name for w in warm_keywords)
        item_is_cool = any(c in item_base_type or c in item_display_name for c in cool_keywords)
        if item_is_warm:
            item_warmth = 7
        elif item_is_cool:
            item_warmth = 2
        else:
            item_warmth = 5
    else:
        item_is_warm = item_warmth >= 7
        item_is_cool = item_warmth <= 3

    WEATHER_TARGET_WARMTH = {
        "Cold": 8,
        "Cool": 6,
        "Mild": 5,
        "Warm": 3,
        "Hot": 1,
    }
    target_warmth = WEATHER_TARGET_WARMTH.get(target_weather, 5)

    warmth_distance = abs(item_warmth - target_warmth)
    weather_score = max(0.05, 1.0 - warmth_distance / 8.0)

    # Composite score (weighted average)
    occasion = targets.get("occasion", "")
    base_weights = get_occasion_weight_profile(occasion)
    formality_weight = base_weights["formality"]
    vibe_weight = base_weights["vibe"]
    palette_weight = base_weights["palette"]
    weather_weight = base_weights["weather"]
    profile_weight = base_weights["profile"]
    color_palette_weight = 0.0

    if USE_STYLING_PROFILE and user_profile and user_profile.get("color_palette"):
        color_palette_weight = 0.15
        reduction = color_palette_weight / 5
        formality_weight -= reduction
        vibe_weight -= reduction
        palette_weight -= reduction
        weather_weight -= reduction
        profile_weight -= reduction

    item_anchor_type = item.get("anchor_type")

    if item_anchor_type == "statement":
        vibe_weight = 0.30
        palette_weight = 0.15 if color_palette_weight > 0 else 0.25
        formality_weight = 0.20 if color_palette_weight > 0 else 0.25
        color_palette_weight = 0.15 if color_palette_weight > 0 else 0.0
        profile_weight = 0.10
        weather_weight = 0.10
        logger.debug(f"[SCORE] Item {item.get('item_id', '')[:8]} has statement anchor type - boosting vibe/palette")
    elif item_anchor_type == "identity":
        profile_weight = 0.25
        vibe_weight = 0.20
        formality_weight = 0.20
        palette_weight = 0.15 if color_palette_weight > 0 else 0.25
        color_palette_weight = 0.10 if color_palette_weight > 0 else 0.0
        weather_weight = 0.10
        logger.debug(f"[SCORE] Item {item.get('item_id', '')[:8]} has identity anchor type - boosting profile match")

    primary_color = target_palette[0].lower() if target_palette else ""
    explicit_color_request = targets.get("explicit_color_requested", False)

    if explicit_color_request:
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

    total_weight = (
        formality_weight + vibe_weight + palette_weight + color_palette_weight + profile_weight + weather_weight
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
        formality_weight * formality_score
        + vibe_weight * vibe_score
        + palette_weight * palette_score
        + color_palette_weight * color_palette_score
        + profile_weight * profile_score
        + weather_weight * weather_score
    )

    if explicit_color_request and primary_color and primary_color not in NEUTRAL_COLORS:
        if palette_score >= 0.9:
            primary_color_multiplier = 1.2
        elif palette_score >= 0.6:
            primary_color_multiplier = 1.0
        else:
            primary_color_multiplier = 0.8
        base_composite = base_composite * primary_color_multiplier

    fit_multiplier = 1.0
    dial_multiplier = 1.0
    taste_multiplier = 1.0
    personalization_applied = False

    if USE_STYLING_PROFILE and user_profile:
        if user_profile.get("fit_preferences"):
            fit_multiplier = score_fit_preference(semantic, item.get("category", ""), user_profile["fit_preferences"])
            base_composite *= fit_multiplier
            personalization_applied = True

        if user_profile.get("style_dials"):
            dial_multiplier = score_dial_alignment(semantic, user_profile["style_dials"])
            base_composite *= dial_multiplier
            personalization_applied = True

        if user_profile.get("taste_profile"):
            taste_multiplier = score_taste_alignment(semantic, user_profile["taste_profile"])
            base_composite *= taste_multiplier
            personalization_applied = True

        _avoided_colors = (user_profile.get("color_preferences") or {}).get("avoids") or []
        _avoided_vibes = (user_profile.get("style_preferences") or {}).get("avoided_vibes") or []
        _item_color = (semantic.get("color") or "").lower()
        _item_vibes = {v.lower() for v in (semantic.get("vibes") or [])}
        if _item_color and any(ac.lower() in _item_color for ac in _avoided_colors):
            base_composite *= 0.88
        if _item_vibes and _item_vibes & {v.lower() for v in _avoided_vibes}:
            base_composite *= 0.90

        if user_profile.get("color_palette"):
            personalization_applied = True

    if target_weather in ["Cold", "Cool", "Hot", "Warm"]:
        weather_multiplier = 0.3 + (0.7 * weather_score)
        composite = base_composite * weather_multiplier
    else:
        composite = base_composite

    composite = max(0.0, min(1.0, composite))

    result = {
        "formality_score": round(formality_score, 3),
        "vibe_score": round(vibe_score, 3),
        "palette_score": round(palette_score, 3),
        "profile_score": round(profile_score, 3),
        "weather_score": round(weather_score, 3),
        "composite_score": round(composite, 3),
        "item_formality": item_formality,
        "item_vibes": list(item_vibes),
        "item_is_warm": item_is_warm,
        "item_is_cool": item_is_cool,
        "base_composite": round(base_composite, 3),
        "personalization_applied": personalization_applied,
    }

    if USE_STYLING_PROFILE and user_profile:
        if user_profile.get("color_palette"):
            result["color_palette_score"] = round(color_palette_score, 3)
        if user_profile.get("fit_preferences"):
            result["fit_multiplier"] = round(fit_multiplier, 3)
        if user_profile.get("style_dials"):
            result["dial_multiplier"] = round(dial_multiplier, 3)
        if user_profile.get("taste_profile"):
            result["taste_multiplier"] = round(taste_multiplier, 3)

    return result


# colors_similar moved to services/styling_profile/color_utils.py to avoid circular imports


def score_outfit_against_targets(outfit_items: list[dict], targets: dict, user_profile: dict = None) -> dict:
    """
    Score a complete outfit combination against target spec.

    Combines individual item scores and checks outfit-level coherence.
    """
    from . import FORMAL_OCCASIONS
    from .anchor import calculate_item_boldness

    if not outfit_items:
        return {"composite_score": 0.0, "error": "No items"}

    item_scores = [score_item_against_targets(item, targets, user_profile) for item in outfit_items]

    avg_formality = sum(s["formality_score"] for s in item_scores) / len(item_scores)
    avg_vibe = sum(s["vibe_score"] for s in item_scores) / len(item_scores)
    avg_palette = sum(s["palette_score"] for s in item_scores) / len(item_scores)
    avg_color_palette = sum(s.get("color_palette_score", 0.5) for s in item_scores) / len(item_scores)
    avg_profile = sum(s.get("profile_score", 0.5) for s in item_scores) / len(item_scores)
    avg_weather = sum(s.get("weather_score", 0.5) for s in item_scores) / len(item_scores)

    coherence_score = 1.0

    categories_seen = []
    _seen_top_layers = set()
    for item in outfit_items:
        category = item.get("category", "").lower()
        base_type_val = item.get("semantic_data", {}).get("base_type", "").lower()

        bottom_types = {"pants", "shorts", "skirt", "trousers", "jeans", "bottoms"}
        top_types = {"shirt", "t-shirt", "tee", "blouse", "top", "sweater", "hoodie"}
        shoe_types = {"shoes", "sneakers", "boots", "heels", "sandals", "loafers"}

        if category in bottom_types or any(bt in base_type_val for bt in bottom_types):
            if "bottom" in categories_seen:
                logger.warning("Category collision: multiple bottoms in outfit")
                coherence_score -= 0.5
            categories_seen.append("bottom")
        elif category in top_types or any(tt in base_type_val for tt in top_types):
            _item_layer = item.get("layer_position") or "_unknown"
            if item.get("_flex_from"):
                _item_layer = f"_flexed_{item['_flex_from']}"
            if "top" in categories_seen:
                if _item_layer in _seen_top_layers:
                    coherence_score -= 0.3
            categories_seen.append("top")
            _seen_top_layers.add(_item_layer)
        elif category in shoe_types or "shoes" in base_type_val:
            if "shoes" in categories_seen:
                logger.warning("Category collision: multiple shoes in outfit")
                coherence_score -= 0.5
            categories_seen.append("shoes")

    formalities = [s["item_formality"] for s in item_scores]
    formality_spread = max(formalities) - min(formalities) if len(formalities) > 1 else 0
    if formality_spread > 3:
        coherence_score -= 0.3

    tones = [item.get("semantic_data", {}).get("tone", "neutral") for item in outfit_items]
    if _ENABLE_PAIRWISE_COMPATIBILITY:
        # Per-pair tone check: penalty scales with how many pairs actually clash,
        # instead of a flat -0.2 when ANY warm+cool coexist. This stops
        # over-penalizing outfits like rust+camel+navy (1 mild clash, not a problem).
        _tone_clash_pairs = 0
        for t1, t2 in combinations(tones, 2):
            if t1 in ("warm", "cool") and t2 in ("warm", "cool") and t1 != t2:
                _tone_clash_pairs += 1
        if _tone_clash_pairs > 0:
            # Scale: 1 clash = -0.08, 2 = -0.16, 3+ = -0.24 (capped)
            _tone_penalty = min(0.24, _tone_clash_pairs * 0.08)
            coherence_score -= _tone_penalty
    else:
        # Legacy set-based fallback (1C)
        _non_neutral_tones = {t for t in tones if t and t != "neutral"}
        if _ENABLE_TONE_ALL_PAIRS and "warm" in _non_neutral_tones and "cool" in _non_neutral_tones:
            coherence_score -= 0.2

    from . import NEUTRAL_COLORS

    _colorful_vibes = {"colorful", "vibrant", "bold"}
    _target_vibes_set = {v.lower() for v in targets.get("target_vibes", [])}
    if _ENABLE_COLOR_HARMONY_PENALTY and not (_target_vibes_set & _colorful_vibes):
        _item_colors = {(item.get("semantic_data") or {}).get("color", "").lower() for item in outfit_items}
        _item_colors.discard("")
        _unique_non_neutral = {c for c in _item_colors if c not in NEUTRAL_COLORS}
        if len(_unique_non_neutral) >= 4:
            coherence_score -= 0.10
        elif len(_unique_non_neutral) >= 3:
            coherence_score -= 0.05

    _pat_keywords = {
        "graphic",
        "print",
        "logo",
        "striped",
        "stripe",
        "plaid",
        "check",
        "floral",
        "flower",
        "multicolor",
        "multi-color",
        "colorblock",
        "animal",
        "leopard",
        "camo",
        "geometric",
        "abstract",
    }
    patterns = []
    for item in outfit_items:
        sd = item.get("semantic_data", {})
        pattern = (sd.get("pattern") or "").lower()
        if not pattern or pattern in ("none", "unknown"):
            desc = (sd.get("description") or sd.get("display_name") or "").lower()
            if any(kw in desc for kw in _pat_keywords):
                pattern = "inferred_pattern"
        if pattern not in ("", "plain", "solid", "none", "unknown"):
            patterns.append(pattern)

    if len(patterns) > 1:
        coherence_score -= 0.5

    bold_color_count = 0
    bold_pattern_count = 0
    for item in outfit_items:
        dim_bold = item.get("dimensional_boldness") or calculate_item_boldness(item)
        if dim_bold.get("color", 0) >= 0.6:
            bold_color_count += 1
        if dim_bold.get("pattern", 0) >= 0.6:
            bold_pattern_count += 1

    if bold_color_count >= 2:
        coherence_score -= 0.3
    if bold_pattern_count >= 2:
        coherence_score -= 0.3

    top_fit = None
    bottom_fit = None
    for item in outfit_items:
        sd = item.get("semantic_data", {})
        fit = (sd.get("fit") or "").lower()
        layer = (item.get("layer_position") or "").lower()
        cat = (item.get("category") or "").lower()
        if layer in ("base", "mid", "outer") or cat in ("top", "tops"):
            top_fit = top_fit or fit
        elif layer in ("bottom",) or cat in ("pants", "skirt", "shorts", "bottoms"):
            bottom_fit = bottom_fit or fit

    if not top_fit or not bottom_fit:
        logger.debug(f"[SILHOUETTE] Skipped balance check — top_fit={top_fit!r}, bottom_fit={bottom_fit!r}")
    if top_fit and bottom_fit:
        loose_fits = {"loose", "oversized", "relaxed", "wide"}
        top_loose = top_fit in loose_fits
        bottom_loose = bottom_fit in loose_fits
        if top_loose and bottom_loose:
            coherence_score -= 0.25

    # --- Pairwise compatibility checks (Phase 5) ---
    if _ENABLE_PAIRWISE_COMPATIBILITY:
        # Vibe conflict: penalize item pairs whose vibes are known-incompatible.
        # Reuses the _VIBE_INCOMPATIBLE frozen-set map (32 pairs like sporty↔elegant).
        def _get_vibes_lower(item):
            vibes = (item.get("semantic_data") or {}).get("vibes", [])
            if isinstance(vibes, str):
                vibes = [vibes]
            return {v.lower() for v in (vibes or [])}

        _vibe_conflict_count = 0
        for item_a, item_b in combinations(outfit_items, 2):
            vibes_a, vibes_b = _get_vibes_lower(item_a), _get_vibes_lower(item_b)
            if any(frozenset({va, vb}) in _VIBE_INCOMPATIBLE for va in vibes_a for vb in vibes_b):
                _vibe_conflict_count += 1
        if _vibe_conflict_count > 0:
            _vibe_penalty = min(0.30, _vibe_conflict_count * 0.15)
            coherence_score -= _vibe_penalty

        # Formality outlier: flag items that clash with >50% of their outfit partners.
        # Catches [5,5,5,2] where spread=3 doesn't trigger the spread penalty but the
        # formality-2 item is clearly wrong.
        for _i, _form_i in enumerate(formalities):
            _clash_count = sum(1 for _j, _form_j in enumerate(formalities) if _i != _j and abs(_form_i - _form_j) >= 3)
            if len(formalities) > 1 and _clash_count > len(formalities) / 2:
                coherence_score -= 0.10

    _statement_count = 0
    for _item in outfit_items:
        _dim_bold = _item.get("dimensional_boldness")
        if not _dim_bold:
            logger.debug(f"[FOCAL_POINT] Boldness fallback for item {_item.get('item_id', '?')}")
            _dim_bold = calculate_item_boldness(_item)
        _overall_bold = (
            _dim_bold.get("color", 0) * 0.35
            + _dim_bold.get("pattern", 0) * 0.30
            + _dim_bold.get("silhouette", 0) * 0.20
            + _dim_bold.get("material", 0) * 0.15
        )
        if _overall_bold >= 0.6:
            _statement_count += 1

    if _statement_count == 1:
        coherence_score += 0.05

    if _ENABLE_COHERENCE_REWARDS:
        _fitted_fits = {"fitted", "slim", "tailored", "skinny"}
        _wide_fits = {"wide", "oversized", "relaxed", "loose", "baggy"}
        if top_fit and bottom_fit:
            _has_fitted = top_fit in _fitted_fits or bottom_fit in _fitted_fits
            _has_wide = top_fit in _wide_fits or bottom_fit in _wide_fits
            if _has_fitted and _has_wide:
                coherence_score += 0.08

        _explicit_tones = [t for t in tones if t and t != "neutral"]
        if len(_explicit_tones) >= 3 and len(set(_explicit_tones)) == 1:
            coherence_score += 0.06

        if any(
            (item.get("layer_position") or "").lower() == "accent"
            or (item.get("category") or "").lower() in ("accessories", "bag")
            for item in outfit_items
        ):
            coherence_score += 0.05

    coherence_score = max(0.0, coherence_score)

    avg_item_composite = sum(s["composite_score"] for s in item_scores) / len(item_scores)
    final_composite = (0.7 * avg_item_composite) + (0.3 * coherence_score)

    _weather = targets.get("weather", "Mild")
    _formality = targets.get("target_formality", 5)
    _occasion = targets.get("occasion", "default")

    _expected_slots = {"base", "bottom", "feet"}
    if _weather in ("Cool", "Cold"):
        _expected_slots.add("outer")
    if _formality >= 7 or _occasion in FORMAL_OCCASIONS:
        _expected_slots.add("accent")

    _filled_slots = set()
    for _item in outfit_items:
        _lp = _item.get("layer_position", "")
        if _lp:
            _filled_slots.add(_lp)
        if _lp == "full":
            _filled_slots.update({"base", "bottom"})

    _missing_expected = _expected_slots - _filled_slots
    if _missing_expected:
        _completeness_mult = max(0.85, 1.0 - 0.05 * len(_missing_expected))
        final_composite *= _completeness_mult

    result = {
        "item_scores": item_scores,
        "avg_formality_score": round(avg_formality, 3),
        "avg_vibe_score": round(avg_vibe, 3),
        "avg_palette_score": round(avg_palette, 3),
        "avg_profile_score": round(avg_profile, 3),
        "avg_weather_score": round(avg_weather, 3),
        "coherence_score": round(coherence_score, 3),
        "composite_score": round(final_composite, 3),
        "formality_spread": formality_spread,
        "personalization_applied": any(s.get("personalization_applied") for s in item_scores),
    }

    if result["personalization_applied"]:
        result["avg_color_palette_score"] = round(avg_color_palette, 3)

    return result


async def score_outfits_batch(
    candidates: list[dict],
    occasion: str,
    season: str,
    weather: str,
    targets: dict | None = None,
    user_profile: dict | None = None,
    model: str = "gpt-4o-mini",
) -> list[dict]:
    """
    Score multiple outfit candidates in a single OpenAI API call.

    Default model is gpt-4o-mini. Production call sites in core.py explicitly
    pass OUTFIT_SCORING_MODEL (which also defaults to gpt-4o-mini via env var),
    so this default is a defensive fallback — no behavior change in practice.
    Historical default was "gpt-4o" which was a landmine for future callers.
    """
    from . import get_openai_client

    if not candidates:
        return []

    logger.info(f"Batch scoring {len(candidates)} outfits in single OpenAI call")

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

    try:
        import tiktoken as _tiktoken

        _enc = _tiktoken.encoding_for_model(model)
    except Exception:
        _enc = None

    try:
        import time

        _input_tokens = len(_enc.encode(prompt)) if _enc else len(prompt) // 4

        _token_budget = min(1800, 100 + len(candidates) * _BATCH_TOKENS_PER_CANDIDATE)
        client = get_openai_client()
        _call2_start = time.time()

        try:
            result = await asyncio.wait_for(
                client.analyze_with_text_async(
                    prompt,
                    max_tokens=_token_budget,
                    temperature=0.3,
                    model=model,
                ),
                timeout=_LLM_SCORING_TIMEOUT,
            )
        except TimeoutError:
            logger.warning(
                f"[CALL2_TIMEOUT] LLM scoring timed out after {_LLM_SCORING_TIMEOUT}s for "
                f"{len(candidates)} candidates, deterministic fallback"
            )
            quality_logger.info(
                json.dumps(
                    {
                        "metric": "batch_score_fallback",
                        "trigger": "timeout",
                        "candidates": len(candidates),
                        "model": model,
                    }
                )
            )
            for _to in candidates:
                _tc = _to.get("target_scores", {}).get("composite_score", 0.5)
                _to["openai_score"] = _tc * 10
                _to["score"] = round(_tc * 10, 1)
                _to["reasoning"] = ""
                _to["strengths"] = []
                _to["improvements"] = []
                _to["llm_skipped"] = True
                _to["llm_sub_scores"] = {
                    "occasion_fit": None,
                    "color_harmony": None,
                    "style_coherence": None,
                }
            return candidates

        _call2_elapsed = time.time() - _call2_start

        _output_text = str(result)
        _output_tokens = len(_enc.encode(_output_text)) if _enc else len(_output_text) // 4

        _finish_reason = result.pop("_finish_reason", "unknown") if isinstance(result, dict) else "unknown"

        logger.info(
            f"[CALL2_PERF] model={model} input_tokens={_input_tokens} "
            f"output_tokens={_output_tokens} "
            f"api_time={_call2_elapsed:.2f}s "
            f"finish_reason={_finish_reason} "
            f"candidates={len(candidates)}"
        )

        scores = None

        if _finish_reason == "length":
            logger.warning(
                f"[CALL2_TRUNCATED] Response truncated: {len(candidates)} candidates, "
                f"budget={_token_budget}, output_tokens={_output_tokens}"
            )
            quality_logger.info(
                json.dumps(
                    {
                        "metric": "batch_score_fallback",
                        "trigger": "truncation",
                        "candidates": len(candidates),
                        "token_budget": _token_budget,
                        "output_tokens": _output_tokens,
                        "model": model,
                    }
                )
            )
            scores = _try_parse_partial_scores(result, len(candidates))
            if scores:
                logger.warning(f"[CALL2_TRUNCATED] Recovered {len(scores)}/{len(candidates)} scores")
            else:
                logger.warning("[CALL2_TRUNCATED] No scores recoverable, deterministic fallback")
                return _apply_deterministic_scores(candidates, targets or {})

        if scores is None:
            if isinstance(result, list):
                scores = result
            elif isinstance(result, dict) and "response" in result:
                response_text = result["response"]
                json_match = _re.search(r"```json\s*\n(.*?)\n```", response_text, _re.DOTALL)
                if json_match:
                    scores = json.loads(json_match.group(1))
                else:
                    scores = json.loads(response_text)
            else:
                scores = result

        scored_outfits = []
        for i, candidate in enumerate(candidates):
            score_data = None
            for s in scores:
                if s.get("outfit_number") == i + 1:
                    score_data = s
                    break

            if score_data:
                scored_outfits.append(
                    {
                        **candidate,
                        "openai_score": score_data.get("score", 5.0),
                        "score": score_data.get("score", 5.0),
                        "reasoning": score_data.get("reasoning", "No reasoning provided"),
                        "strengths": score_data.get("strengths", []),
                        "improvements": score_data.get("improvements", []),
                        "llm_sub_scores": {
                            "occasion_fit": score_data.get("occasion_fit"),
                            "color_harmony": score_data.get("color_harmony"),
                            "style_coherence": score_data.get("style_coherence"),
                        },
                    }
                )
            else:
                logger.warning(f"Could not find score for outfit {i + 1}, using deterministic fallback")
                scored_outfits.append(_apply_deterministic_scores([candidate], targets or {})[0])

        logger.info(f"Successfully batch scored {len(scored_outfits)} outfits")
        return scored_outfits

    except Exception as e:
        logger.error(f"Batch scoring failed: {e}", exc_info=True)
        quality_logger.info(
            json.dumps(
                {
                    "metric": "batch_score_fallback",
                    "trigger": "exception",
                    "error_type": type(e).__name__,
                    "error": str(e)[:200],
                    "candidates": len(candidates),
                    "model": model,
                }
            )
        )
        return _apply_deterministic_scores(candidates, targets or {})
