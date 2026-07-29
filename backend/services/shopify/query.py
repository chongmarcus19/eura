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

from .normalize import _canon_color, _title_base, row_to_feed_dict

logger = logging.getLogger(__name__)

_DEFAULT_LIMIT = 20
# Broad cap fetched BEFORE colorway dedup, so the caller's `limit` counts DISTINCT products, not
# colorways. A null/broad-category need could match a large slice (Taylor Stitch alone has 569
# available rows); 200 still yields far more than the ~10-20 distinct products a need consumes and
# bounds the worst case. (CD board id 18)
_SQL_FETCH_CAP = 200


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
        "FROM local_products WHERE " + " AND ".join(where) + " ORDER BY shopify_id LIMIT %s"
    )
    params.append(_SQL_FETCH_CAP)

    try:
        db = ClosetDatabase()
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, tuple(params))
            rows = [dict(r) for r in cursor.fetchall()]
    except Exception as e:  # additive path — never break the feed on a local-index error
        logger.warning("query_local_products failed (returning []): %s", e)
        return []

    rows = _lane_gate(rows, spec)
    return [row_to_feed_dict(r) for r in _dedup_colorways(rows, limit)]


def _lane_gate(rows: list[dict[str, Any]], spec: Any) -> list[dict[str, Any]]:
    """CD board id 43 (fork A): keep only local rows whose brand's taste_directions overlap the
    persona's taste lane. Off (default) -> pass through, so the flag flip is a pure add. On -> a
    persona whose taste resolves to NO graph tag (e.g. a taste vocabulary the aesthetic aliases
    don't cover, or a lane the index doesn't serve like techwear) gets [] rather than a forced
    off-lane dump — the conservative anti-regression default, since in_graph would otherwise float
    any vouched brand to the top regardless of fit."""
    import utils.config as config

    if not getattr(config, "SHOPIFY_LANE_GATE_ENABLED", False):
        return rows

    from services.mart.harness.brand_gate import _parse_taste

    uc = getattr(spec, "user_context", None) or {}
    toward = _parse_taste(uc.get("taste_identity") or "")
    if not toward:
        # No confirmable taste lane -> don't force local. Zeroes techwear/unresolved personas.
        return []

    bmap = _brand_taste_map()
    kept = [r for r in rows if (bmap.get((r.get("brand") or "").strip().lower(), set()) & toward)]
    return kept


_BRAND_TASTE_MAP: dict[str, set[str]] | None = None


def _brand_taste_map() -> dict[str, set[str]]:
    """full_name.lower() -> {taste_directions}, built once from the brand graph. Local rows store
    the graph's canonical `full_name` as `brand`, so this matches on that; a brand with no graph
    entry (e.g. Alex Mill) maps to no tags and is gated out — correct, it carries no lane signal."""
    global _BRAND_TASTE_MAP
    if _BRAND_TASTE_MAP is None:
        m: dict[str, set[str]] = {}
        try:
            from services.fashion.brand_graph import get_brand_graph

            for rec in getattr(get_brand_graph(), "brands", {}).values():
                name = (rec.get("full_name") or "").strip().lower()
                if name:
                    m[name] = {
                        str(t).strip().lower() for t in (rec.get("taste_directions") or []) if isinstance(t, str)
                    }
        except Exception as e:  # offline / no graph -> empty map -> gate zeroes local (fail-closed)
            logger.warning("_brand_taste_map: brand graph unavailable (%s); lane gate will drop all local", e)
        _BRAND_TASTE_MAP = m
    return _BRAND_TASTE_MAP


def _dedup_colorways(rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Collapse colorway variants of one product to a single representative, then take `limit`.
    Representative = CHEAPEST available (price_cents ASC, NULLs last), shopify_id breaking a price
    tie (CD override b). Keyed on (brand, colorway-stripped title-base) so runs are deterministic."""
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        key = (r.get("brand") or "", _title_base(r.get("title") or ""))
        if key not in best or _price_key(r) < _price_key(best[key]):
            best[key] = r
    return sorted(best.values(), key=lambda r: r.get("shopify_id") or 0)[:limit]


def _price_key(r: dict[str, Any]) -> tuple[float, int]:
    """Sort key for 'cheapest available': price ascending with NULL prices last, id as tiebreak."""
    cents = r.get("price_cents")
    return (cents if cents is not None else float("inf"), r.get("shopify_id") or 0)


def _explicit_color(spec: Any) -> str:
    """The canonicalized explicit per-need color from constraints['color'], or '' if absent
    or not a recognized color word."""
    constraints = getattr(spec, "constraints", None) or {}
    return _canon_color(str(constraints.get("color") or ""))
