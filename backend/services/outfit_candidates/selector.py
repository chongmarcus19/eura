"""
Stub outfit selector.

Takes a pool of scored candidate items (output of `assemble_candidates`) and
groups them into valid outfit combinations (e.g., top + bottom + shoes).
This is placeholder logic — the REAL selector lives in `methods/generation/*`
(🔴 Marcus territory) and does proper compatibility scoring, color harmony,
formality matching, etc.

Purpose: unblock the inspo HTTP route and frontend UI before Marcus ships
real selection. When he does, the route swaps this module for his engine
with no change to the API contract.

What we DO here:
  - Group candidates by category (top, bottom, shoes, dress, outerwear, ...)
  - Prefer closet items if present in a category (reduces commerce-heavy feels)
  - Build N outfits by pairing highest-scored items across categories
  - Deduplicate within an outfit (same item can't appear twice)

What we DON'T do (Marcus):
  - Color harmony scoring
  - Formality consistency
  - Seasonal appropriateness
  - Anchor-item styling (build around a specific piece)
  - Occasion-specific selection

Output: list of outfit dicts, each with `items` (subset of input candidates)
and `score` (mean of item scores). Caller persists these via
create_inspo_outfit.
"""

from __future__ import annotations

import logging
import random
from typing import Any

logger = logging.getLogger(__name__)


# Category groups for outfit construction.
# A valid outfit needs at least ONE item from REQUIRED_CATEGORIES.
TOP_CATEGORIES = {"top", "outerwear"}
BOTTOM_CATEGORIES = {"pants", "shorts", "skirt"}
SHOE_CATEGORIES = {"shoes"}
FULL_CATEGORIES = {"dress"}
ACCESSORY_CATEGORIES = {"bag", "accessories", "hat"}

# At minimum: one top + one bottom + one shoes, OR one dress + shoes.
REQUIRED_CATEGORIES: list[set[str]] = [TOP_CATEGORIES, BOTTOM_CATEGORIES, SHOE_CATEGORIES]


def _group_by_category(candidates: list[dict]) -> dict[str, list[dict]]:
    """
    Bucket candidates by category, sorted within each bucket by score DESC.

    For ties in score (common today — product_library candidates arrive with
    score=0.0 until the real generation scorer lands), shuffle so repeated
    calls produce different outfits. Without this, the discovery SQL's
    `times_shown DESC` ordering creates a stable-sort bias that reshows the
    same items to returning users. The real selector in
    methods/generation/inspo.py (anchor-based) will replace this whole
    module — treat this as a placeholder behavior until then.
    """
    buckets: dict[str, list[dict]] = {}
    for c in candidates:
        cat = (c.get("category") or "").lower().strip()
        if not cat:
            continue
        buckets.setdefault(cat, []).append(c)
    for cat in buckets:
        random.shuffle(buckets[cat])
        buckets[cat].sort(key=lambda x: x.get("score", 0.0), reverse=True)
    return buckets


def _pick_one(
    buckets: dict[str, list[dict]],
    category_group: set[str],
    used_ids: set[str],
) -> dict | None:
    """Pick the highest-scored unused item from any category in the group."""
    best: dict | None = None
    for cat in category_group:
        for item in buckets.get(cat, []):
            if str(item["id"]) in used_ids:
                continue
            if best is None or item.get("score", 0.0) > best.get("score", 0.0):
                best = item
    return best


def select_outfits(
    candidates: list[dict],
    count: int = 5,
    allow_dress_outfit: bool = True,
) -> list[dict[str, Any]]:
    """
    Build up to `count` outfits from a candidate pool.

    Each outfit is either:
      - top + bottom + shoes (+ optional accessories/outerwear), OR
      - dress + shoes (if `allow_dress_outfit=True`)

    Returns a list of outfit dicts:
        {
            "items": [candidate, candidate, ...],
            "score": mean of item scores,
            "source_mix": {"closet": N, "product_library": N, "mart": N}
        }

    Returns fewer than `count` if the candidate pool is too thin to build
    more valid outfits.
    """
    buckets = _group_by_category(candidates)
    outfits: list[dict] = []
    used_item_ids: set[str] = set()

    # Pass 1: build outfits using dresses first (if enabled)
    if allow_dress_outfit:
        for _ in range(count):
            dress = _pick_one(buckets, FULL_CATEGORIES, used_item_ids)
            if dress is None:
                break
            shoes = _pick_one(buckets, SHOE_CATEGORIES, used_item_ids)
            if shoes is None:
                break

            items = [dress, shoes]
            # Optional accessory
            accessory = _pick_one(buckets, ACCESSORY_CATEGORIES, used_item_ids)
            if accessory is not None:
                items.append(accessory)
                used_item_ids.add(str(accessory["id"]))

            used_item_ids.add(str(dress["id"]))
            used_item_ids.add(str(shoes["id"]))
            outfits.append(_build_outfit(items))
            if len(outfits) >= count:
                return outfits

    # Pass 2: top + bottom + shoes combos
    while len(outfits) < count:
        top = _pick_one(buckets, TOP_CATEGORIES, used_item_ids)
        bottom = _pick_one(buckets, BOTTOM_CATEGORIES, used_item_ids)
        shoes = _pick_one(buckets, SHOE_CATEGORIES, used_item_ids)

        if top is None or bottom is None or shoes is None:
            # Not enough variety — stop
            break

        items = [top, bottom, shoes]

        # Optional outerwear (only if no outerwear already picked as top)
        if (top.get("category") or "").lower() != "outerwear":
            outer = _pick_one(buckets, {"outerwear"}, used_item_ids)
            if outer is not None:
                items.append(outer)
                used_item_ids.add(str(outer["id"]))

        # Optional accessory
        accessory = _pick_one(buckets, ACCESSORY_CATEGORIES, used_item_ids)
        if accessory is not None:
            items.append(accessory)
            used_item_ids.add(str(accessory["id"]))

        used_item_ids.add(str(top["id"]))
        used_item_ids.add(str(bottom["id"]))
        used_item_ids.add(str(shoes["id"]))
        outfits.append(_build_outfit(items))

    logger.info(f"stub selector produced {len(outfits)} outfits from {len(candidates)} candidates")
    return outfits


def _build_outfit(items: list[dict]) -> dict[str, Any]:
    """Assemble outfit dict with items, mean score, and source mix."""
    scores = [item.get("score", 0.0) for item in items]
    mean_score = sum(scores) / len(scores) if scores else 0.0

    source_mix: dict[str, int] = {}
    for item in items:
        src = item.get("source", "unknown")
        source_mix[src] = source_mix.get(src, 0) + 1

    return {
        "items": items,
        "score": mean_score,
        "source_mix": source_mix,
    }
