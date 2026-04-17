#!/usr/bin/env python3
"""
Multi-sample collage quality probe.

Generates several collages from REAL Mart (SerpAPI Google Shopping) results
so the test reflects production product photos — not curated stock images.
Earlier versions used Unsplash URLs which masked source-photo issues
(stacked collections, lifestyle shots) that real Mart returns DO contain.

For each labeled aesthetic (casual / elevated / sporty), this:
  1. Hits Mart via SearchService for top, bottom, and shoes queries
  2. Pulls the first result of each (with a real product URL)
  3. Runs the full pipeline: cache_mart_results -> embed -> tag (with the
     single-garment gate) -> rembg polish
  4. Discovers candidates and renders a collage

Output: N PNGs saved to project root as `collage_NN_<label>.png`.

Usage:
    cd backend && python3 -m scripts.test_collage_quality [--samples 3]

Costs ~9 SerpAPI credits per full run (3 samples x 3 categories).
Cleans up all seeded products and generated outfits at end.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
_project_root = _backend_root.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

import psycopg2  # noqa: E402
from psycopg2.extras import RealDictCursor  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("collage_quality")


# Each sample set is 3 live Mart queries — one per category. We pull real
# Google Shopping results (with real affiliate/product URLs) so the test
# reflects the distribution of photos production will actually see.
# Queries biased toward studio / white-background / hanger shots to
# stack the odds toward single-garment photos; the tagger's
# single_garment gate filters any stack/collection/lifestyle that slips
# through.
QUERY_SETS = [
    (
        "01_casual_mixed",
        [
            ("top", "men white crewneck t-shirt product photo"),
            ("pants", "men dark indigo slim jeans front view"),
            ("shoes", "men white leather sneakers studio shot"),
            ("outerwear", "men denim jacket blue product photo"),
        ],
    ),
    (
        "02_elevated",
        [
            ("top", "mens oxford button down shirt blue"),
            ("pants", "men khaki chinos front view product"),
            ("shoes", "men brown leather loafers studio photo"),
            ("outerwear", "men navy blazer front product photo"),
        ],
    ),
    (
        "03_sporty",
        [
            ("top", "men black hoodie plain front product"),
            ("pants", "men black joggers front view product"),
            ("shoes", "men black running shoes side view"),
            ("outerwear", "men black windbreaker jacket front product"),
        ],
    ),
]


def _fetch_mart_candidates(category: str, query: str, n: int = 8, retries: int = 3) -> list[dict]:
    """
    Return up to N real Mart candidates for this query. The caller cycles
    through them until one passes the tagger's single_garment gate. This
    mirrors what inspo generation itself will need to do — Mart returns a
    mix of stacked-collection and single-garment photos, and we want the
    first photo that's usable, not literally the first result.

    SearchService uses a 3s SerpAPI timeout (fast-path UX). On timeout it
    quietly returns mock placeholder data; we detect that and retry.
    """
    from services.mart.search_service import SearchService

    svc = SearchService()
    for attempt in range(retries):
        results = svc.search_products(query=query, max_results=n)
        real = []
        for r in results:
            img = r.get("image_url", "")
            url = r.get("product_url", "")
            if img and url and "placeholder.com" not in img and "example.com" not in url:
                r["_category"] = category
                real.append(r)
        if real:
            return real
        logger.info(f"  attempt {attempt + 1}/{retries} got only mock/empty for '{query}', retrying...")
    logger.warning(f"  no usable Mart candidates for '{query}' after {retries} attempts")
    return []


async def seed_and_render(label: str, queries: list[tuple[str, str]], user_id: str) -> str | None:
    """Live Mart fetch -> cache pipeline (embed + tag-gated + polish) -> outfit -> collage."""
    from methods.generation.inspo import create_inspo_outfits, product_to_generation_item
    from services.mart_cache.pipeline import cache_mart_results
    from services.outfit_candidates import discover_candidates
    from services.outfit_candidates.collage_render import render_inspo_collage
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    logger.info(f"\n=== {label} ===")

    # For each (category, query) pair, pull N Mart candidates and cache them
    # one at a time until one passes the single_garment gate. Caps at N so a
    # category with all-bad photos doesn't burn through the whole result set.
    # Track the affiliate URLs we accepted so we can scope the outfit to
    # JUST this sample's items (not the accumulated catalog across samples).
    sample_affiliate_urls: list[str] = []
    for cat, query in queries:
        candidates = _fetch_mart_candidates(cat, query)
        for product in candidates:
            product.pop("_category", None)
            summary = await cache_mart_results(
                [product], db, category_hint=cat, embed=True, tag=True, polish=True
            )
            if summary["inserted"] >= 1:
                logger.info(
                    f"  '{query}' -> '{product.get('title', '')[:50]}' ({cat}): "
                    f"accepted (after {summary['rejected_multi']} rejects)"
                )
                sample_affiliate_urls.append(product.get("product_url", ""))
                break
            if summary["rejected_multi"]:
                logger.info(
                    f"  '{product.get('title', '')[:50]}' rejected (multi-garment), trying next"
                )
        else:
            logger.warning(f"  NO single-garment photo found for {cat} ('{query}')")

    # Discover is catalog-wide; we restrict to THIS sample's items so the
    # test renders what the aesthetic fixture just seeded, not whatever
    # earlier samples left behind. Production inspo generation will do an
    # analogous scope — curated pool per request.
    full_pool = discover_candidates(db, user_id=user_id, limit=50)
    candidates = [c for c in full_pool if c.get("affiliate_url") in sample_affiliate_urls]
    logger.info(f"  pool: {len(candidates)} items (from {len(full_pool)} catalog-wide)")

    # Real generation: convert to generation item shape, run styled generation
    pool = [product_to_generation_item(c) for c in candidates]
    outfits = create_inspo_outfits(pool, count=1)
    if outfits:
        logger.info(
            f"  outfit: {[(i['item_id'][:8], i['category']) for i in outfits[0]['items']]} "
            f"score={outfits[0]['score']:.3f}"
        )
    if not outfits:
        logger.warning("  no outfits built — catalog too thin")
        return None

    items = [{"id": i["item_id"], "source": i.get("source", "product_library")} for i in outfits[0]["items"]]
    canvas_h = 1400 if len(items) >= 4 else 1100
    png = await render_inspo_collage(items, db, canvas_size=(800, canvas_h))
    if not png:
        logger.warning("  collage render returned None")
        return None

    out_path = _project_root / f"collage_{label}.png"
    out_path.write_bytes(png)
    logger.info(f"  → {out_path.name} ({len(png):,} bytes)")

    for item in outfits[0]["items"]:
        name = (item.get("name") or "?")[:55]
        attrs = item.get("attributes") or {}
        logger.info(
            f"    [{item.get('category')}] {name} (aesthetic={attrs.get('aesthetic')}, colors={attrs.get('colors')})"
        )
    return str(out_path)


def cleanup_recent():
    from utils.config import DATABASE_CONFIG

    conn = psycopg2.connect(**DATABASE_CONFIG, connect_timeout=10)
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM inspo_item_taps WHERE tapped_at > NOW() - INTERVAL '10 minutes'")
        cur.execute("DELETE FROM inspo_outfit_swipes WHERE swiped_at > NOW() - INTERVAL '10 minutes'")
        cur.execute("DELETE FROM inspo_outfits WHERE created_at > NOW() - INTERVAL '10 minutes'")
        cur.execute(
            "DELETE FROM product_library WHERE source_type = 'mart_cached' "
            "AND created_at > NOW() - INTERVAL '10 minutes'"
        )
        conn.commit()
        logger.info("cleaned up recent test products + outfits")
    finally:
        conn.close()


async def main(samples: int):
    from utils.config import DATABASE_CONFIG

    conn = psycopg2.connect(**DATABASE_CONFIG, connect_timeout=10, cursor_factory=RealDictCursor)
    try:
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users ORDER BY created_at DESC LIMIT 1")
        row = cur.fetchone()
        user_id = str(row["user_id"])
    finally:
        conn.close()
    logger.info(f"using user {user_id[:8]}...")

    try:
        for label, query_list in QUERY_SETS[:samples]:
            await seed_and_render(label, query_list, user_id)
    finally:
        cleanup_recent()

    logger.info("=" * 60)
    logger.info(f"Generated {samples} collage samples at project root (collage_*.png)")
    logger.info("Review them and compare against old inspo_collage_sample.png")
    logger.info("=" * 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=3, help="how many query sets to run (max 3)")
    args = parser.parse_args()
    asyncio.run(main(samples=args.samples))
