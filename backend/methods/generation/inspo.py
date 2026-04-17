"""
Inspo outfit generation — builds styled outfits from a pre-built item pool.

Composes the same building blocks as create_outfit (scoring, anchor detection,
target inference) but with orchestration tailored to inspo feed needs:
  - Batch generation (N outfits per request for feed variety)
  - Style rotation across the batch (different anchor/aesthetic per outfit)
  - Source-agnostic pool (product_library, closet, or hybrid)
  - No minimum closet size gate (works with catalog-only pools)
  - No outfit history dependency (new users have none)

Sub-functions reused from the generation pipeline:
  - infer_outfit_targets / FAST_PATH_TARGETS — structured target spec
  - determine_anchor — anchor category selection
  - calculate_item_boldness — boldness scoring for anchor ranking
  - score_item_against_targets — per-item deterministic scoring
  - score_outfit_against_targets — per-outfit composition scoring
  - score_outfits_batch — LLM final ranking (optional)
"""

from __future__ import annotations

import logging
import random
from typing import Any

import numpy as np

from .anchor import calculate_item_boldness, determine_anchor, get_overall_boldness
from .scoring import score_item_against_targets, score_outfit_against_targets
from .targets import FAST_PATH_TARGETS

logger = logging.getLogger(__name__)

# ============================================================================
# Pool adapter: product_library row → generation item shape
# ============================================================================

# product_library.category → generation layer_position
_CATEGORY_TO_LAYER: dict[str, str] = {
    "top": "base",
    "outerwear": "outer",
    "dress": "full",
    "pants": "bottom",
    "shorts": "bottom",
    "skirt": "bottom",
    "shoes": "feet",
    "accessories": "accent",
    "bag": "accent",
    "hat": "accent",
}

# Rough color→tone mapping for items that don't have explicit tone
_WARM_COLORS = frozenset({
    "red", "orange", "yellow", "gold", "coral", "salmon", "peach",
    "rust", "burgundy", "maroon", "tan", "camel", "brown", "terracotta",
})
_COOL_COLORS = frozenset({
    "blue", "navy", "teal", "cyan", "mint", "lavender", "purple",
    "violet", "indigo", "slate",
})


def _infer_tone(color: str) -> str:
    c = color.lower().strip()
    if c in _WARM_COLORS:
        return "warm"
    if c in _COOL_COLORS:
        return "cool"
    return "neutral"


def _infer_base_type(category: str, name: str) -> str:
    """Best-effort base_type from product name. Used by boldness scoring."""
    name_lower = (name or "").lower()
    cat = (category or "").lower()
    if cat == "top":
        if "hoodie" in name_lower or "sweatshirt" in name_lower:
            return "hoodie"
        if "blazer" in name_lower:
            return "blazer"
        if "polo" in name_lower:
            return "polo"
        if "button" in name_lower or "oxford" in name_lower:
            return "button_down"
        if "sweater" in name_lower or "knit" in name_lower:
            return "sweater"
        return "tee"
    if cat == "pants":
        if "jean" in name_lower or "denim" in name_lower:
            return "jeans"
        if "chino" in name_lower:
            return "chinos"
        if "jogger" in name_lower or "sweat" in name_lower:
            return "joggers"
        return "trousers"
    if cat == "shoes":
        if "sneaker" in name_lower or "trainer" in name_lower:
            return "sneakers"
        if "boot" in name_lower:
            return "boots"
        if "loafer" in name_lower:
            return "loafers"
        if "sandal" in name_lower:
            return "sandals"
        return "shoes"
    if cat == "outerwear":
        if "jacket" in name_lower:
            return "jacket"
        if "coat" in name_lower:
            return "coat"
        return "outerwear"
    return cat


