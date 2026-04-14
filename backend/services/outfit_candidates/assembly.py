"""
Outfit candidate assembly — unified pool of items from multiple sources.

Responsibility: given a user + occasion, produce a ranked list of candidate
items that the generation engine can pick an outfit from. Each item is
tagged with its source so the UI can render differently (closet items own
vs shoppable Mart/library items with affiliate links).

This service does NOT do outfit scoring or selection — that's
`methods/generation/*` territory. This layer sits BEFORE generation and
provides it with a richer pool than "just the user's captured closet."

Sources:
  1. User's ACTIVE closet items
  2. Product library (curated + Mart-cached) via pgvector semantic search
  3. Live Mart search (SerpAPI) as a fallback when library is thin

Ranking:
  All candidates scored against the user's style anchor (see anchor.py)
  using FashionCLIP cosine similarity. The pool is ranked DESC by score
  and capped at a reasonable pool size for downstream generation.

Source-neutral ranking: a great Mart match should rank above a mediocre
closet item. No artificial "closet boost" — that would be closet-first
thinking. The anchor already reflects closet preference implicitly
(closet centroid contributes to anchor weighting).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import numpy as np

backend_path = Path(__file__).parent.parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from services.outfit_candidates.anchor import build_user_style_anchor
from services.product_library.products import search_products_by_embedding
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

# Default cap on the returned pool. Generation needs a workable set, not a flood.
DEFAULT_POOL_SIZE = 20

# Per-source caps to prevent any one source from dominating the pool.
MAX_PER_SOURCE_DEFAULT = {"closet": 10, "product_library": 10, "mart": 6}

# Hold references to fire-and-forget cache tasks so they don't get GC'd
# before completion. In FastAPI request context this is mostly belt-and-
# suspenders (the event loop keeps tasks alive), but in scripts / tests
# it's required — a bare asyncio.create_task() can be collected while
# pending if no reference is held.
_pending_cache_tasks: set[asyncio.Task] = set()


def _score_similarity(anchor: np.ndarray, embedding: np.ndarray | list[float] | None) -> float:
    """Cosine similarity between anchor and embedding. Returns 0.0 if missing."""
    if embedding is None:
        return 0.0
    if isinstance(embedding, list):
        embedding = np.asarray(embedding, dtype=np.float32)
    if isinstance(embedding, str):
        import json

        try:
            embedding = np.asarray(json.loads(embedding), dtype=np.float32)
        except (json.JSONDecodeError, ValueError):
            return 0.0
    norm = np.linalg.norm(embedding) + 1e-9
    unit = embedding / norm
    return float(np.dot(anchor, unit))


def _fetch_closet_candidates(
    db: ClosetDatabase,
    user_id: str,
    category: str | None = None,
) -> list[dict]:
    """Load user's ACTIVE closet items (optionally filtered by category)."""
    with db.get_connection() as conn:
        cursor = conn.cursor()
        if category:
            cursor.execute(
                """
                SELECT item_id, name, category, subcategory, color, style, brand,
                       image_embedding
                FROM closet_items
                WHERE user_id = %s
                  AND lifecycle_state = 'ACTIVE'
                  AND category = %s
                """,
                (user_id, category),
            )
        else:
            cursor.execute(
                """
                SELECT item_id, name, category, subcategory, color, style, brand,
                       image_embedding
                FROM closet_items
                WHERE user_id = %s AND lifecycle_state = 'ACTIVE'
                """,
                (user_id,),
            )
        return [dict(r) for r in cursor.fetchall()]


def _fetch_library_candidates(
    db: ClosetDatabase,
    anchor: np.ndarray,
    category: str | None = None,
    limit: int = 30,
) -> list[dict]:
    """Semantic search on product_library via existing pgvector helper."""
    return search_products_by_embedding(
        db,
        embedding=anchor.tolist(),
        embedding_kind="image",
        category=category,
        limit=limit,
        active_only=True,
    )


async def _fetch_mart_candidates(
    query: str,
    gender: str | None = None,
    max_results: int = 10,
    db: ClosetDatabase | None = None,
    cache: bool = True,
    category_hint: str | None = None,
) -> list[dict]:
    """
    Live Mart search. Returns products (no embeddings — Mart doesn't provide them).
    If cache=True and db is passed, async-kicks-off the cache pipeline after return.
    Candidates from this source won't be style-ranked (no embedding) unless the
    cache pipeline finishes before the ranker runs — which is rare. They're
    surfaced as a discovery-mode fallback.
    """
    from services.mart.search_service import SearchService

    service = SearchService()
    search_q = query
    if gender and gender.lower() in {"menswear", "mens", "men"}:
        search_q = f"{query} mens"
    elif gender and gender.lower() in {"womenswear", "womens", "women"}:
        search_q = f"{query} womens"

    # search_products is sync; run in executor to avoid blocking event loop.
    loop = asyncio.get_event_loop()
    products = await loop.run_in_executor(
        None,
        lambda: service.search_products(search_q, max_results=max_results),
    )

    # Fire-and-forget the cache pipeline so the library grows over time.
    # Track the task in a module-level set so it isn't GC'd before completion.
    if cache and db is not None and products:
        from services.mart_cache.pipeline import cache_mart_results

        task = asyncio.create_task(cache_mart_results(products, db, category_hint=category_hint))
        _pending_cache_tasks.add(task)
        task.add_done_callback(_pending_cache_tasks.discard)

    return products


