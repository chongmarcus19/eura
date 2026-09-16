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
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# backend/ on the import path (mirrors scripts/seed_test_data.py, run_003_migration.py).
sys.path.insert(0, str(Path(__file__).parent.parent))

import psycopg2
import requests
from psycopg2.extras import Json, RealDictCursor, execute_values

from services.shopify.brand_config import BRANDS, BRANDS_BY_KEY, ShopifyBrand
from services.shopify.normalize import normalize_product
from utils.config import DATABASE_CONFIG

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("sync_shopify")

_PAGE_LIMIT = 250
_MAX_PAGES = 40  # 10k products/store ceiling — a backstop against an endless paginator
_REQUEST_TIMEOUT = 20
_PAGE_DELAY_SEC = 0.5  # polite pacing between page fetches
_BRAND_DELAY_SEC = 2.0  # spacing between brands so a burst across 8 domains doesn't trip a shared-IP throttle

# A datacenter/CI IP + a bot-looking UA gets throttled by the stores' edge (Cloudflare/Shopify):
# from GitHub Actions we saw 429/503 on 7 of 8 brands where a residential IP got all 8. A browser
# UA on these PUBLIC endpoints avoids the trivial bot-UA block, and a bounded retry that honors
# Retry-After rides out transient 429/5xx. Not a framework — the simplest resilience for an
# external fetch. If a run still fails after this, the IP is hard-blocked (escalate: proxy or a
# non-datacenter runner), not something more retries fix.
_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_RETRY_STATUSES = frozenset({429, 502, 503, 504})
_MAX_FETCH_RETRIES = 4
_MAX_BACKOFF_SEC = 30.0

# Fail-loudly threshold (CD board id 10): a run red-Xes only on SYSTEMIC failure — 3+ brands
# errored, or nothing synced at all (DB unreachable). One or two transient brand 503s are
# logged and tolerated (exit 0) so a single flaky store doesn't cry wolf; 3 of 8 is no longer
# transient, and a silent multi-brand outage is exactly what GitHub Actions visibility is for.
_FAIL_BRAND_THRESHOLD = 3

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
    "materials",
    "silhouette_tags",
    "formality_tags",
    "aesthetic_tags",
    "color_image_urls",
    "image_quality",
    "metadata_version",
    "synced_at",
]


def _retry_after(resp, fallback: float) -> float:
    """Seconds to wait before retrying — honor the server's Retry-After header, else `fallback`."""
    hdr = (resp.headers.get("Retry-After") or "").strip()
    if hdr.isdigit():
        return min(float(hdr), _MAX_BACKOFF_SEC)
    return min(fallback, _MAX_BACKOFF_SEC)


def _get_json(url: str, params: dict):
    """GET with a browser UA and a bounded, Retry-After-aware backoff on 429/5xx. Raises the last
    HTTP error if retries are exhausted (so the per-brand handler still counts it as an error)."""
    backoff = 2.0
    for attempt in range(1, _MAX_FETCH_RETRIES + 1):
        resp = requests.get(
            url,
            params=params,
            timeout=_REQUEST_TIMEOUT,
            headers={"User-Agent": _BROWSER_UA, "Accept": "application/json"},
        )
        if resp.status_code in _RETRY_STATUSES and attempt < _MAX_FETCH_RETRIES:
            wait = _retry_after(resp, backoff)
            logger.warning(
                "%s -> %d, backing off %.0fs (attempt %d/%d)", url, resp.status_code, wait, attempt, _MAX_FETCH_RETRIES
            )
            time.sleep(wait)
            backoff *= 2
            continue
        resp.raise_for_status()
        return resp.json()
    resp.raise_for_status()  # exhausted: re-raise the last status as a hard error


def _fetch_brand_products(brand: ShopifyBrand) -> list[dict]:
    """All products from a brand's /products.json, paginated. Raises on a hard HTTP error."""
    products: list[dict] = []
    url = f"{brand.store_url}{brand.products_json_path}"
    for page in range(1, _MAX_PAGES + 1):
        batch = (_get_json(url, {"limit": _PAGE_LIMIT, "page": page}) or {}).get("products") or []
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
            r.get("materials") or [],
            r.get("silhouette_tags") or [],
            r.get("formality_tags") or [],
            r.get("aesthetic_tags") or [],
            Json(r.get("color_image_urls") or {}),
            r.get("image_quality") or 0,
            r.get("metadata_version") or 1,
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
        "materials = EXCLUDED.materials, silhouette_tags = EXCLUDED.silhouette_tags, "
        "formality_tags = EXCLUDED.formality_tags, aesthetic_tags = EXCLUDED.aesthetic_tags, "
        "color_image_urls = EXCLUDED.color_image_urls, "
        "image_quality = EXCLUDED.image_quality, metadata_version = EXCLUDED.metadata_version, "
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