def product_to_generation_item(row: dict) -> dict:
    """
    Convert a product_library row (from discover_candidates or direct DB read)
    into the item shape that generation scoring functions expect.

    The row can come from either:
      - discovery.py's _normalize_library_row (has 'id', 'attributes', etc.)
      - direct product_library SQL read

    Missing fields are filled with safe defaults so scoring doesn't crash.
    """
    attrs = row.get("attributes") or {}
    colors = attrs.get("colors") or []
    primary_color = colors[0] if colors else (row.get("color") or "unknown")
    category = (row.get("category") or "unknown").lower()

    return {
        "item_id": str(row.get("id") or row.get("item_id", "")),
        "category": category,
        "layer_position": _CATEGORY_TO_LAYER.get(category, "base"),
        "color": primary_color,
        "style": attrs.get("aesthetic") or row.get("style") or "unknown",
        "subcategory": row.get("subcategory"),
        "image_embedding": row.get("image_embedding"),
        "semantic_data": {
            "formality": attrs.get("formality", 5),
            "vibes": attrs.get("vibe") or [],
            "color": primary_color,
            "tone": _infer_tone(primary_color),
            "base_type": _infer_base_type(category, row.get("name", "")),
            "pattern": attrs.get("pattern") or "solid",
            "season": attrs.get("season") or ["all"],
            "colors": colors,
        },
        # Extra fields for collage rendering / commerce (passed through, not
        # consumed by generation scoring)
        "name": row.get("name"),
        "brand": row.get("brand"),
        "price": row.get("price"),
        "image_url": row.get("image_url"),
        "affiliate_url": row.get("affiliate_url"),
        "merchant": row.get("merchant"),
        "source": row.get("source", "product_library"),
        "shoppable": True,
    }


# ============================================================================
# Inspo orchestration
# ============================================================================

# Generic rotation prompts — used as FALLBACK when the user has no style_dna.
_GENERIC_ROTATION_PROMPTS = [
    "casual weekend outfit",
    "smart casual dinner",
    "relaxed streetwear",
    "clean minimalist look",
    "sporty athleisure",
    "elevated everyday outfit",
    "date night outfit",
    "preppy weekend brunch",
]

# Aesthetic → rotation variants. When a user's style_dna says "streetwear",
# we rotate through streetwear-flavored prompts instead of generic ones.
_AESTHETIC_ROTATIONS: dict[str, list[str]] = {
    "minimalist": ["clean minimalist casual", "minimalist smart casual", "minimalist elevated everyday", "minimalist monochrome"],
    "streetwear": ["relaxed streetwear", "elevated street style", "sporty street casual", "streetwear layered look"],
    "classic": ["classic casual", "classic smart casual", "classic date night", "classic preppy weekend"],
    "bohemian": ["bohemian casual", "boho relaxed weekend", "bohemian layered look", "boho elevated everyday"],
    "edgy": ["edgy casual", "edgy night out", "edgy smart casual", "edgy monochrome"],
    "preppy": ["preppy weekend brunch", "preppy smart casual", "preppy elevated everyday", "preppy date night"],
    "athleisure": ["sporty athleisure", "athleisure elevated", "sporty casual weekend", "athleisure smart casual"],
    "rugged": ["rugged casual", "rugged outdoor", "rugged elevated weekend", "rugged layered look"],
    "smart-casual": ["smart casual dinner", "smart casual date", "smart casual weekend", "smart casual elevated"],
}

# Vibe words → target_vibes mapping for aesthetic-derived prompts.
_AESTHETIC_VIBES: dict[str, list[str]] = {
    "minimalist": ["clean", "structured", "subdued"],
    "streetwear": ["casual", "bold", "relaxed"],
    "classic": ["polished", "elegant", "structured"],
    "bohemian": ["relaxed", "earthy", "playful"],
    "edgy": ["edgy", "bold", "monochrome"],
    "preppy": ["polished", "clean", "structured"],
    "athleisure": ["sporty", "casual", "relaxed"],
    "rugged": ["earthy", "casual", "relaxed"],
    "smart-casual": ["polished", "casual", "clean"],
}

_AESTHETIC_FORMALITY: dict[str, int] = {
    "minimalist": 5,
    "streetwear": 3,
    "classic": 6,
    "bohemian": 3,
    "edgy": 4,
    "preppy": 5,
    "athleisure": 2,
    "rugged": 3,
    "smart-casual": 5,
}


