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

# Per-aesthetic color palettes — 20% of the composite score weight.
# Each palette reflects the natural color DNA of the aesthetic so scoring
# differentiates personas instead of giving everyone the same palette.
_AESTHETIC_PALETTES: dict[str, list[str]] = {
    "minimalist": ["black", "white", "gray", "cream", "navy"],
    "streetwear": ["black", "white", "olive", "gray", "red"],
    "classic": ["navy", "white", "khaki", "burgundy", "gray"],
    "bohemian": ["brown", "cream", "olive", "rust", "terracotta"],
    "edgy": ["black", "white", "gray", "red", "silver"],
    "preppy": ["navy", "white", "pink", "green", "khaki"],
    "athleisure": ["black", "gray", "white", "navy", "neon"],
    "rugged": ["brown", "olive", "khaki", "navy", "charcoal"],
    "smart-casual": ["navy", "white", "gray", "charcoal", "cream"],
}

_DEFAULT_PALETTE = ["navy", "white", "gray", "olive", "black"]

# Aesthetic adjacency — which aesthetics share enough DNA that items
# from one can work in outfits targeting the other. Used for:
#   1. Mild boost instead of full penalty in scoring
#   2. Style stretch rotation — push users toward adjacent aesthetics
# Style stretch: every Nth outfit in a batch uses an adjacent aesthetic
# to gently push the user outside their comfort zone.
_STYLE_STRETCH_INTERVAL = 5  # Every 5th outfit is a stretch
_STYLE_STRETCH_MIN_BATCH = 4  # Don't stretch in tiny batches

_AESTHETIC_ADJACENCY: dict[str, set[str]] = {
    "minimalist": {"classic", "smart-casual"},
    "streetwear": {"edgy", "athleisure"},
    "classic": {"preppy", "smart-casual", "minimalist"},
    "bohemian": {"rugged"},
    "edgy": {"streetwear", "rugged"},
    "preppy": {"classic", "smart-casual"},
    "athleisure": {"streetwear", "rugged"},
    "rugged": {"edgy", "athleisure", "bohemian"},
    "smart-casual": {"classic", "preppy", "minimalist"},
}


def _pick_stretch_aesthetic(user_aesthetics: list[str]) -> str | None:
    """
    Pick an adjacent aesthetic for the style stretch slot.

    Collects all adjacencies for the user's aesthetics, removes the user's
    own aesthetics, and picks one at random. Returns None if no adjacencies
    exist (caller falls back to user's own aesthetics).
    """
    user_set = set(a.lower() for a in user_aesthetics)
    adjacent: set[str] = set()
    for a in user_set:
        adjacent |= _AESTHETIC_ADJACENCY.get(a, set())
    # Remove the user's own aesthetics — stretch means something new
    adjacent -= user_set
    if not adjacent:
        return None
    return random.choice(sorted(adjacent))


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


# Formality adjustments for context words in rotation prompts.
# Checked in order — first match wins. "smart casual" before "casual"
# so "classic smart casual" gets +1, not -1.
_CONTEXT_FORMALITY_ADJUSTMENTS: list[tuple[str, int]] = [
    ("smart casual", +1),
    ("date night", +2),
    ("night out", +2),
    ("elevated", +2),
    ("relaxed", -1),
    ("casual", -1),
    ("sporty", -1),
]


# Inverted index: rotation prompt → aesthetic. O(1) lookup instead of
# iterating every (aesthetic, variants) pair per prompt.
_PROMPT_TO_AESTHETIC: dict[str, str] = {
    prompt: aesthetic
    for aesthetic, variants in _AESTHETIC_ROTATIONS.items()
    for prompt in variants
}


def _identify_aesthetic_from_prompt(
    prompt: str,
    user_aesthetics: list[str] | None,
) -> str | None:
    """
    Identify which aesthetic a rotation prompt belongs to.

    Checks exact match first, then user aesthetics in prompt,
    then known aesthetic names in prompt (for generic fallback prompts).
    """
    exact = _PROMPT_TO_AESTHETIC.get(prompt)
    if exact:
        return exact

    prompt_lower = prompt.lower()
    for a in (user_aesthetics or []):
        if a.lower() in prompt_lower:
            return a.lower()

    for a in _AESTHETIC_ROTATIONS:
        if a in prompt_lower:
            return a

    return None


