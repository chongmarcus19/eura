#!/usr/bin/env python3
"""
Runs the catalog gap mapper — identifies distribution holes and fills them
with targeted SerpAPI queries.

Usage:
    # Dry run — see what queries would be generated, no API calls
    cd backend && python3 -m scripts.run_gap_mapper --dry-run

    # Execute — actually run queries and populate catalog
    cd backend && python3 -m scripts.run_gap_mapper

    # Limit total queries (SerpAPI budget protection)
    cd backend && python3 -m scripts.run_gap_mapper --max-queries 50

    # Include womens coverage (doubles query count)
    cd backend && python3 -m scripts.run_gap_mapper --genders mens,womens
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("gap_mapper_runner")


async def main():
    parser = argparse.ArgumentParser(description="Fill catalog distribution gaps via LLM + SerpAPI")
    parser.add_argument("--dry-run", action="store_true", help="Print queries, don't execute")
    parser.add_argument("--target", type=int, default=10, help="Target items per (aesthetic, category) cell")
    parser.add_argument("--max-gaps", type=int, default=None, help="Max gap cells to process")
    parser.add_argument("--max-queries", type=int, default=50, help="Max total SerpAPI queries (budget cap)")
    parser.add_argument("--genders", type=str, default="mens", help="Comma-separated: mens,womens")
    args = parser.parse_args()

    from services.mart_cache.gap_mapper import (
        analyze_catalog_distribution,
        identify_gaps,
        plan_gap_fill,
        execute_gap_fill,
    )
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    genders = [g.strip() for g in args.genders.split(",") if g.strip()]

    # Phase 1: Analyze current distribution
    logger.info("=" * 60)
    logger.info("PHASE 1: CATALOG ANALYSIS")
    logger.info("=" * 60)

    distribution = analyze_catalog_distribution(db)
    total = sum(distribution.values())
    logger.info(f"Current catalog: {total} items across {len(distribution)} cells")

    # Group by aesthetic for readability
    by_aesthetic: dict[str, dict[str, int]] = {}
    for (aes, cat), cnt in distribution.items():
        by_aesthetic.setdefault(aes, {})[cat] = cnt

    for aes in sorted(by_aesthetic):
        cats = by_aesthetic[aes]
        total_aes = sum(cats.values())
        cats_str = ", ".join(f"{c}:{n}" for c, n in sorted(cats.items()))
        logger.info(f"  {aes:15s} ({total_aes:3d}) — {cats_str}")

    # Phase 2: Identify gaps + generate queries
    logger.info("")
    logger.info("=" * 60)
    logger.info(f"PHASE 2: GAP IDENTIFICATION (target={args.target} per cell, genders={genders})")
    logger.info("=" * 60)

    gaps = identify_gaps(distribution, target_per_cell=args.target, genders=genders)
    if args.max_gaps:
        gaps = gaps[: args.max_gaps]

    logger.info(f"Identified {len(gaps)} gaps")
    for g in gaps[:20]:
        marker = "[EMPTY]" if g.current_count == 0 else "       "
        logger.info(
            f"  {marker} {g.aesthetic:15s} {g.category:10s} {g.gender:6s} "
            f"{g.current_count:2d}/{g.target_count} (need {g.deficit})"
        )
    if len(gaps) > 20:
        logger.info(f"  ... and {len(gaps) - 20} more")

    if not gaps:
        logger.info("No gaps! Catalog looks complete.")
        return

    # Phase 3: Plan queries
    logger.info("")
    logger.info("=" * 60)
    logger.info("PHASE 3: QUERY GENERATION")
    logger.info("=" * 60)

    plan = await plan_gap_fill(
        db,
        target_per_cell=args.target,
        max_gaps=args.max_gaps,
        genders=genders,
    )

    total_queries = sum(len(qs) for _, qs in plan)
    logger.info(f"Generated {total_queries} queries across {len(plan)} gap cells")

    # Phase 4: Execute (or dry run)
    logger.info("")
    logger.info("=" * 60)
    logger.info(f"PHASE 4: {'DRY RUN' if args.dry_run else 'EXECUTE'}")
    logger.info("=" * 60)

    summary = await execute_gap_fill(
        db, plan, max_queries_total=args.max_queries, dry_run=args.dry_run
    )

    logger.info("")
    logger.info("=" * 60)
    logger.info("SUMMARY")
    logger.info("=" * 60)
    for k, v in summary.items():
        logger.info(f"  {k}: {v}")

    # Final distribution
    if not args.dry_run:
        final = analyze_catalog_distribution(db)
        final_total = sum(final.values())
        logger.info(f"\nFinal catalog: {final_total} items (was {total}, delta +{final_total - total})")


if __name__ == "__main__":
    asyncio.run(main())