def _build_personalized_rotations(user_aesthetics: list[str]) -> list[str]:
    """
    Build rotation prompts from the user's top aesthetics. If the user likes
    [streetwear, minimalist], we interleave streetwear and minimalist variants
    so the feed shows both in alternating fashion.
    """
    if not user_aesthetics:
        return _GENERIC_ROTATION_PROMPTS

    prompts: list[str] = []
    aesthetic_queues = []
    for aesthetic in user_aesthetics[:3]:  # Cap at 3 aesthetics
        variants = _AESTHETIC_ROTATIONS.get(aesthetic.lower())
        if variants:
            aesthetic_queues.append(list(variants))

    if not aesthetic_queues:
        return _GENERIC_ROTATION_PROMPTS

    # Round-robin interleave: [street1, mini1, street2, mini2, ...]
    max_len = max(len(q) for q in aesthetic_queues)
    for i in range(max_len):
        for q in aesthetic_queues:
            if i < len(q):
                prompts.append(q[i])

    return prompts


def _pick_targets_for_rotation(
    index: int,
    user_aesthetics: list[str] | None = None,
) -> dict:
    """
    Pick a target spec for this rotation index. Personalizes based on user's
    aesthetics from style_dna when available.
    """
    rotations = _build_personalized_rotations(user_aesthetics or [])
    prompt = rotations[index % len(rotations)]

    # Try fast-path first (deterministic, no LLM cost)
    for key, targets in FAST_PATH_TARGETS.items():
        if key in prompt:
            return {**targets, "_inspo_prompt": prompt}

    # Derive targets from the aesthetic in the prompt
    aesthetic = None
    for a in (user_aesthetics or []):
        if a.lower() in prompt.lower():
            aesthetic = a.lower()
            break

    vibes = _AESTHETIC_VIBES.get(aesthetic, ["casual", "relaxed"])
    formality = _AESTHETIC_FORMALITY.get(aesthetic, 4)

    return {
        "target_formality": formality,
        "target_vibes": vibes,
        "target_palette": ["navy", "white", "gray", "olive", "black"],
        "risk_tolerance": 0.3,
        "occasion": "casual",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": None,
        "anchor_confidence": 0.0,
        "anchor_reason": "",
        "explicit_color_requested": False,
        "_inspo_prompt": prompt,
    }


# ============================================================================
# Swipe feedback — read past likes/dislikes to boost/penalize attributes
# ============================================================================


