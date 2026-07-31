"""Closet retriever v1 — HEARD items (§10, kickoff task 8).

Wires the closet seam so a matched item's CONFIDENCE flows THROUGH to C's phrasing_tier — this
is phrasing discipline moving out of the coaching prompt into structured data, which is the
point of the whole thread. v1 retrieves HEARD items only.

FROZEN-SPEC CORRECTION (flagged to the board): the spec points this retriever at
`conversational_entries` (D2 role routing). That table was DROPPED in migration 049; heard items
now live in `closet_items` with `source='heard'` (PR #308), carrying the real `confidence` column
the schema wants and read-time decay. Same intent, current location. We read via the PUBLIC
`ClosetDatabase.get_connection()` context manager and our own scoped SELECT — closet_db.py is a
CRITICAL file and is NOT modified.

Matching is deliberately simple in v1 (keyword + color overlap on the stored text): the labeled
QA set is heard-item-thin, and the deliverable is the confidence wire, not match quality. On no
user / no items / any error, every garment resolves to closet_match=null and C uses "suggest".
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from services.closet.confidence import decay
from services.storage.closet_db import ClosetDatabase

from .config import OFFLINE_DISABLE_DECAY
from .schema import ClosetMatch, GarmentRef

logger = logging.getLogger(__name__)

_WORD = re.compile(r"[a-z0-9]+")
# Below this overlap we do not claim a match — a spurious low-signal hit is worse than "suggest".
_MIN_MATCH_SIGNAL = 2


def _tokens(*parts: Any) -> set[str]:
    blob = " ".join(str(p) for p in parts if p).lower()
    return set(_WORD.findall(blob))


def _fetch_heard_items(db: ClosetDatabase, user_id: str) -> list[dict[str, Any]]:
    with db.get_connection() as conn:
        cursor = conn.cursor()  # RealDictCursor
        cursor.execute(
            """
            SELECT item_id, name, category, subcategory, item_type, color, style,
                   semantic_data, confidence, last_referenced_at
            FROM closet_items
            WHERE user_id = %s
              AND source = 'heard'
              AND confidence IS NOT NULL
            """,
            (user_id,),
        )
        return list(cursor.fetchall())


def _item_text(item: dict[str, Any]) -> set[str]:
    sem = item.get("semantic_data") or {}
    sem_text = " ".join(str(v) for v in sem.values()) if isinstance(sem, dict) else str(sem)
    return _tokens(
        item.get("name"),
        item.get("category"),
        item.get("subcategory"),
        item.get("item_type"),
        item.get("style"),
        sem_text,
    )


def _best_match(garment: GarmentRef, items: list[dict[str, Any]], now: datetime) -> ClosetMatch | None:
    g_tokens = _tokens(garment.role, garment.description, *(garment.colors or []))
    best: tuple[int, dict[str, Any]] | None = None
    for item in items:
        overlap = len(g_tokens & _item_text(item))
        item_color = (item.get("color") or "").lower()
        if item_color and any(item_color in c.lower() or c.lower() in item_color for c in (garment.colors or [])):
            overlap += 1
        if best is None or overlap > best[0]:
            best = (overlap, item)
    if best is None or best[0] < _MIN_MATCH_SIGNAL:
        return None
    _, item = best
    stored = float(item.get("confidence") or 0.0)
    # #350 item 3: decay is pinned OFF for offline runs so phrasing_tier can't flip on the clock
    # between two Step-5 comparison runs. When on, it's read-time recency decay.
    eff = stored if OFFLINE_DISABLE_DECAY else decay(stored, item.get("last_referenced_at"), now)
    return ClosetMatch(item_id=str(item["item_id"]), confidence=eff, match_basis="heard")


def retrieve_closet_matches(
    user_id: str | None,
    garments: list[GarmentRef],
    db: ClosetDatabase | None = None,
) -> list[ClosetMatch | None]:
    """Return a closet_match (or None) aligned 1:1 with `garments`. Never raises."""
    if not user_id or not garments:
        return [None] * len(garments)
    try:
        db = db or ClosetDatabase()
        items = _fetch_heard_items(db, user_id)
        if not items:
            return [None] * len(garments)
        now = datetime.now(timezone.utc)
        return [_best_match(g, items, now) for g in garments]
    except Exception:
        logger.exception("reasoner.retriever failed for user_id=%s", user_id)
        return [None] * len(garments)
