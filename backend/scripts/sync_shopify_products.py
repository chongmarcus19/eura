#!/usr/bin/env python3
"""Sync vouched-brand Shopify catalogs into the local_products table.

Standalone process (Railway cron, NOT the FastAPI server): pulls each brand's public
/products.json, normalizes to local_products rows, upserts them, and marks anything not
seen this run as unavailable. Thin runner — all normalization lives in
services/shopify/normalize.py.

Usage:
    python backend/scripts/sync_shopify_products.py                 # all brands
    python backend/scripts/sync_shopify_products.py --only stussy,taylor_stitch
    python backend/scripts/sync_shopify_products.py --dry-run       # fetch+normalize, no writes
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# backend/ on the import path (mirrors scripts/seed_test_data.py, run_003_migration.py).
sys.path.insert(0, str(Path(__file__).parent.parent))

import psycopg2
import requests
from psycopg2.extras import RealDictCursor, execute_values

from services.shopify.brand_config import BRANDS, BRANDS_BY_KEY, ShopifyBrand
from services.shopify.normalize import normalize_product
from utils.config import DATABASE_CONFIG

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("sync_shopify")

_PAGE_LIMIT = 250
_MAX_PAGES = 40  # 10k products/store ceiling — a backstop against an endless paginator
_REQUEST_TIMEOUT = 20
_PAGE_DELAY_SEC = 0.5  # polite pacing between page fetches

_UPSERT_COLUMNS = [
    "shopify_id",
    "store_url",
    "source",
    "brand",
    "title",
    "product_type",
    "canonical_category",
    "colors",
    "gender",
    "price_cents",
    "currency",
    "image_url",
    "product_url",
    "handle",
    "available",
    "tags",
    "synced_at",
]


def _fetch_brand_products(brand: ShopifyBrand) -> list[dict]:
    """All products from a brand's /products.json, paginated. Raises on a hard HTTP error."""
    products: list[dict] = []
    url = f"{brand.store_url}{brand.products_json_path}"
    for page in range(1, _MAX_PAGES + 1):
        resp = requests.get(
            url,
            params={"limit": _PAGE_LIMIT, "page": page},
            timeout=_REQUEST_TIMEOUT,
            headers={"User-Agent": "EuraLocalIndex/1.0"},
        )
        resp.raise_for_status()
        batch = (resp.json() or {}).get("products") or []
        if not batch:
            break
        products.extend(batch)
        if len(batch) < _PAGE_LIMIT:
            break
        time.sleep(_PAGE_DELAY_SEC)
    return products


def _upsert_rows(cursor, rows: list[dict], run_ts: datetime) -> int:
    """Upsert normalized rows on (shopify_id, store_url). Returns count written."""
    if not rows:
        return 0
    values = [
        (
            r["shopify_id"],
            r["store_url"],
            r["source"],
            r["brand"],
            r["title"],
            r["product_type"],
            r["canonical_category"],
            r["colors"],
            r["gender"],
            r["price_cents"],
            r["currency"],
            r["image_url"],
            r["product_url"],
            r["handle"],
            r["available"],
            r["tags"],
            run_ts,
        )
        for r in rows
    ]
    execute_values(
        cursor,
        f"INSERT INTO local_products ({', '.join(_UPSERT_COLUMNS)}) VALUES %s "
        "ON CONFLICT (shopify_id, store_url) DO UPDATE SET "
        "source = EXCLUDED.source, brand = EXCLUDED.brand, title = EXCLUDED.title, "
        "product_type = EXCLUDED.product_type, canonical_category = EXCLUDED.canonical_category, "
        "colors = EXCLUDED.colors, gender = EXCLUDED.gender, price_cents = EXCLUDED.price_cents, "
        "currency = EXCLUDED.currency, image_url = EXCLUDED.image_url, "
        "product_url = EXCLUDED.product_url, handle = EXCLUDED.handle, "
        "available = EXCLUDED.available, tags = EXCLUDED.tags, "
        "synced_at = EXCLUDED.synced_at, updated_at = NOW()",
        values,
    )
    return len(values)


def _mark_stale_unavailable(cursor, brand: ShopifyBrand, run_ts: datetime) -> int:
    """Any row for this store not touched this run is no longer in the catalog."""
    cursor.execute(
        "UPDATE local_products SET available = FALSE, updated_at = NOW() "
        "WHERE store_url = %s AND synced_at < %s AND available = TRUE",
        (brand.store_url, run_ts),
    )
    return cursor.rowcount


def sync(brands: list[ShopifyBrand], *, dry_run: bool = False) -> int:
    run_ts = datetime.now(timezone.utc)
    conn = None if dry_run else psycopg2.connect(**DATABASE_CONFIG, cursor_factory=RealDictCursor)
    total_synced = 0
    errors = 0
    try:
        for brand in brands:
            t0 = time.monotonic()
            try:
                raw = _fetch_brand_products(brand)
                rows = [r for r in (normalize_product(p, brand) for p in raw) if r]
                if dry_run:
                    logger.info(
                        "[dry-run] %s: %d fetched -> %d normalized (%.1fs)",
                        brand.key,
                        len(raw),
                        len(rows),
                        time.monotonic() - t0,
                    )
                    total_synced += len(rows)
                    continue
                cursor = conn.cursor()
                written = _upsert_rows(cursor, rows, run_ts)
                marked = _mark_stale_unavailable(cursor, brand, run_ts)
                conn.commit()
                total_synced += written
                logger.info(
                    "%s: %d fetched, %d upserted, %d marked-unavailable (%.1fs)",
                    brand.key,
                    len(raw),
                    written,
                    marked,
                    time.monotonic() - t0,
                )
            except Exception as e:  # one brand's failure must not abort the whole run
                errors += 1
                if conn is not None:
                    conn.rollback()
                logger.error("%s: sync failed — %s", brand.key, e)
    finally:
        if conn is not None:
            conn.close()
    logger.info("sync complete: %d products across %d brand(s), %d error(s)", total_synced, len(brands), errors)
    return errors


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Sync Shopify catalogs into local_products.")
    p.add_argument("--only", help="comma-separated brand keys (default: all)")
    p.add_argument("--dry-run", action="store_true", help="fetch + normalize, no DB writes")
    return p.parse_args(argv)


def main(argv: list[str]) -> int:
    args = _parse_args(argv)
    if args.only:
        keys = [k.strip() for k in args.only.split(",") if k.strip()]
        unknown = [k for k in keys if k not in BRANDS_BY_KEY]
        if unknown:
            logger.error("unknown brand key(s): %s (known: %s)", unknown, list(BRANDS_BY_KEY))
            return 2
        brands = [BRANDS_BY_KEY[k] for k in keys]
    else:
        brands = BRANDS
    return sync(brands, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