def _load_swipe_feedback(db, user_id: str, lookback: int = 30) -> dict:
    """
    Read recent swipe history and extract attribute signals.

    Returns:
        {
            "liked_aesthetics": ["streetwear", "minimalist"],
            "disliked_aesthetics": ["preppy"],
            "liked_colors": ["black", "navy"],
            "disliked_colors": ["pink"],
            "liked_formality_avg": 4.2,
            "disliked_formality_avg": 7.0,
            "total_likes": 12,
            "total_dislikes": 3,
        }
    """
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT s.direction, o.items, o.generation_context
            FROM inspo_outfit_swipes s
            JOIN inspo_outfits o ON o.id = s.outfit_id
            WHERE s.user_id = %s
              AND s.swiped_at > NOW() - INTERVAL '%s days'
            ORDER BY s.swiped_at DESC
            LIMIT 100
            """,
            (user_id, lookback),
        )
        rows = cur.fetchall()

    liked_aesthetics: list[str] = []
    disliked_aesthetics: list[str] = []
    liked_colors: list[str] = []
    disliked_colors: list[str] = []
    liked_formalities: list[float] = []
    disliked_formalities: list[float] = []

    for row in rows:
        direction = row["direction"]
        ctx = row.get("generation_context") or {}
        # Extract aesthetic from generation context or item attributes
        aesthetic = ctx.get("aesthetic")
        if aesthetic:
            if direction == "like":
                liked_aesthetics.append(aesthetic)
            else:
                disliked_aesthetics.append(aesthetic)

        # Extract from items' attributes if available
        items = row.get("items") or []
        for item in items:
            attrs = item.get("attributes") or {}
            if attrs.get("aesthetic"):
                if direction == "like":
                    liked_aesthetics.append(attrs["aesthetic"])
                else:
                    disliked_aesthetics.append(attrs["aesthetic"])
            for c in (attrs.get("colors") or []):
                if direction == "like":
                    liked_colors.append(c)
                else:
                    disliked_colors.append(c)
            f = attrs.get("formality")
            if isinstance(f, (int, float)):
                if direction == "like":
                    liked_formalities.append(float(f))
                else:
                    disliked_formalities.append(float(f))

    return {
        "liked_aesthetics": liked_aesthetics,
        "disliked_aesthetics": disliked_aesthetics,
        "liked_colors": liked_colors,
        "disliked_colors": disliked_colors,
        "liked_formality_avg": (
            sum(liked_formalities) / len(liked_formalities)
            if liked_formalities else None
        ),
        "disliked_formality_avg": (
            sum(disliked_formalities) / len(disliked_formalities)
            if disliked_formalities else None
        ),
        "total_likes": sum(1 for r in rows if r["direction"] == "like"),
        "total_dislikes": sum(1 for r in rows if r["direction"] == "dislike"),
    }


def _apply_swipe_feedback(
    pool: list[dict],
    feedback: dict,
) -> list[dict]:
    """
    Adjust composite_score in-place based on swipe feedback signals.

    Liked attributes get a boost, disliked get a penalty. Effects are
    small (±0.05-0.10) so they nudge rather than dominate — the base
    scoring still matters most.
    """
    if feedback["total_likes"] + feedback["total_dislikes"] < 3:
        return pool  # Not enough signal to act on

    # Count aesthetics to find strong signals
    from collections import Counter
    liked_aes = Counter(feedback["liked_aesthetics"])
    disliked_aes = Counter(feedback["disliked_aesthetics"])
    liked_cols = set(feedback["liked_colors"][:20])
    disliked_cols = set(feedback["disliked_colors"][:10])

    for item in pool:
        adjustment = 0.0
        attrs = item.get("semantic_data") or {}

        # Aesthetic boost/penalty
        item_aesthetic = (attrs.get("aesthetic") or item.get("style") or "").lower()
        if item_aesthetic and liked_aes.get(item_aesthetic, 0) >= 2:
            adjustment += 0.08
        if item_aesthetic and disliked_aes.get(item_aesthetic, 0) >= 2:
            adjustment -= 0.10

        # Color boost/penalty
        item_color = (attrs.get("color") or "").lower()
        if item_color in liked_cols:
            adjustment += 0.05
        if item_color in disliked_cols:
            adjustment -= 0.05

        item["composite_score"] = item.get("composite_score", 0.0) + adjustment
        if adjustment != 0:
            item["_swipe_adjustment"] = adjustment

    return pool


def _score_pool(
    pool: list[dict],
    targets: dict,
    user_profile: dict | None = None,
) -> list[dict]:
    """Score every item in the pool against targets. Returns pool sorted by composite_score DESC."""
    for item in pool:
        scores = score_item_against_targets(item, targets, user_profile)
        item["target_score"] = scores
        item["composite_score"] = scores.get("composite_score", 0.0)

        boldness = calculate_item_boldness(item)
        item["dimensional_boldness"] = boldness
        item["boldness"] = get_overall_boldness(boldness)

    pool.sort(key=lambda x: x.get("composite_score", 0.0), reverse=True)
    return pool


def _pick_anchor(
    pool: list[dict],
    targets: dict,
    used_anchor_ids: set[str],
) -> dict | None:
    """
    Pick the best anchor item from the pool.

    Anchor selection priorities:
      1. Highest boldness item NOT already used as anchor in this batch
      2. Falls back to highest composite_score if no bold items remain
      3. Returns None if pool is exhausted
    """
    # Determine which category to anchor on
    anchor_info = determine_anchor(
        targets.get("_inspo_prompt", "casual outfit"),
        targets,
    )
    anchor_category = anchor_info.get("category") if anchor_info else None

    # Filter to anchor category if specified, else consider all
    candidates = pool
    if anchor_category:
        in_cat = [i for i in pool if i["category"] == anchor_category and i["item_id"] not in used_anchor_ids]
        if in_cat:
            candidates = in_cat

    candidates = [i for i in candidates if i["item_id"] not in used_anchor_ids]
    if not candidates:
        return None

    # Pick boldest item as anchor (statement pieces make more interesting outfits)
    candidates.sort(key=lambda x: x.get("boldness", 0.0), reverse=True)
    return candidates[0]


def _pick_best_for_layer(
    layer: str,
    pool: list[dict],
    used: set[str],
    anchor_tone: str,
) -> dict | None:
    """Find the best-scoring unused item in a given layer slot."""
    candidates = [
        i for i in pool
        if i["layer_position"] == layer and i["item_id"] not in used
    ]
    if not candidates:
        return None

    for c in candidates:
        c_tone = c.get("semantic_data", {}).get("tone", "neutral")
        tone_bonus = 0.1 if c_tone == anchor_tone or c_tone == "neutral" or anchor_tone == "neutral" else 0.0
        c["_outfit_score"] = c.get("composite_score", 0.0) + tone_bonus

    candidates.sort(key=lambda x: x.get("_outfit_score", 0.0), reverse=True)
    return candidates[0]


# Minimum composite_score for optional layers to be worth adding.
# Prevents low-scoring items from dragging down the outfit.
_OPTIONAL_LAYER_FLOOR = 0.35


def _build_outfit_around_anchor(
    anchor: dict,
    pool: list[dict],
    targets: dict,
    used_item_ids: set[str],
) -> list[dict] | None:
    """
    Given an anchor item, pick complementary items for remaining slots.

    Phase 1 — Required slots: base (top), bottom (pants), feet (shoes).
    Phase 2 — Suggested layers: outer (jacket/coat), mid (sweater/cardigan).
              Only attached if the item scores above _OPTIONAL_LAYER_FLOOR
              AND improves the overall outfit score.
    Phase 3 — Optional layers: accent (accessories, bag, hat).
              Same gating as phase 2 but even more conservative.

    This mirrors create_outfit's greedy-attach strategy: build the
    required core first, then add layers that make it better.
    """
    required_layers = {"base", "bottom", "feet"}
    outfit = [anchor]
    filled = {anchor["layer_position"]}
    used = {anchor["item_id"]} | used_item_ids
    anchor_tone = anchor.get("semantic_data", {}).get("tone", "neutral")

    # Phase 1: fill required slots
    for layer in required_layers - filled:
        pick = _pick_best_for_layer(layer, pool, used, anchor_tone)
        if pick is None:
            continue
        outfit.append(pick)
        used.add(pick["item_id"])
        filled.add(layer)

    # Must have the core before considering layers
    has_full = any(i["layer_position"] == "full" for i in outfit)
    if not has_full and not filled >= {"base", "bottom", "feet"}:
        logger.debug(f"inspo: incomplete outfit, filled={filled}")
        return None

    # Compute baseline outfit score before attaching optional layers
    baseline_score = score_outfit_against_targets(outfit, targets).get("composite_score", 0.0)

    # Phase 2: suggested layers (outer, mid) — add if they improve the outfit
    suggested_layers = ["outer", "mid"]

    # Weather/formality hints: cool weather or formal occasions make outer
    # more likely to help
    target_formality = targets.get("target_formality", 5)
    weather = (targets.get("weather") or "Mild").lower()
    cool_weather = weather in ("cool", "cold", "chilly", "rainy")

    for layer in suggested_layers:
        if layer in filled:
            continue
        pick = _pick_best_for_layer(layer, pool, used, anchor_tone)
        if pick is None:
            continue
        if pick.get("composite_score", 0.0) < _OPTIONAL_LAYER_FLOOR:
            continue

        # For outerwear in warm weather + casual: skip unless it scores well
        if layer == "outer" and not cool_weather and target_formality < 6:
            if pick.get("composite_score", 0.0) < 0.55:
                continue

        # Test: does adding this layer improve the outfit?
        test_outfit = outfit + [pick]
        test_score = score_outfit_against_targets(test_outfit, targets).get("composite_score", 0.0)
        if test_score > baseline_score:
            outfit.append(pick)
            used.add(pick["item_id"])
            filled.add(layer)
            baseline_score = test_score
            logger.debug(f"inspo: attached {layer} ({pick['item_id'][:8]}), score {baseline_score:.3f}")

    # Phase 3: optional layers (accent) — conservative, only high-scoring items
    for layer in ["accent"]:
        if layer in filled:
            continue
        pick = _pick_best_for_layer(layer, pool, used, anchor_tone)
        if pick is None:
            continue
        if pick.get("composite_score", 0.0) < 0.50:
            continue
        test_outfit = outfit + [pick]
        test_score = score_outfit_against_targets(test_outfit, targets).get("composite_score", 0.0)
        if test_score > baseline_score:
            outfit.append(pick)
            used.add(pick["item_id"])
            filled.add(layer)
            baseline_score = test_score

    return outfit


def create_inspo_outfits(
    pool: list[dict],
    count: int = 5,
    user_profile: dict | None = None,
    occasion: str | None = None,
    user_aesthetics: list[str] | None = None,
    swipe_feedback: dict | None = None,
) -> list[dict[str, Any]]:
    """
    Generate N styled outfits from a pre-built item pool.

    This is the inspo feed's replacement for the stub selector. It uses
    the same scoring/anchor logic as create_outfit but operates on a
    pre-built pool (product_library + optionally closet items) instead
    of fetching from the DB.

    Args:
        pool: Items in generation item shape (use product_to_generation_item
              to convert product_library rows).
        count: Number of outfits to generate for the feed.
        user_profile: Optional user style profile (style_dials, color_palette).
        occasion: Optional occasion hint. If set, all outfits target this
                  occasion. If None, outfits rotate through different
                  aesthetics for feed variety.
        user_aesthetics: User's preferred aesthetics from style_dna (e.g.,
                  ["streetwear", "minimalist"]). Drives personalized rotation
                  prompts so a streetwear user sees streetwear-flavored outfits.
        swipe_feedback: Output of _load_swipe_feedback(). If provided, liked
                  attributes get score boosts and disliked get penalties.

    Returns:
        List of outfit dicts sorted by score DESC:
        [
            {
                "items": [item, item, ...],
                "score": float,
                "targets": {...},
                "source_mix": {"product_library": N, "closet": N},
            },
            ...
        ]
    """
    if len(pool) < 3:
        logger.warning(f"inspo: pool too small ({len(pool)} items), need at least 3")
        return []

    outfits: list[dict] = []
    used_anchor_ids: set[str] = set()

    for i in range(count):
        # Style rotation: personalized by user_aesthetics when available
        if occasion:
            targets = FAST_PATH_TARGETS.get(occasion, _pick_targets_for_rotation(0, user_aesthetics))
            targets = {**targets, "_inspo_prompt": occasion}
        else:
            targets = _pick_targets_for_rotation(i, user_aesthetics)

        # Score the full pool against this rotation's targets
        scored_pool = _score_pool([{**item} for item in pool], targets, user_profile)

        # Apply swipe feedback — nudge scores based on past likes/dislikes
        if swipe_feedback:
            scored_pool = _apply_swipe_feedback(scored_pool, swipe_feedback)
            scored_pool.sort(key=lambda x: x.get("composite_score", 0.0), reverse=True)

        # Pick anchor (rotate — don't reuse anchors across batch)
        anchor = _pick_anchor(scored_pool, targets, used_anchor_ids)
        if anchor is None:
            logger.info(f"inspo: no more anchors available at rotation {i}")
            break
        used_anchor_ids.add(anchor["item_id"])

        # Build outfit around anchor
        outfit_items = _build_outfit_around_anchor(anchor, scored_pool, targets, set())
        if outfit_items is None:
            continue

        # Score the full outfit composition
        outfit_score = score_outfit_against_targets(outfit_items, targets, user_profile)

        source_mix: dict[str, int] = {}
        for item in outfit_items:
            src = item.get("source", "unknown")
            source_mix[src] = source_mix.get(src, 0) + 1

        outfits.append({
            "items": outfit_items,
            "score": outfit_score.get("composite_score", 0.0),
            "outfit_score_detail": outfit_score,
            "targets": targets,
            "source_mix": source_mix,
            "anchor_id": anchor["item_id"],
        })

    # Sort by score descending
    outfits.sort(key=lambda o: o["score"], reverse=True)
    logger.info(
        f"inspo: generated {len(outfits)}/{count} outfits from {len(pool)} items "
        f"(scores: {[round(o['score'], 3) for o in outfits]})"
    )
    return outfits