def _prune_outfit_visual_cache(cursor) -> int:
    """Bound cache growth after a successful product sync; safe before migration 075."""
    try:
        cursor.execute(
            "DELETE FROM outfit_visual_cache WHERE ctid IN "
            "(SELECT ctid FROM outfit_visual_cache WHERE expires_at < NOW() ORDER BY expires_at LIMIT 500)"
        )
        return cursor.rowcount
    except Exception:
        return 0


def sync(brands: list[ShopifyBrand], *, dry_run: bool = False) -> dict:
    """Sync each brand; per-brand errors are isolated. Returns
    {errors, synced, brands, summary} — `summary` is one dict per brand for the run report."""
    run_ts = datetime.now(timezone.utc)
    conn = None if dry_run else psycopg2.connect(**DATABASE_CONFIG, cursor_factory=RealDictCursor)
    total_synced = 0
    errors = 0
    summary: list[dict] = []
    try:
        for i, brand in enumerate(brands):
            if i:
                time.sleep(_BRAND_DELAY_SEC)  # don't burst 8 domains at once (shared-IP throttle)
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
                    summary.append(
                        {
                            "brand": brand.key,
                            "fetched": len(raw),
                            "kept": len(rows),
                            "marked": 0,
                            "ok": True,
                            "secs": round(time.monotonic() - t0, 1),
                        }
                    )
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
                summary.append(
                    {
                        "brand": brand.key,
                        "fetched": len(raw),
                        "kept": written,
                        "marked": marked,
                        "ok": True,
                        "secs": round(time.monotonic() - t0, 1),
                    }
                )
            except Exception as e:  # one brand's failure must not abort the whole run
                errors += 1
                if conn is not None:
                    conn.rollback()
                logger.error("%s: sync failed — %s", brand.key, e)
                summary.append(
                    {
                        "brand": brand.key,
                        "fetched": 0,
                        "kept": 0,
                        "marked": 0,
                        "ok": False,
                        "secs": round(time.monotonic() - t0, 1),
                        "error": str(e),
                    }
                )
    finally:
        if conn is not None:
            try:
                _prune_outfit_visual_cache(conn.cursor())
                conn.commit()
            except Exception:
                conn.rollback()
            conn.close()
    logger.info("sync complete: %d products across %d brand(s), %d error(s)", total_synced, len(brands), errors)
    return {"errors": errors, "synced": total_synced, "brands": len(brands), "summary": summary}


def _exit_code(errors: int, synced: int) -> int:
    """Systemic-failure gate (CD board id 10): red-X only when 3+ brands errored, or nothing
    synced at all. 1-2 transient brand failures are tolerated (exit 0)."""
    return 1 if (errors >= _FAIL_BRAND_THRESHOLD or synced == 0) else 0


def _write_step_summary(result: dict) -> None:
    """Write a per-brand markdown table to GITHUB_STEP_SUMMARY when running in Actions, so the
    outcome is legible on the run page without opening logs. No-op elsewhere."""
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = [
        "### Shopify local index sync",
        f"**{result['synced']} products** across {result['brands']} brand(s) · "
        f"**{result['errors']} error(s)** (fail threshold: {_FAIL_BRAND_THRESHOLD})",
        "",
        "| brand | fetched | kept | marked-unavail | ok | secs |",
        "|---|--:|--:|--:|:-:|--:|",
    ]
    for r in result["summary"]:
        ok = "✅" if r["ok"] else "❌"
        lines.append(f"| {r['brand']} | {r['fetched']} | {r['kept']} | {r['marked']} | {ok} | {r['secs']} |")
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError as e:  # never let a summary-write failure affect the run's exit code
        logger.warning("could not write GITHUB_STEP_SUMMARY: %s", e)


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

    result = sync(brands, dry_run=args.dry_run)
    _write_step_summary(result)
    errors, synced = result["errors"], result["synced"]
    code = _exit_code(errors, synced)
    if code:
        logger.error(
            "SYNC FAILED (exit 1): %d/%d brand(s) errored, %d products synced", errors, result["brands"], synced
        )
    elif errors:
        logger.warning("%d brand(s) failed but under the fail threshold (exit 0); synced %d products", errors, synced)
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