def _pick_targets_for_rotation(
    index: int,
    user_aesthetics: list[str] | None = None,
    rotations: list[str] | None = None,
) -> dict:
    """
    Pick a target spec for this rotation index. Personalizes based on user's
    aesthetics from style_dna when available.

    Does NOT use FAST_PATH_TARGETS — those are designed for user-typed
    occasion strings where substring matching is appropriate. Inspo rotation
    prompts like "classic casual" or "sporty street casual" all contain
    "casual", which would collapse every persona to identical generic targets.
    Instead, identifies the aesthetic from rotation ownership and derives
    targets from the aesthetic-specific maps.

    `rotations` can be passed to avoid rebuilding the same rotation list
    per outfit in a batch (see `create_inspo_outfits`).
    """
    if rotations is None:
        rotations = _build_personalized_rotations(user_aesthetics or [])
    prompt = rotations[index % len(rotations)]

    # Identify the aesthetic driving this prompt
    aesthetic = _identify_aesthetic_from_prompt(prompt, user_aesthetics)

    vibes = _AESTHETIC_VIBES.get(aesthetic, ["casual", "relaxed"])
    formality = _AESTHETIC_FORMALITY.get(aesthetic, 4)

    # Apply formality adjustment based on context words in the prompt.
    # Creates variety within an aesthetic: "relaxed streetwear" (formality 2)
    # vs "elevated street style" (formality 5).
    prompt_lower = prompt.lower()
    for context, adj in _CONTEXT_FORMALITY_ADJUSTMENTS:
        if context in prompt_lower:
            formality = max(1, min(10, formality + adj))
            break

    return {
        "target_formality": formality,
        "target_vibes": vibes,
        "target_palette": _AESTHETIC_PALETTES.get(aesthetic, _DEFAULT_PALETTE),
        "risk_tolerance": 0.3,
        "occasion": "casual",
        "season": "All seasons",
        "weather": "Mild",
        "anchor_category": None,
        "anchor_confidence": 0.0,
        "anchor_reason": "",
        "explicit_color_requested": False,
        "_inspo_prompt": prompt,
        "_aesthetic": aesthetic,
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
    user_aesthetics: list[str] | None = None,
) -> list[dict]:
    """
    Score every item in the pool against targets + aesthetic alignment.

    Base scoring (formality/vibes/palette) comes from the shared
    score_item_against_targets(). On top of that, inspo adds an aesthetic
    alignment bonus: items whose tagger-assigned aesthetic matches the
    user's preferred aesthetics get a boost, mismatches get a penalty.

    This is what makes a streetwear user's feed look different from a
    minimalist user's — same catalog, different scores.
    """
    target_aesthetics = set(a.lower() for a in (user_aesthetics or []))

    for item in pool:
        scores = score_item_against_targets(item, targets, user_profile)
        item["target_score"] = scores
        item["composite_score"] = scores.get("composite_score", 0.0)

        boldness = calculate_item_boldness(item)
        item["dimensional_boldness"] = boldness
        item["boldness"] = get_overall_boldness(boldness)

        # Aesthetic alignment: the key differentiator between personas.
        # Without this, all personas score items similarly because the
        # base scoring only checks formality/vibes/palette.
        #
        # Symmetric: +0.20 match, -0.20 mismatch, +0.05 adjacent.
        # Adjacent aesthetics (streetwear↔edgy, classic↔preppy) share
        # enough DNA that their items shouldn't be penalized as hard.
        if target_aesthetics:
            item_aesthetic = (item.get("style") or "").lower()
            if item_aesthetic in target_aesthetics:
                item["composite_score"] += 0.20
                item["_aesthetic_boost"] = 0.20
            elif item_aesthetic:
                # Check if this item's aesthetic is adjacent to any target
                adjacent = any(
                    item_aesthetic in _AESTHETIC_ADJACENCY.get(ta, set())
                    for ta in target_aesthetics
                )
                if adjacent:
                    item["composite_score"] += 0.05
                    item["_aesthetic_boost"] = 0.05
                else:
                    item["composite_score"] -= 0.20
                    item["_aesthetic_boost"] = -0.20

    pool.sort(key=lambda x: x.get("composite_score", 0.0), reverse=True)
    return pool


