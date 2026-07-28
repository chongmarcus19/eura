"""Query the local_products index for candidates matching a feed Need (ProductSpec),
returned in SerpAPI shape so they merge straight into the engine's raw candidate pool.

Runs INSIDE the FastAPI server on the feed path, so it uses the pooled ClosetDatabase
connection (not the standalone psycopg2 the sync job uses). Fail-safe: any error or an
empty/missing table returns [] — the local index is strictly additive, never a hard
dependency of the feed.

Matching (all AND-ed):
  * available = TRUE
  * canonical_category = canonical_garment(spec.query)   — the coarse garment family;
    if the need names no garment, we return [] (nothing to match on)
  * gender IN (effective_gender, 'unisex')               — when a gender is supplied
  * price_cents <= max_price*100                         — when a budget cap is supplied
  * colors && ARRAY[color]                               — ONLY when the need carries an
    EXPLICIT constraints['color'] (symmetric with SerpAPI's query text). The user's SOFT
    palette is never turned into a hard filter here (board #96).
"""

from __future__ import annotations

import logging
from typing import Any

from services.mart.garment_vocab import canonical_garment
from services.storage.closet_db import ClosetDatabase

from .normalize import _canon_color, row_to_feed_dict

logger = logging.getLogger(__name__)

_DEFAULT_LIMIT = 20


def query_local_products(
    spec: Any,
    *,
    gender: str | None = None,
    max_price: float | None = None,
    limit: int = _DEFAULT_LIMIT,
) -> list[dict[str, Any]]:
    """Local candidates for `spec`, in SerpAPI dict shape. [] on no-match / any error."""
    category = canonical_garment(getattr(spec, "query", "") or "")
    if not category:
        return []  # no garment family to match — don't inject an untargeted dump

    where = ["available = TRUE", "canonical_category = %s"]
    params: list[Any] = [category]

    if gender in ("men", "women"):
        where.append("gender IN (%s, 'unisex')")
        params.append(gender)

    if max_price is not None:
        where.append("price_cents IS NOT NULL AND price_cents <= %s")
        params.append(round(float(max_price) * 100))

    color = _explicit_color(spec)
    if color:
        where.append("colors && %s")
        params.append([color])

    sql = (
        "SELECT shopify_id, brand, title, product_type, canonical_category, colors, "
        "gender, price_cents, currency, image_url, product_url, handle "
        "FROM local_products WHERE " + " AND ".join(where) + " LIMIT %s"
    )
    params.append(int(limit))

    try:
        db = ClosetDatabase()
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            rows = cursor.fetchall()
    except Exception as e:  # additive path — never break the feed on a local-index error
        logger.warning("query_local_products failed (returning []): %s", e)
        return []

    return [row_to_feed_dict(dict(r)) for r in rows]


def _explicit_color(spec: Any) -> str:
    """The canonicalized explicit per-need color from constraints['color'], or '' if absent
    or not a recognized color word."""
    constraints = getattr(spec, "constraints", None) or {}
    return _canon_color(str(constraints.get("color") or ""))
