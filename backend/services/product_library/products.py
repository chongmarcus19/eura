"""
Product library CRUD + search.

The `product_library` table is a shared catalog of shoppable fashion items
(not user-scoped, unlike closet_items). Populated manually, via admin tools,
or future scrapers. Consumed by:
  - Celebrity style visualization (JSON style → matching products → collage)
  - "Complete the look" suggestions during coaching
  - Inspo feed outfit generation

All functions accept a ClosetDatabase instance. Methods layer pattern: return
a result dict on success, an {"error": "..."} dict on validation failure.
Exceptions propagate for infrastructure errors (DB down, connection lost).
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

import psycopg2.extras

# Add backend to path for standalone import
backend_path = Path(__file__).parent.parent.parent
if str(backend_path) not in sys.path:
    sys.path.insert(0, str(backend_path))

from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

# Reasonable cap — celebrity style search / complete-the-look need only a handful.
MAX_SEARCH_LIMIT = 50

VALID_SOURCE_TYPES = {"editorial", "mart_cached", "direct_affiliate"}


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


def add_product(db: ClosetDatabase, product: dict) -> dict:
    """
    Insert a product into the library.

    Required fields: name, category, image_url, affiliate_url.
    Optional: brand, subcategory, item_type, formality, color, style, season,
        material, price, currency, merchant, image_embedding, text_embedding,
        tags (list), semantic_data (dict), source_type, times_shown.

    Returns {"success": True, "product_id": uuid} or {"error": "..."}.
    """
    required = ("name", "category", "image_url", "affiliate_url")
    missing = [k for k in required if not product.get(k)]
    if missing:
        return {"error": f"Missing required fields: {', '.join(missing)}"}

    source_type = product.get("source_type", "editorial")
    if source_type not in VALID_SOURCE_TYPES:
        return {"error": f"source_type must be one of {sorted(VALID_SOURCE_TYPES)}"}

    cols = [
        "name", "brand", "category", "subcategory", "item_type", "formality",
        "color", "style", "season", "material", "price", "currency",
        "image_url", "affiliate_url", "merchant", "image_embedding",
        "text_embedding", "tags", "semantic_data", "active", "source_type",
        "times_shown",
    ]  # fmt: skip
    values = [product.get(c) for c in cols]

    # JSONB / array coercion for psycopg2
    if product.get("semantic_data") is not None:
        values[cols.index("semantic_data")] = psycopg2.extras.Json(product["semantic_data"])
    if product.get("active") is None:
        values[cols.index("active")] = True
    if product.get("source_type") is None:
        values[cols.index("source_type")] = "editorial"
    if product.get("times_shown") is None:
        values[cols.index("times_shown")] = 0

    placeholders = ", ".join(["%s"] * len(cols))
    sql = f"""
        INSERT INTO product_library ({", ".join(cols)})
        VALUES ({placeholders})
        RETURNING id
    """

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(values))
        row = cursor.fetchone()
    return {"success": True, "product_id": str(row["id"])}


def bump_last_seen(db: ClosetDatabase, product_id: str) -> dict:
    """Update last_seen_at and increment times_shown. Used by Mart cache on re-seen products."""
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE product_library
            SET last_seen_at = NOW(),
                times_shown = times_shown + 1
            WHERE id = %s
            """,
            (product_id,),
        )
        affected = cursor.rowcount
    return {"success": affected > 0, "affected_rows": affected}


def find_product_by_affiliate_url(db: ClosetDatabase, affiliate_url: str) -> dict | None:
    """
    Dedup lookup: has this exact product URL been cached before?
    Returns the existing row (minimal fields) or None. Used by Mart cache.
    """
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, name, merchant, times_shown FROM product_library WHERE affiliate_url = %s LIMIT 1",
            (affiliate_url,),
        )
        row = cursor.fetchone()
    return dict(row) if row else None


def get_product(db: ClosetDatabase, product_id: str) -> dict | None:
    """Fetch a single product by id. Returns None if not found."""
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM product_library WHERE id = %s",
            (product_id,),
        )
        row = cursor.fetchone()
    return dict(row) if row else None


def deactivate_product(db: ClosetDatabase, product_id: str) -> dict:
    """Soft-delete: set active=false. Preserves product for historical tap records."""
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE product_library SET active = FALSE WHERE id = %s",
            (product_id,),
        )
        affected = cursor.rowcount
    return {"success": affected > 0, "affected_rows": affected}


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def search_products_by_filters(
    db: ClosetDatabase,
    category: str | None = None,
    color: str | None = None,
    brand: str | None = None,
    tags: list[str] | None = None,
    max_price: float | None = None,
    limit: int = 20,
    active_only: bool = True,
) -> list[dict]:
    """
    Filter-based product search (no embedding). Use when you have specific
    attribute constraints — e.g., "blue sneakers under $150".
    """
    limit = min(limit, MAX_SEARCH_LIMIT)
    where_clauses: list[str] = []
    params: list[Any] = []

    if active_only:
        where_clauses.append("active = TRUE")
    if category:
        where_clauses.append("category = %s")
        params.append(category)
    if color:
        where_clauses.append("LOWER(color) = LOWER(%s)")
        params.append(color)
    if brand:
        where_clauses.append("LOWER(brand) = LOWER(%s)")
        params.append(brand)
    if tags:
        where_clauses.append("tags && %s")  # array overlap
        params.append(tags)
    if max_price is not None:
        where_clauses.append("price <= %s")
        params.append(max_price)

    where_sql = " AND ".join(where_clauses) if where_clauses else "TRUE"
    sql = f"""
        SELECT * FROM product_library
        WHERE {where_sql}
        ORDER BY created_at DESC
        LIMIT %s
    """
    params.append(limit)

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(params))
        rows = cursor.fetchall()
    return [dict(r) for r in rows]


def search_products_by_embedding(
    db: ClosetDatabase,
    embedding: list[float],
    embedding_kind: str = "image",
    category: str | None = None,
    limit: int = 20,
    active_only: bool = True,
) -> list[dict]:
    """
    FashionCLIP embedding search with optional category filter.

    Args:
        embedding: 512-dim normalized FashionCLIP vector
        embedding_kind: "image" or "text" — picks which column to search
        category: optional filter (e.g., "top", "pants")
        limit: max results, capped at MAX_SEARCH_LIMIT
        active_only: only return active products

    Uses inner product (<#>) on HNSW index — matches migration 017/027 config.
    Inner product on normalized vectors is cosine similarity.
    Returns rows sorted by similarity DESC, including a `similarity` float.
    """
    if embedding_kind not in ("image", "text"):
        raise ValueError(f"embedding_kind must be 'image' or 'text', got {embedding_kind!r}")
    limit = min(limit, MAX_SEARCH_LIMIT)

    col = f"{embedding_kind}_embedding"
    where_clauses: list[str] = [f"{col} IS NOT NULL"]
    params: list[Any] = []

    if active_only:
        where_clauses.append("active = TRUE")
    if category:
        where_clauses.append("category = %s")
        params.append(category)

    where_sql = " AND ".join(where_clauses)

    # Negate inner product so smaller = better, then flip back as similarity.
    # pgvector: -1 * (a <#> b) = inner product. For normalized vectors = cosine.
    sql = f"""
        SELECT *,
               -1 * ({col} <#> %s::vector) AS similarity
        FROM product_library
        WHERE {where_sql}
        ORDER BY {col} <#> %s::vector
        LIMIT %s
    """
    full_params = [embedding, *params, embedding, limit]

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, tuple(full_params))
        rows = cursor.fetchall()
    return [dict(r) for r in rows]