def _pick_anchor(
    pool: list[dict],
    targets: dict,
    used_anchor_ids: set[str],
    user_aesthetics: list[str] | None = None,
) -> dict | None:
    """
    Pick the best anchor item from the pool.

    Anchor selection priorities:
      1. Filter to target category (if determinable from prompt)
      2. Among candidates, prefer items matching user aesthetics
      3. Rank by boldness within aesthetic-matching set
      4. Fall back to full candidate set if no aesthetic matches exist

    The anchor is the "hero" piece of the outfit — it should match the
    user's taste. A Rockstar graphic tee should not anchor a Classic
    persona's outfit even if it's the boldest item in the catalog.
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

    # Prefer items whose aesthetic matches the user's preferences.
    # A classic user should anchor on a polo or oxford, not a graphic tee.
    target_aesthetics = set(a.lower() for a in (user_aesthetics or []))
    if target_aesthetics:
        aesthetic_matches = [
            c for c in candidates
            if (c.get("style") or "").lower() in target_aesthetics
        ]
        if aesthetic_matches:
            candidates = aesthetic_matches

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


# Core layers used for outfit dedup — accessories and outerwear don't
# count because swapping a jacket doesn't make it a "different outfit."
_CORE_LAYERS = frozenset({"base", "bottom", "feet"})


def _get_core_item_ids(outfit_items: list[dict]) -> set[str]:
    """Extract item IDs for core layers (top, bottom, shoes)."""
    return {
        item["item_id"]
        for item in outfit_items
        if item.get("layer_position") in _CORE_LAYERS
    }


def _outfit_too_similar(
    candidate: list[dict],
    existing_outfits: list[dict],
) -> bool:
    """
    Check if a candidate outfit is too similar to any existing outfit.

    Rule: at least 1 core item (top/bottom/shoes) must differ.
    Same hoodie + different pants = OK (1 core item different).
    Same hoodie + same pants + different shoes = OK.
    Same hoodie + same pants + same shoes = too similar.
    """
    candidate_core = _get_core_item_ids(candidate)
    if not candidate_core:
        return False

    for existing in existing_outfits:
        existing_core = _get_core_item_ids(existing["items"])
        shared = candidate_core & existing_core
        # If ALL core items are the same, it's too similar
        if shared == candidate_core and shared == existing_core:
            return True

    return False


def _spread_similar_outfits(outfits: list[dict]) -> list[dict]:
    """
    Reorder outfits so similar ones aren't adjacent in the feed.

    Two outfits that share 2+ core items shouldn't appear back-to-back.
    Uses greedy placement: for each slot, pick the outfit least similar
    to the previous one. Preserves rough score ordering.
    """
    if len(outfits) <= 2:
        return outfits

    # Start with the highest-scoring outfit
    result = [outfits[0]]
    remaining = list(outfits[1:])

    while remaining:
        prev_core = _get_core_item_ids(result[-1]["items"])
        # Score each remaining outfit by how different it is from previous
        best_idx = 0
        best_diff = -1
        for idx, outfit in enumerate(remaining):
            outfit_core = _get_core_item_ids(outfit["items"])
            diff_count = len(outfit_core - prev_core) + len(prev_core - outfit_core)
            if diff_count > best_diff:
                best_diff = diff_count
                best_idx = idx
        result.append(remaining.pop(best_idx))

    return result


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

    # Build rotations once per batch — they're constant across the N outfits.
    # Stretch outfits get their own single-element rotation built inline.
    primary_rotations = _build_personalized_rotations(user_aesthetics or [])

    for i in range(count):
        # Style stretch: every Nth outfit targets an adjacent aesthetic
        # to push the user slightly outside their comfort zone (the
        # "Challenge" step in the Taste Loop). Swipe data feeds back —
        # liked stretches expand the user's taste graph over time.
        is_stretch = (
            user_aesthetics
            and count >= _STYLE_STRETCH_MIN_BATCH
            and i > 0
            and i % _STYLE_STRETCH_INTERVAL == _STYLE_STRETCH_INTERVAL - 1
        )

        if is_stretch:
            stretch_aesthetic = _pick_stretch_aesthetic(user_aesthetics)
            effective_aesthetics = [stretch_aesthetic] if stretch_aesthetic else user_aesthetics
            rotations = _build_personalized_rotations(effective_aesthetics or [])
        else:
            effective_aesthetics = user_aesthetics
            rotations = primary_rotations

        # Style rotation: personalized by user_aesthetics when available
        if occasion:
            targets = FAST_PATH_TARGETS.get(
                occasion,
                _pick_targets_for_rotation(0, effective_aesthetics, rotations=rotations),
            )
            targets = {**targets, "_inspo_prompt": occasion}
        else:
            targets = _pick_targets_for_rotation(i, effective_aesthetics, rotations=rotations)

        if is_stretch and stretch_aesthetic:
            targets["_is_stretch"] = True
            targets["_stretch_from"] = user_aesthetics
            targets["_stretch_to"] = stretch_aesthetic

        # Score the full pool against this rotation's targets
        scored_pool = _score_pool([{**item} for item in pool], targets, user_profile, effective_aesthetics)

        # Apply swipe feedback — nudge scores based on past likes/dislikes
        if swipe_feedback:
            scored_pool = _apply_swipe_feedback(scored_pool, swipe_feedback)
            scored_pool.sort(key=lambda x: x.get("composite_score", 0.0), reverse=True)

        # Pick anchor (rotate — don't reuse anchors across batch)
        anchor = _pick_anchor(scored_pool, targets, used_anchor_ids, effective_aesthetics)
        if anchor is None:
            logger.info(f"inspo: no more anchors available at rotation {i}")
            break
        used_anchor_ids.add(anchor["item_id"])

        # Build outfit around anchor
        outfit_items = _build_outfit_around_anchor(anchor, scored_pool, targets, set())
        if outfit_items is None:
            continue

        # Dedup: at least 1 core item (top/bottom/shoes) must differ from
        # every previous outfit in the batch. Same hoodie + different pants
        # is fine. Same hoodie + same pants + same shoes is too close.
        if outfits and _outfit_too_similar(outfit_items, outfits):
            logger.debug(f"inspo: outfit {i} too similar to existing, skipping")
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

    # Sort so similar outfits aren't adjacent in the feed. Two outfits
    # that share 2 of 3 core items are fine if separated by other outfits.
    outfits = _spread_similar_outfits(outfits)
    logger.info(
        f"inspo: generated {len(outfits)}/{count} outfits from {len(pool)} items "
        f"(scores: {[round(o['score'], 3) for o in outfits]})"
    )
    return outfits
