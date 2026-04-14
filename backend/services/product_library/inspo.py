"""
Inspo outfit tracking: generated outfits + user feedback signals.

Two distinct feedback channels:
  - `record_outfit_swipe`: outfit-level aesthetic signal (like/dislike the
    whole look). Feeds outfit generation scoring.
  - `record_item_tap`: item-level commerce intent (user wants this piece).
    Feeds merchandising + affiliate analytics.

Methods layer pattern: return {"success": ...} or {"error": ...} dicts.
Infrastructure exceptions propagate.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import psycopg2.extras

backend_path = Path(__file__).parent.parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

VALID_SWIPE_DIRECTIONS = {"like", "dislike"}
# Extended in migration 032 to include 'mart' — live Mart items that aren't
# (yet) in product_library. Most Mart items get cached to product_library,
# but the source tag on a tap may still be 'mart' if the user interacts
# before the cache pipeline completes.
VALID_TAP_SOURCES = {"closet", "product_library", "mart"}

# UX surface that drove the tap (see migration 032). Used for commerce
# attribution analytics — which screen converts best?
VALID_SOURCE_CONTEXTS = {"inspo", "mart_search", "complete_look", "celebrity_style"}


def create_inspo_outfit(
    db: ClosetDatabase,
    user_id: str,
    items: list[dict],
    generation_context: dict | None = None,
    collage_url: str | None = None,
    session_id: str | None = None,
) -> dict:
    """
    Record a generated inspo outfit.

    Args:
        items: list of {id, source, ...} dicts. Each item's `source` must be
               "closet" or "product_library". Validated here.
        generation_context: provenance — occasion, aesthetic, source generator
        collage_url: rendered outfit collage (nullable — may be filled in later)
        session_id: link to future distilled_sessions row (nullable)

    Returns {"success": True, "outfit_id": uuid} or {"error": "..."}.
    """
    if not items:
        return {"error": "items must not be empty"}
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            return {"error": f"items[{i}] must be a dict"}
        if "id" not in item or "source" not in item:
            return {"error": f"items[{i}] missing required keys 'id' or 'source'"}
        if item["source"] not in VALID_TAP_SOURCES:
            return {"error": f"items[{i}].source must be 'closet' or 'product_library'"}

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO inspo_outfits (user_id, items, collage_url, generation_context, session_id)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                user_id,
                psycopg2.extras.Json(items),
                collage_url,
                psycopg2.extras.Json(generation_context or {}),
                session_id,
            ),
        )
        row = cursor.fetchone()
    return {"success": True, "outfit_id": str(row["id"])}


def get_user_inspo_outfits(db: ClosetDatabase, user_id: str, limit: int = 50) -> list[dict]:
    """Fetch a user's inspo outfits, newest first. For the inspo feed."""
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT * FROM inspo_outfits
            WHERE user_id = %s
            ORDER BY created_at DESC
            LIMIT %s
            """,
            (user_id, limit),
        )
        rows = cursor.fetchall()
    return [dict(r) for r in rows]


def record_outfit_swipe(db: ClosetDatabase, user_id: str, outfit_id: str, direction: str) -> dict:
    """
    Record an outfit-level aesthetic swipe. Append-only.

    Args:
        direction: "like" or "dislike"

    Returns {"success": True, "swipe_id": uuid} or {"error": "..."}.
    """
    if direction not in VALID_SWIPE_DIRECTIONS:
        return {"error": f"direction must be 'like' or 'dislike', got {direction!r}"}

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO inspo_outfit_swipes (user_id, outfit_id, direction)
            VALUES (%s, %s, %s)
            RETURNING id
            """,
            (user_id, outfit_id, direction),
        )
        row = cursor.fetchone()
    return {"success": True, "swipe_id": str(row["id"])}


def record_item_tap(
    db: ClosetDatabase,
    user_id: str,
    outfit_id: str,
    item_id: str,
    source: str,
    affiliate_url: str | None = None,
    source_context: str | None = None,
) -> dict:
    """
    Record an item-level commerce tap. Append-only.

    Args:
        source: "closet" | "product_library" | "mart"
        affiliate_url: captured at tap time for stability. Should be None
                       when source is "closet" (no commerce). For
                       product_library / mart items, pass the current
                       affiliate_url so future schema/price changes don't
                       break historical tap data.
        source_context: UX surface that drove the tap. One of
                        "inspo" | "mart_search" | "complete_look" | "celebrity_style".
                        Nullable. Used for commerce attribution analytics.

    Returns {"success": True, "tap_id": uuid} or {"error": "..."}.
    """
    if source not in VALID_TAP_SOURCES:
        return {"error": f"source must be one of {sorted(VALID_TAP_SOURCES)}, got {source!r}"}
    if source_context is not None and source_context not in VALID_SOURCE_CONTEXTS:
        return {"error": f"source_context must be one of {sorted(VALID_SOURCE_CONTEXTS)}, got {source_context!r}"}

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO inspo_item_taps (user_id, outfit_id, item_id, source, affiliate_url, source_context)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (user_id, outfit_id, item_id, source, affiliate_url, source_context),
        )
        row = cursor.fetchone()
    return {"success": True, "tap_id": str(row["id"])}
