#!/usr/bin/env python3
"""
Phase 1A+B: Re-tag existing items + seed a proper catalog.

1A — Re-tag: Runs the improved tagger (with aesthetic disambiguation) on
     every active product that has an image_url. Overwrites stale attributes.
     Also deactivates test/synthetic items and deduplicates.

1B — Seed: Populates product_library with ~200+ real Mart items across all
     9 aesthetics, covering tops/bottoms/shoes/outerwear per aesthetic.
     Each item is: searched → tagged → embedded → polished.

Usage:
    cd backend && python3 -m scripts.retag_and_seed

Flags:
    --retag-only    Skip seeding, only re-tag existing items
    --seed-only     Skip re-tagging, only seed new items
    --dry-run       Print what would be done without writing to DB
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv

load_dotenv(_backend_root / ".env")

import psycopg2
import psycopg2.extras
from psycopg2.extras import RealDictCursor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("retag_and_seed")


# ============================================================================
# Phase 1A: Re-tag existing items
# ============================================================================


async def cleanup_and_retag(dry_run: bool = False):
    """
    Clean up the existing catalog and re-tag with the improved tagger.

    Steps:
      1. Deactivate test/synthetic items
      2. Deduplicate (keep newest, deactivate older dupes by affiliate_url)
      3. Re-tag all remaining active items with the improved tagger
    """
    from utils.config import DATABASE_CONFIG

    conn = psycopg2.connect(**DATABASE_CONFIG, connect_timeout=10)
    cur = conn.cursor(cursor_factory=RealDictCursor)

    # Step 1: Deactivate test items
    cur.execute(
        "SELECT id, name FROM product_library WHERE name LIKE %s AND active = TRUE",
        ("%PGVECTOR TEST%",),
    )
    test_items = cur.fetchall()
    if test_items:
        if not dry_run:
            cur.execute(
                "UPDATE product_library SET active = FALSE WHERE name LIKE %s",
                ("%PGVECTOR TEST%",),
            )
            conn.commit()
        logger.info(f"Deactivated {len(test_items)} test items")

    # Step 2: Deduplicate by affiliate_url (keep newest)
    cur.execute(
        """
        SELECT affiliate_url, COUNT(*) as cnt
        FROM product_library
        WHERE active = TRUE AND affiliate_url IS NOT NULL AND affiliate_url != ''
        GROUP BY affiliate_url
        HAVING COUNT(*) > 1
        """
    )
    dupes = cur.fetchall()
    deactivated_dupes = 0
    for dupe in dupes:
        cur.execute(
            """
            SELECT id FROM product_library
            WHERE affiliate_url = %s AND active = TRUE
            ORDER BY created_at DESC
            """,
            (dupe["affiliate_url"],),
        )
        ids = [r["id"] for r in cur.fetchall()]
        # Keep the newest (first), deactivate the rest
        to_deactivate = ids[1:]
        if to_deactivate and not dry_run:
            cur.execute(
                "UPDATE product_library SET active = FALSE WHERE id = ANY(%s)",
                (to_deactivate,),
            )
            conn.commit()
        deactivated_dupes += len(to_deactivate)
    if deactivated_dupes:
        logger.info(f"Deactivated {deactivated_dupes} duplicate items")

    # Step 3: Re-tag all active items
    cur.execute(
        """
        SELECT id, name, image_url, category
        FROM product_library
        WHERE active = TRUE AND image_url IS NOT NULL AND image_url != ''
        ORDER BY created_at DESC
        """
    )
    items = cur.fetchall()
    conn.close()

    logger.info(f"\nRe-tagging {len(items)} active items with improved tagger...")

    from services.product_library.tagger import tag_product_image
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    tagged = 0
    failed = 0

    for item in items:
        try:
            attrs = await tag_product_image(item["image_url"], title=item["name"] or "")
            if not attrs:
                logger.warning(f"  SKIP (empty): {item['name'][:50]}")
                failed += 1
                continue

            if not dry_run:
                with db.get_connection() as conn2:
                    cur2 = conn2.cursor()
                    cur2.execute(
                        "UPDATE product_library SET attributes = %s WHERE id = %s",
                        (psycopg2.extras.Json(attrs), item["id"]),
                    )

            aesthetic = attrs.get("aesthetic", "?")
            formality = attrs.get("formality", "?")
            logger.info(
                f"  [{item['category']:10s}] aesthetic={aesthetic:12s} "
                f"formality={formality} {item['name'][:40]}"
            )
            tagged += 1

        except Exception as e:
            logger.warning(f"  FAIL: {item['name'][:40]} — {e}")
            failed += 1

        # Rate limit — Gemini free tier
        await asyncio.sleep(0.3)

    logger.info(f"\nRe-tag complete: {tagged} tagged, {failed} failed")
    return tagged


# ============================================================================
# Phase 1B: Seed catalog
# ============================================================================

# Diverse queries across all 9 aesthetics × 4 categories.
# Each query is (category, search_query). Aiming for 2-3 products per query,
# ~200+ total items after dedup and single-garment filtering.
SEED_QUERIES: list[tuple[str, str]] = [
    # === STREETWEAR ===
    ("top", "mens oversized graphic tee black streetwear"),
    ("top", "mens cropped hoodie streetwear"),
    ("top", "mens washed vintage band tee"),
    ("pants", "mens cargo pants black streetwear"),
    ("pants", "mens wide leg baggy jeans light wash"),
    ("pants", "mens track pants side stripe"),
    ("shoes", "mens jordan 1 mid sneakers"),
    ("shoes", "mens chunky platform sneakers white"),
    ("shoes", "mens nike dunk low sneakers"),
    ("outerwear", "mens varsity bomber jacket"),
    ("outerwear", "mens oversized denim jacket"),

    # === MINIMALIST ===
    ("top", "mens plain white fitted t shirt"),
    ("top", "mens gray merino wool crew neck sweater"),
    ("top", "mens black mock neck long sleeve"),
    ("pants", "mens slim black trousers minimal"),
    ("pants", "mens tapered navy chinos slim"),
    ("pants", "mens charcoal wool blend pants"),
    ("shoes", "mens white leather minimal sneakers"),
    ("shoes", "mens black chelsea boots leather"),
    ("shoes", "mens suede desert boots sand"),
    ("outerwear", "mens black minimal overcoat wool"),
    ("outerwear", "mens navy bomber jacket minimal"),

    # === CLASSIC ===
    ("top", "mens light blue oxford button down shirt"),
    ("top", "mens navy polo shirt ralph lauren"),
    ("top", "mens white dress shirt slim fit"),
    ("pants", "mens khaki chinos classic fit"),
    ("pants", "mens gray flannel wool trousers"),
    ("pants", "mens navy dress pants slim"),
    ("shoes", "mens brown penny loafers leather"),
    ("shoes", "mens white canvas sneakers jack purcell"),
    ("shoes", "mens oxford dress shoes brown"),
    ("outerwear", "mens navy blazer classic fit"),
    ("outerwear", "mens cable knit cardigan cotton"),

    # === EDGY ===
    ("top", "mens black motorcycle tee graphic"),
    ("top", "mens distressed band tee vintage"),
    ("top", "mens black turtleneck slim fit"),
    ("pants", "mens black skinny jeans distressed"),
    ("pants", "mens black leather pants slim"),
    ("pants", "mens dark wash slim jeans"),
    ("shoes", "mens black combat boots leather"),
    ("shoes", "mens black chelsea boots pointed"),
    ("outerwear", "mens black leather biker jacket"),
    ("outerwear", "mens black denim jacket distressed"),

    # === PREPPY ===
    ("top", "mens pastel pink polo shirt"),
    ("top", "mens striped rugby shirt"),
    ("top", "mens gingham button down shirt"),
    ("pants", "mens chino shorts flat front khaki"),
    ("pants", "mens straight leg chinos green"),
    ("shoes", "mens boat shoes leather brown"),
    ("shoes", "mens white tennis sneakers leather"),
    ("outerwear", "mens navy quilted vest"),
    ("outerwear", "mens cotton crewneck sweater cable knit"),

    # === ATHLEISURE ===
    ("top", "mens performance tee dri-fit black"),
    ("top", "mens zip up hoodie athletic"),
    ("top", "mens compression long sleeve"),
    ("pants", "mens joggers tapered black athletic"),
    ("pants", "mens running shorts black"),
    ("shoes", "mens running shoes nike black"),
    ("shoes", "mens adidas ultraboost sneakers"),
    ("outerwear", "mens windbreaker jacket lightweight"),

    # === RUGGED ===
    ("top", "mens flannel shirt plaid red"),
    ("top", "mens henley shirt waffle knit"),
    ("pants", "mens work pants canvas brown"),
    ("pants", "mens straight leg dark jeans"),
    ("shoes", "mens leather work boots brown"),
    ("shoes", "mens hiking boots waterproof"),
    ("outerwear", "mens waxed cotton jacket field"),
    ("outerwear", "mens sherpa lined denim jacket"),

    # === BOHEMIAN ===
    ("top", "mens linen shirt relaxed fit white"),
    ("top", "mens embroidered peasant shirt"),
    ("pants", "mens linen drawstring pants"),
    ("pants", "mens relaxed fit corduroy pants"),
    ("shoes", "mens leather sandals brown"),
    ("shoes", "mens suede ankle boots tan"),
    ("outerwear", "mens open knit cardigan"),

    # === SMART-CASUAL ===
    ("top", "mens unstructured button down linen"),
    ("top", "mens merino polo slim fit"),
    ("top", "mens cotton henley long sleeve"),
    ("pants", "mens stretch chinos slim fit navy"),
    ("pants", "mens tailored joggers charcoal"),
    ("shoes", "mens leather sneakers white minimal"),
    ("shoes", "mens suede loafers navy"),
    ("outerwear", "mens unstructured cotton blazer"),
    ("outerwear", "mens light knit zip jacket"),
]


async def seed_catalog(dry_run: bool = False) -> int:
    """Seed the catalog with diverse Mart items across all aesthetics."""
    from services.mart_cache.pipeline import cache_mart_results
    from services.mart.search_service import SearchService
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    svc = SearchService()
    inserted = 0
    skipped = 0
    rejected = 0
    total_queries = len(SEED_QUERIES)

    logger.info(f"\n{'='*60}")
    logger.info(f"SEEDING CATALOG: {total_queries} queries across 9 aesthetics")
    logger.info(f"{'='*60}")

    for i, (cat, query) in enumerate(SEED_QUERIES):
        logger.info(f"\n[{i+1}/{total_queries}] [{cat}] {query}")

        try:
            results = svc.search_products(query=query, max_results=3)
            if not results:
                logger.warning(f"  No results from SerpAPI")
                skipped += 1
                continue

            # Pick the first result with a valid image
            picked = []
            for r in results:
                img = r.get("image_url", "")
                url = r.get("product_url", "")
                if img and url and "placeholder" not in img:
                    picked.append(r)
                    if len(picked) >= 2:  # Take up to 2 per query for variety
                        break

            if not picked:
                logger.warning(f"  No valid images in results")
                skipped += 1
                continue

            if dry_run:
                for p in picked:
                    logger.info(f"  [DRY RUN] Would cache: {p.get('title', '')[:50]}")
                inserted += len(picked)
                continue

            summary = await cache_mart_results(
                picked, db, category_hint=cat, embed=True, tag=True, polish=True
            )
            inserted += summary["inserted"]
            rejected += summary.get("rejected_multi", 0)

            for p in picked:
                logger.info(f"  → {p.get('title', '')[:55]}")

        except Exception as e:
            logger.error(f"  ERROR: {e}")
            skipped += 1

        # Rate limit SerpAPI (free tier: 100/month)
        await asyncio.sleep(1.0)

    logger.info(f"\n{'='*60}")
    logger.info(
        f"SEED COMPLETE: {inserted} inserted, {rejected} rejected (multi-garment), "
        f"{skipped} skipped"
    )
    logger.info(f"{'='*60}")
    return inserted


# ============================================================================
# Main
# ============================================================================


async def main():
    parser = argparse.ArgumentParser(description="Re-tag + seed product catalog")
    parser.add_argument("--retag-only", action="store_true")
    parser.add_argument("--seed-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not args.seed_only:
        logger.info("=" * 60)
        logger.info("PHASE 1A: CLEANUP + RE-TAG")
        logger.info("=" * 60)
        await cleanup_and_retag(dry_run=args.dry_run)

    if not args.retag_only:
        logger.info("\n" + "=" * 60)
        logger.info("PHASE 1B: SEED CATALOG")
        logger.info("=" * 60)
        await seed_catalog(dry_run=args.dry_run)

    # Final stats
    from utils.config import DATABASE_CONFIG

    conn = psycopg2.connect(**DATABASE_CONFIG, connect_timeout=10)
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        """
        SELECT
            COUNT(*) as total,
            COUNT(attributes->>'aesthetic') as tagged,
            COUNT(display_image_data) as with_cutouts
        FROM product_library WHERE active = TRUE
        """
    )
    r = cur.fetchone()
    cur.execute(
        """
        SELECT attributes->>'aesthetic' as aesthetic, COUNT(*) as cnt
        FROM product_library
        WHERE active = TRUE AND attributes->>'aesthetic' IS NOT NULL
        GROUP BY attributes->>'aesthetic'
        ORDER BY cnt DESC
        """
    )
    dist = cur.fetchall()
    conn.close()

    logger.info(f"\n{'='*60}")
    logger.info("FINAL CATALOG STATE")
    logger.info(f"  Total active: {r['total']}")
    logger.info(f"  With aesthetic tag: {r['tagged']}")
    logger.info(f"  With cutouts: {r['with_cutouts']}")
    logger.info(f"\n  Aesthetic distribution:")
    for d in dist:
        logger.info(f"    {d['aesthetic']:15s} {d['cnt']}")
    logger.info("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
