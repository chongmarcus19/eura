#!/usr/bin/env python3
"""
Multi-sample collage quality probe.

Generates several collages from different product sets so you can visually
compare quality across:
  - Different aesthetics (minimalist, streetwear, classic — if tagger finds them)
  - Different product sources (on-model, flat-lay, isolated)
  - Different rembg models (u2net vs u2net_cloth_seg) for A/B comparison

Output: N PNGs saved to project root as `collage_NN_<label>.png`.

Usage:
    cd backend && python -m scripts.test_collage_quality [--samples 3]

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


# Curated sets of product-shaped dicts with stable Unsplash URLs.
# Bypasses SerpAPI flakiness — still exercises the FULL pipeline:
# cache_mart_results → FashionCLIP embed → Gemini tag → rembg polish.
# URLs intentionally mix flat-lay and on-model shots to test u2net_cloth_seg
# across both cases.
PRODUCT_SETS = [
    # Set 1: casual — mix of on-model and flat-lay
    (
        "01_casual_mixed",
        [
            {
                "title": "Men's White Crewneck T-Shirt",
                "brand": "Uniqlo",
                "price": "$19.90",
                "source": "Uniqlo",
                "image_url": "https://images.unsplash.com/photo-1583743814966-8936f5b7be1a?w=500",
                "product_url": "https://example.test/buy/white-tee-1",
                "product_id": "test_01_top",
                "_category": "top",
            },
            {
                "title": "Men's Dark Indigo Jeans",
                "brand": "Levi's",
                "price": "$79.00",
                "source": "Levi's",
                "image_url": "https://images.unsplash.com/photo-1542272604-787c3835535d?w=500",
                "product_url": "https://example.test/buy/jeans-1",
                "product_id": "test_01_pants",
                "_category": "pants",
            },
            {
                "title": "Men's White Leather Sneakers",
                "brand": "Common Projects",
                "price": "$420.00",
                "source": "Common Projects",
                "image_url": "https://images.unsplash.com/photo-1542291026-7eec264c27ff?w=500",
                "product_url": "https://example.test/buy/sneakers-1",
                "product_id": "test_01_shoes",
                "_category": "shoes",
            },
        ],
    ),
    # Set 2: elevated
    (
        "02_elevated",
        [
            {
                "title": "Men's Oxford Button Down Shirt",
                "brand": "J.Crew",
                "price": "$89.50",
                "source": "J.Crew",
                "image_url": "https://images.unsplash.com/photo-1596755094514-f87e34085b2c?w=500",
                "product_url": "https://example.test/buy/oxford-1",
                "product_id": "test_02_top",
                "_category": "top",
            },
            {
                "title": "Men's Khaki Chinos",
                "brand": "Dockers",
                "price": "$58.00",
                "source": "Dockers",
                "image_url": "https://images.unsplash.com/photo-1473966968600-fa801b869a1a?w=500",
                "product_url": "https://example.test/buy/chinos-1",
                "product_id": "test_02_pants",
                "_category": "pants",
            },
            {
                "title": "Men's Brown Leather Loafers",
                "brand": "Cole Haan",
                "price": "$180.00",
                "source": "Cole Haan",
                "image_url": "https://images.unsplash.com/photo-1533867617858-e7b97e060509?w=500",
                "product_url": "https://example.test/buy/loafers-1",
                "product_id": "test_02_shoes",
                "_category": "shoes",
            },
        ],
    ),
    # Set 3: sportier
    (
        "03_sporty",
        [
            {
                "title": "Men's Black Hoodie",
                "brand": "Nike",
                "price": "$65.00",
                "source": "Nike",
                "image_url": "https://images.unsplash.com/photo-1556821840-3a63f95609a7?w=500",
                "product_url": "https://example.test/buy/hoodie-1",
                "product_id": "test_03_top",
                "_category": "top",
            },
            {
                "title": "Men's Black Joggers",
                "brand": "Adidas",
                "price": "$55.00",
                "source": "Adidas",
                "image_url": "https://images.unsplash.com/photo-1552902019-ebcd97aa9aa0?w=500",
                "product_url": "https://example.test/buy/joggers-1",
                "product_id": "test_03_pants",
                "_category": "pants",
            },
            {
                "title": "Men's Running Shoes",
                "brand": "Nike",
                "price": "$120.00",
                "source": "Nike",
                "image_url": "https://images.unsplash.com/photo-1542291026-7eec264c27ff?w=500",
                "product_url": "https://example.test/buy/runners-1",
                "product_id": "test_03_shoes",
                "_category": "shoes",
            },
        ],
    ),
]


async def seed_and_render(label: str, products: list[dict], user_id: str) -> str | None:
    """Seed mart-shaped dicts → cache pipeline (embed + tag + polish) → outfit → collage."""
    from services.mart_cache.pipeline import cache_mart_results
    from services.outfit_candidates import discover_candidates, select_outfits
    from services.outfit_candidates.collage_render import render_inspo_collage
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    logger.info(f"\n=== {label} ===")

    # Cache all products with their category hints (one product per call so
    # each gets the right category_hint)
    for product in products:
        cat = product.pop("_category", None)
        summary = await cache_mart_results([product], db, category_hint=cat, embed=True, tag=True, polish=True)
        logger.info(f"  cached '{product['title'][:40]}' ({cat}): {summary}")

    # Discover + build outfit
    candidates = discover_candidates(db, user_id=user_id, limit=20)
    outfits = select_outfits(candidates, count=1)
    if not outfits:
        logger.warning("  no outfits built — catalog too thin")
        return None

    items = [{"id": i["id"], "source": i["source"]} for i in outfits[0]["items"]]
    png = await render_inspo_collage(items, db, canvas_size=(800, 1000))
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
        for label, product_set in PRODUCT_SETS[:samples]:
            await seed_and_render(label, product_set, user_id)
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
