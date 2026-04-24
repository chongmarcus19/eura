"""
Inspo discovery: structured filter on product_library by user preferences.

Replaces the previous embedding-similarity approach (anchor.py + assembly.py
— both deleted) which did cross-modal CLIP matching. That approach had two
problems for inspo:
  1. Cross-modal CLIP scores are inherently low (0.04-0.20 range), so
     ranking signals were weak.
  2. Image-similarity matching tends to surface clones of items the user
     already owns. Bad UX for a discovery feed — users want variety
     within their style, not duplicates of their closet.

This implementation:
  - Filters product_library by user prefs (aesthetic, colors, formality)
  - Sorts by popularity (times_shown DESC) for cold-start
  - Returns top N for the outfit selector

For OTHER use cases (visual search, complete-the-look, generation
compatibility scoring), image embeddings remain valuable and are still
computed at cache time. They're just not used for inspo discovery ranking.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

backend_path = Path(__file__).parent.parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from services.outfit_candidates.preferences import get_user_preferences
from services.product_library.constants import AESTHETIC_ADJACENCY
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

DEFAULT_POOL_SIZE = 20


def _normalize_library_row(row: dict) -> dict:
    """product_library row → unified candidate shape (matches old assembly)."""
    return {
        "id": str(row["id"]),
        "source": "product_library",
        "shoppable": True,
        "name": row.get("name"),
        "category": row.get("category"),
        "subcategory": row.get("subcategory"),
        "color": row.get("color"),
        "style": row.get("style"),
        "brand": row.get("brand"),
        "score": 0.0,  # no fuzzy score — match is binary by tags
        "affiliate_url": row.get("affiliate_url"),
        "image_url": row.get("image_url"),
        "price": float(row["price"]) if row.get("price") is not None else None,
        "merchant": row.get("merchant"),
        "attributes": row.get("attributes") or {},
    }


def _build_filter_sql(prefs: dict, category: str | None) -> tuple[str, list[Any]]:
    """
    Build a parametrized WHERE clause from the user prefs dict.
    Returns (where_sql, params_list).
    """
    clauses = ["active = TRUE", "display_image_data IS NOT NULL"]
    params: list[Any] = []

    if category:
        clauses.append("category = %s")
        params.append(category)

    if prefs["aesthetics"]:
        # Two-layer aesthetic matching:
        #
        # 1. Primary aesthetic matches user's aesthetics OR their adjacencies
        #    (Option C — catches cross-aesthetic basics like blue jeans tagged
        #    "classic" being shown to a streetwear user)
        #
        # 2. Item's compatible_aesthetics overlaps with user's aesthetics
        #    (Option A — tagger-assigned per-item compatibility, more precise
        #    than blanket adjacency)
        #
        # Scoring still ranks the user's primary aesthetics higher via the
        # +0.20 aesthetic boost. Adjacent/compatible items enter the pool
        # but score lower unless they're genuinely versatile.
        widened = set(prefs["aesthetics"])
        for a in prefs["aesthetics"]:
            widened |= AESTHETIC_ADJACENCY.get(a, set())
        clauses.append(
            "(attributes->>'aesthetic' = ANY(%s)"
            " OR attributes->'compatible_aesthetics' ?| %s)"
        )
        params.append(list(widened))
        params.append(prefs["aesthetics"])

    if prefs["preferred_colors"]:
        # JSONB ?| operator: array overlap. Item passes if ANY of its colors
        # is in the user's preferred list.
        clauses.append("attributes->'colors' ?| %s")
        params.append(prefs["preferred_colors"])

    if prefs["avoided_colors"]:
        # Negative filter: exclude items where ALL colors are in user's avoid list.
        # Lighter touch — only reject if every color is avoided.
        # NOT (attributes->'colors' <@ avoid_set)
        clauses.append("NOT (attributes->'colors' <@ %s::jsonb)")
        # Convert avoid list to JSONB array literal for the cast
        import json

        params.append(json.dumps(prefs["avoided_colors"]))

    if prefs["formality_range"]:
        low, high = prefs["formality_range"]
        clauses.append("(attributes->>'formality')::int BETWEEN %s AND %s")
        params.extend([low, high])

    return " AND ".join(clauses), params


def discover_candidates(
    db: ClosetDatabase,
    user_id: str,
    category: str | None = None,
    aesthetic_overrides: list[str] | None = None,
    palette_override: dict | None = None,
    limit: int = DEFAULT_POOL_SIZE,
) -> list[dict]:
    """
    Inspo candidate discovery — returns products matching the user's stated
    style preferences, ordered by popularity for cold-start variety.

    Caller passes the result to `select_outfits()` to build coherent outfits.
    """
    prefs = get_user_preferences(
        db, user_id, aesthetic_overrides=aesthetic_overrides, palette_override=palette_override
    )

    where_sql, params = _build_filter_sql(prefs, category)

    sql = f"""
        SELECT id, name, brand, category, subcategory, color, style, price,
               currency, image_url, affiliate_url, merchant, attributes,
               times_shown
        FROM product_library
        WHERE {where_sql}
        ORDER BY times_shown DESC, RANDOM()
        LIMIT %s
    """  # noqa: S608
    params.append(limit)

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(params))
        rows = cursor.fetchall()

    candidates = [_normalize_library_row(r) for r in rows]

    logger.info(
        f"discovery: user={user_id[:8]} category={category} "
        f"aesthetics={prefs['aesthetics'][:3]} colors={prefs['preferred_colors'][:3]} "
        f"→ {len(candidates)} candidates"
    )
    return candidates