def _normalize_closet_item(row: dict, score: float) -> dict:
    """Closet row → unified candidate shape."""
    return {
        "id": str(row["item_id"]),
        "source": "closet",
        "shoppable": False,
        "name": row.get("name"),
        "category": row.get("category"),
        "subcategory": row.get("subcategory"),
        "color": row.get("color"),
        "style": row.get("style"),
        "brand": row.get("brand"),
        "score": score,
        "affiliate_url": None,
        "image_url": None,  # closet items have image_data in DB, not URL
    }


def _normalize_library_item(row: dict) -> dict:
    """product_library row → unified candidate shape.

    search_products_by_embedding already returns a `similarity` field that
    matches our scoring convention (inner product on normalized vectors
    == cosine similarity). Use it directly.
    """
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
        "score": float(row.get("similarity", 0.0)),
        "affiliate_url": row.get("affiliate_url"),
        "image_url": row.get("image_url"),
        "price": float(row["price"]) if row.get("price") is not None else None,
        "merchant": row.get("merchant"),
    }


def _normalize_mart_item(result: dict) -> dict:
    """Mart result → unified candidate shape. score=0 placeholder; Mart items
    weren't embedding-ranked (live results don't have embeddings at query time)."""
    price = None
    price_str = (result.get("price") or "").replace("$", "").replace(",", "").strip()
    try:
        price = float(price_str) if price_str else None
    except ValueError:
        price = None

    return {
        "id": result.get("product_id") or result.get("product_url", ""),  # fallback to URL
        "source": "mart",
        "shoppable": True,
        "name": result.get("title"),
        "category": None,  # Mart doesn't classify — category_hint drove the query
        "subcategory": None,
        "color": None,
        "style": None,
        "brand": result.get("brand"),
        "score": 0.0,  # no embedding ranking yet — gets pushed to end
        "affiliate_url": result.get("product_url"),
        "image_url": result.get("image_url"),
        "price": price,
        "merchant": result.get("source"),
    }


async def assemble_candidates(
    db: ClosetDatabase,
    user_id: str,
    category: str | None = None,
    aesthetics: list[str] | None = None,
    palette: dict | None = None,
    gender: str | None = None,
    pool_size: int = DEFAULT_POOL_SIZE,
    per_source_cap: dict | None = None,
    include_mart: bool = True,
    mart_query: str | None = None,
) -> list[dict]:
    """
    Main entry point. Produces a unified, ranked candidate pool across sources.

    Args:
        user_id: UUID string
        category: optional filter ("top", "pants", "shoes")
        aesthetics: optional override (defaults to user_style_dna on file)
        palette: optional override (defaults to users.color_palette)
        gender: for Mart query hints ("menswear", "womenswear")
        pool_size: total returned pool cap
        per_source_cap: dict overriding {closet: N, product_library: N, mart: N}
        include_mart: if False, skip live Mart search (library + closet only)
        mart_query: if set, Mart gets queried with this string. If None and
                    include_mart=True, the Mart step is skipped (caller needs
                    a concrete query via gap_mapper or similar upstream).

    Returns:
        List of candidate dicts, ranked by style match DESC. Each has:
          {id, source, shoppable, name, category, score, affiliate_url, image_url, ...}
        Candidates from product_library/closet have real scores; live Mart
        items have score=0 (no embedding at query time) and get pushed to
        the end of the pool as discovery fallback.
    """
    caps = {**MAX_PER_SOURCE_DEFAULT, **(per_source_cap or {})}

    # 1. Build the user's style anchor (one embedding to score against)
    anchor = build_user_style_anchor(db, user_id, aesthetics=aesthetics, palette=palette)

    # 2. Closet candidates — score against anchor
    closet_rows = _fetch_closet_candidates(db, user_id, category=category)
    closet_scored = [
        _normalize_closet_item(r, _score_similarity(anchor, r.get("image_embedding"))) for r in closet_rows
    ]
    closet_scored.sort(key=lambda c: c["score"], reverse=True)
    closet_top = closet_scored[: caps["closet"]]

    # 3. Product library candidates — already scored via pgvector
    library_rows = _fetch_library_candidates(db, anchor, category=category, limit=caps["product_library"] * 2)
    library_scored = [_normalize_library_item(r) for r in library_rows]
    library_top = library_scored[: caps["product_library"]]

    # 4. Mart candidates — live fallback (optional)
    mart_top: list[dict] = []
    if include_mart and mart_query:
        try:
            mart_rows = await _fetch_mart_candidates(
                mart_query,
                gender=gender,
                max_results=caps["mart"],
                db=db,
                cache=True,
                category_hint=category,
            )
            mart_top = [_normalize_mart_item(r) for r in mart_rows[: caps["mart"]]]
        except Exception as e:
            logger.warning(f"Mart fetch failed: {e}")

    # 5. Merge + final rank
    #    Closet and library are fairly scored against the same anchor, so they
    #    rank naturally. Mart items have score=0 by default (no embedding); the
    #    cache pipeline will embed them async so future queries can include them
    #    in the real ranking via product_library.
    merged = closet_top + library_top + mart_top
    merged.sort(key=lambda c: c["score"], reverse=True)

    return merged[:pool_size]
