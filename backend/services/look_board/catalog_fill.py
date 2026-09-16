"""Tightly bounded Shopify Catalog fill for unresolved outfit visual slots."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from services.look_board.retrieval import OutfitCandidate, OutfitSlotRequest, candidate_for_external

logger = logging.getLogger(__name__)

_NEED_CATEGORY = {
    "shirt": "shirts",
    "tee": "tees",
    "polo": "polos",
    "sweater": "sweaters",
    "sweatshirt": "sweatshirts",
    "hoodie": "hoodies",
    "jacket": "jackets",
    "coat": "outerwear",
    "blazer": "blazers",
    "pant": "pants",
    "trousers": "trousers",
    "chino": "chinos",
    "jeans": "denim",
    "boot": "boots",
    "loafer": "loafers",
    "shoe": "dress_shoes",
    "sneaker": "sneakers",
    "sandal": "sandals",
}


def _cache_key(request: OutfitSlotRequest, gender: str) -> str:
    material = ",".join(sorted(request.materials))
    silhouette = ",".join(sorted(request.silhouettes))
    raw = "|".join(
        (gender, request.canonical_category, request.subtype, ",".join(request.colors), material, silhouette)
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _cache_query(request: OutfitSlotRequest) -> str:
    """Structured diagnostic only; never persist free-form conversation text."""
    return " ".join(
        part
        for part in (
            request.canonical_category,
            request.subtype,
            *request.colors,
            *request.materials,
            *request.silhouettes,
            *request.functional_terms,
        )
        if part
    )


def _cache_get(key: str) -> list[dict[str, Any]] | None:
    try:
        from services.storage.closet_db import ClosetDatabase

        with ClosetDatabase().get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT result FROM outfit_visual_cache WHERE cache_key = %s AND expires_at > NOW()", (key,))
            row = cursor.fetchone()
        if not row:
            return None
        value = dict(row).get("result")
        return value if isinstance(value, list) else None
    except Exception:
        return None


def _cache_put(key: str, request: OutfitSlotRequest, gender: str, rows: list[dict[str, Any]]) -> None:
    try:
        import utils.config as cfg
        from services.storage.closet_db import ClosetDatabase

        expires = datetime.now(timezone.utc) + timedelta(seconds=max(60, cfg.EURA_OUTFIT_VISUAL_CACHE_TTL_SEC))
        payload = json.dumps(rows)
        with ClosetDatabase().get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO outfit_visual_cache
                   (cache_key, query_text, presentation_scope, canonical_category, result, expires_at)
                   VALUES (%s, %s, %s, %s, %s::jsonb, %s)
                   ON CONFLICT (cache_key) DO UPDATE SET result = EXCLUDED.result, created_at = NOW(), expires_at = EXCLUDED.expires_at""",
                (key, _cache_query(request), gender, request.canonical_category, payload, expires),
            )
    except Exception:
        logger.debug("outfit visual cache write skipped", exc_info=True)


def _catalog_rows(request: OutfitSlotRequest, gender: str, deadline_monotonic: float) -> list[dict[str, Any]]:
    from services.mart.retrieval.catalog_client import CatalogClient
    from services.mart.retrieval.catalog_mapper import map_products
    from services.mart.retrieval.guard import apply_guard
    from services.mart.retrieval.taxonomy import taxonomy_ids_for

    need_category = _NEED_CATEGORY.get(request.canonical_category, request.canonical_category)
    taxonomy_ids = taxonomy_ids_for(need_category)
    raw = CatalogClient().search(
        request.phrase,
        taxonomy_ids=taxonomy_ids,
        limit=10,
        gender=gender,
        deadline_monotonic=deadline_monotonic,
        max_attempts=1,
    )
    mapped = map_products(raw, need_category=need_category, tier=2)
    kept, _flagged = apply_guard(mapped, need_category, gender)
    return kept


async def fill_missing_slots(
    requests: list[OutfitSlotRequest],
    *,
    gender: str,
    style: Any,
    timeout_seconds: float,
    seen_images: frozenset[str] = frozenset(),
) -> tuple[dict[int, list[OutfitCandidate]], dict[str, Any]]:
    """Fill at most two core slots. Never falls through to SerpAPI or raises."""
    import utils.config as cfg

    max_calls = max(0, min(int(cfg.EURA_OUTFIT_CATALOG_FILL_MAX_CALLS), 2))
    priority = {"full": 0, "base": 0, "mid": 0, "under": 0, "bottom": 1, "feet": 2, "outer": 3}
    chosen = sorted(
        (request for request in requests if request.core),
        key=lambda request: (priority.get(request.body_slot, 9), request.index),
    )[:max_calls]
    if not chosen:
        return {}, {"calls": 0, "cache_hits": 0, "reason": "no_core_miss"}
    from services.mart.retrieval.catalog_client import CatalogClient

    if not CatalogClient().configured:
        return {}, {"calls": 0, "cache_hits": 0, "reason": "catalog_unconfigured"}
    deadline = time.monotonic() + max(0.1, timeout_seconds)
    rows_by_index: dict[int, list[dict[str, Any]]] = {}
    cache_hits = 0
    pending: list[tuple[OutfitSlotRequest, str]] = []
    for request in chosen:
        key = _cache_key(request, gender)
        cached = await asyncio.to_thread(_cache_get, key)
        if cached is not None:
            rows_by_index[request.index] = cached
            cache_hits += 1
        else:
            pending.append((request, key))

    async def _one(request: OutfitSlotRequest, key: str) -> tuple[int, list[dict[str, Any]]]:
        try:
            rows = await asyncio.to_thread(_catalog_rows, request, gender, deadline)
            if rows:
                await asyncio.to_thread(_cache_put, key, request, gender, rows)
            return request.index, rows
        except Exception as exc:  # timeout/429/error all degrade to the existing strip
            logger.info("[OUTFIT_VISUAL] catalog_fill_failed phrase=%r error=%s", request.phrase, type(exc).__name__)
            return request.index, []

    if pending:
        try:
            async with asyncio.timeout(max(0.1, deadline - time.monotonic())):
                for index, rows in await asyncio.gather(*(_one(request, key) for request, key in pending)):
                    rows_by_index[index] = rows
        except TimeoutError:
            logger.info("[OUTFIT_VISUAL] catalog_fill_timeout slots=%d", len(pending))
    candidates: dict[int, list[OutfitCandidate]] = {}
    for request in chosen:
        valid = [candidate_for_external(request, row, style) for row in rows_by_index.get(request.index, [])]
        valid = [
            candidate
            for candidate in valid
            if candidate is not None and str(candidate.row.get("image_url") or "") not in seen_images
        ]
        if valid:
            candidates[request.index] = valid
    return candidates, {"calls": len(pending), "cache_hits": cache_hits, "reason": "ok"}
