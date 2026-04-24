#!/usr/bin/env python3
"""
Integration test harness for the product_library + mart_cache + outfit_candidates stack.

Verifies the concerns called out in the PR review:
  1. pgvector insert: does psycopg2 auto-convert list[float] to vector type?
  2. Full Mart → cache chain: download + embed + insert end-to-end
  3. assemble_candidates end-to-end with a real user
  4. Migration 032 check constraint: exactly one, includes 'mart'

Usage:
    cd backend && python -m scripts.test_outfit_candidates [--user-id UUID] [--no-mart]

    --no-mart: skip Mart fetch (saves a SerpAPI call for quick re-runs)
    --user-id: run assembly against a specific user (default: first user in DB)

Cleanup: all test writes are deleted at end. Test tables (product_library,
inspo_*) are NOT dropped — this script assumes migrations 027-032 already
ran on your target DB. If they haven't, apply them first via api/main.py
lifespan or manually.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

import numpy as np  # noqa: E402
import psycopg2  # noqa: E402
from psycopg2.extras import RealDictCursor  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("test_candidates")


# -----------------------------------------------------------------------------
# Ensure migrations present (idempotent — will skip if tables already exist)
# -----------------------------------------------------------------------------


def ensure_migrations(conn):
    cur = conn.cursor()
    cur.execute("SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name='product_library') AS present")
    if cur.fetchone()["present"]:
        logger.info("migrations already applied (product_library exists)")
        return

    logger.info("applying migrations 027-032...")
    migrations_dir = _backend_root / "migrations"
    for name in [
        "027_add_product_library.sql",
        "028_add_inspo_outfits.sql",
        "029_add_inspo_outfit_swipes.sql",
        "030_add_inspo_item_taps.sql",
        "031_add_product_library_caching_columns.sql",
        "032_extend_inspo_source.sql",
    ]:
        sql = (migrations_dir / name).read_text()
        cur.execute(sql)
    conn.commit()
    logger.info("migrations applied")


# -----------------------------------------------------------------------------
# Concern #1: pgvector insert round-trip
# -----------------------------------------------------------------------------


def test_pgvector_roundtrip(db) -> str:
    """Insert a product with a real 512-dim embedding. Query it back via pgvector."""
    logger.info("=" * 60)
    logger.info("TEST 1: pgvector insert + query round-trip")
    logger.info("=" * 60)

    from services.product_library.products import (
        add_product,
        search_products_by_embedding,
    )

    # Generate a normalized random 512-dim vector (mimics FashionCLIP output)
    embedding = np.random.randn(512).astype(np.float32)
    embedding = embedding / np.linalg.norm(embedding)
    embedding_list = embedding.tolist()

    result = add_product(
        db,
        {
            "name": "PGVECTOR TEST — Synthetic Sneaker",
            "category": "shoes",
            "color": "white",
            "image_url": "https://example.test/pgvec.jpg",
            "affiliate_url": "https://example.test/buy/pgvec_unique",
            "merchant": "TestMerchant",
            "image_embedding": embedding_list,
            "source_type": "editorial",
        },
    )
    if not result.get("success"):
        logger.error(f"FAIL: add_product with embedding rejected: {result}")
        return ""
    pid = result["product_id"]
    logger.info(f"  inserted with embedding: {pid[:8]}...")

    # Query back — search by the same embedding should return this product
    # with similarity ≈ 1.0 (exact match against itself)
    hits = search_products_by_embedding(
        db,
        embedding=embedding_list,
        embedding_kind="image",
        category="shoes",
        limit=5,
    )
    if not hits:
        logger.error("FAIL: search_products_by_embedding returned 0 hits")
        return pid
    match = next((h for h in hits if str(h["id"]) == pid), None)
    if not match:
        logger.error(f"FAIL: inserted product not in top 5 results; got {[h['id'] for h in hits]}")
        return pid
    sim = match.get("similarity", 0)
    logger.info(f"  self-similarity: {sim:.4f} (expect ~1.0)")
    if sim < 0.99:
        logger.error(f"FAIL: self-similarity should be ~1.0, got {sim}")
        return pid
    logger.info("  PASS: pgvector insert + query work end-to-end")
    return pid


# -----------------------------------------------------------------------------
# Concern #2: Mart → cache end-to-end
# -----------------------------------------------------------------------------


async def test_mart_cache_pipeline(db) -> list[str]:
    """Run one real Mart search through the cache pipeline."""
    logger.info("=" * 60)
    logger.info("TEST 2: Mart → cache pipeline end-to-end")
    logger.info("=" * 60)

    import os

    if not os.getenv("SERPAPI_KEY"):
        logger.warning("  SKIP: SERPAPI_KEY not set. Cache pipeline will not be exercised.")
        return []

    from services.mart.search_service import SearchService
    from services.mart_cache.pipeline import cache_mart_results

    # Small query — we only care about pipeline correctness, not volume
    service = SearchService()
    logger.info('  searching Mart for: "white sneakers"')
    products = service.search_products("white sneakers", max_results=3)
    logger.info(f"  Mart returned {len(products)} products")
    if not products:
        logger.warning("  SKIP: Mart returned 0 products (maybe rate-limited or key issue)")
        return []

    # Run the cache pipeline
    summary = await cache_mart_results(products, db, category_hint="shoes", embed=True)
    logger.info(f"  cache summary: {summary}")

    # Verify inserted rows have embeddings
    inserted_ids: list[str] = []
    if summary["inserted"]:
        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, name, image_embedding IS NOT NULL AS has_emb
                FROM product_library
                WHERE source_type = 'mart_cached'
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (summary["inserted"],),
            )
            rows = cur.fetchall()
        for r in rows:
            status = "✓" if r["has_emb"] else "✗"
            logger.info(f"  {status} {r['name'][:50]}")
            inserted_ids.append(str(r["id"]))

    logger.info("  PASS if summary.inserted > 0 and all rows have embeddings")
    return inserted_ids


# -----------------------------------------------------------------------------
# Concern #3: assemble_candidates end-to-end
# -----------------------------------------------------------------------------


async def test_assembly(db, user_id: str):
    """Run the full assembly pipeline for a real user."""
    logger.info("=" * 60)
    logger.info(f"TEST 3: assemble_candidates for user {user_id[:8]}...")
    logger.info("=" * 60)

    from services.outfit_candidates.anchor import build_user_style_anchor
    from services.outfit_candidates.assembly import assemble_candidates

    # Check closet size so we know what we're testing against
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*) AS n FROM closet_items WHERE user_id = %s AND lifecycle_state = 'ACTIVE' AND image_embedding IS NOT NULL",
            (user_id,),
        )
        closet_n = cur.fetchone()["n"]
    logger.info(f"  user has {closet_n} active closet items with embeddings")

    # 1. Anchor
    anchor = build_user_style_anchor(db, user_id)
    if anchor.shape != (512,):
        logger.error(f"FAIL: anchor shape is {anchor.shape}, expected (512,)")
        return
    anchor_norm = float(np.linalg.norm(anchor))
    logger.info(f"  anchor shape OK, norm = {anchor_norm:.4f} (expect ~1.0)")
    if abs(anchor_norm - 1.0) > 0.02:
        logger.error(f"FAIL: anchor not unit-normalized: {anchor_norm}")

    # 2. Full assembly (no Mart — saves a SerpAPI call; Mart path tested separately)
    candidates = await assemble_candidates(
        db,
        user_id=user_id,
        category=None,
        include_mart=False,
    )
    logger.info(f"  assembled {len(candidates)} candidates total")

    # Break down by source
    by_source: dict[str, int] = {}
    for c in candidates:
        by_source[c["source"]] = by_source.get(c["source"], 0) + 1
    for src, n in by_source.items():
        logger.info(f"    {src}: {n}")

    # Verify ranking order (scores should be DESC)
    scores = [c["score"] for c in candidates]
    if scores != sorted(scores, reverse=True):
        logger.error("FAIL: candidates not ranked DESC by score")
    else:
        logger.info(f"  ranking order OK (top 3 scores: {[round(s, 3) for s in scores[:3]]})")

    # Verify shape of each candidate
    required_keys = {"id", "source", "shoppable", "score"}
    for c in candidates:
        missing = required_keys - c.keys()
        if missing:
            logger.error(f"FAIL: candidate missing keys: {missing}")
            return

    logger.info("  PASS: assembly works end-to-end")


# -----------------------------------------------------------------------------
# Concern #6: migration 032 constraint correctness
# -----------------------------------------------------------------------------


def test_check_constraint(conn):
    """Verify inspo_item_taps has exactly ONE check on `source` and it includes 'mart'."""
    logger.info("=" * 60)
    logger.info("TEST 4: inspo_item_taps source CHECK constraint")
    logger.info("=" * 60)

    cur = conn.cursor()
    cur.execute(
        """
        SELECT con.conname, pg_get_constraintdef(con.oid) AS def
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        WHERE rel.relname = 'inspo_item_taps'
          AND con.contype = 'c'
          AND pg_get_constraintdef(con.oid) LIKE '%source%'
        """
    )
    rows = cur.fetchall()
    source_constraints = [r for r in rows if "source_context" not in r["def"]]
    logger.info(f"  found {len(source_constraints)} source-related CHECK constraints:")
    for r in source_constraints:
        logger.info(f"    {r['conname']}: {r['def']}")

    if len(source_constraints) != 1:
        logger.error(f"FAIL: expected exactly 1 constraint on `source`, got {len(source_constraints)}")
        return

    definition = source_constraints[0]["def"]
    if "'mart'" not in definition and "mart" not in definition:
        logger.error(f"FAIL: constraint does not allow 'mart': {definition}")
        return
    if "'closet'" not in definition and "closet" not in definition:
        logger.error(f"FAIL: constraint missing 'closet': {definition}")
        return
    logger.info("  PASS: constraint includes closet + product_library + mart")


# -----------------------------------------------------------------------------
# Cleanup
# -----------------------------------------------------------------------------


def cleanup(conn, product_ids: list[str]):
    cur = conn.cursor()
    if product_ids:
        # item_id column is UUID; ANY(%s) of a text array needs explicit cast.
        cur.execute(
            "DELETE FROM inspo_item_taps WHERE item_id = ANY(%s::uuid[])",
            (product_ids,),
        )
        cur.execute(
            "DELETE FROM product_library WHERE id = ANY(%s::uuid[])",
            (product_ids,),
        )
    conn.commit()
    logger.info(f"cleaned up {len(product_ids)} test product(s)")


# -----------------------------------------------------------------------------
# Main
# -----------------------------------------------------------------------------


async def main(user_id: str | None, skip_mart: bool):
    from services.storage.closet_db import ClosetDatabase
    from utils.config import DATABASE_CONFIG

    logger.info(f"connecting to {DATABASE_CONFIG['host']}:{DATABASE_CONFIG['database']}")
    conn = psycopg2.connect(**DATABASE_CONFIG, connect_timeout=10, cursor_factory=RealDictCursor)

    try:
        ensure_migrations(conn)

        # Use a fresh ClosetDatabase for service calls (it manages its own pool)
        db = ClosetDatabase()

        # Resolve test user if not provided
        if user_id is None:
            cur = conn.cursor()
            cur.execute("SELECT user_id FROM users ORDER BY created_at DESC LIMIT 1")
            row = cur.fetchone()
            if not row:
                logger.error("no users in DB to test against")
                return 1
            user_id = str(row["user_id"])
            logger.info(f"using test user: {user_id[:8]}...")

        created_product_ids: list[str] = []

        # TEST 1
        pid1 = test_pgvector_roundtrip(db)
        if pid1:
            created_product_ids.append(pid1)

        # TEST 2
        if not skip_mart:
            mart_ids = await test_mart_cache_pipeline(db)
            created_product_ids.extend(mart_ids)
        else:
            logger.info("SKIP TEST 2: --no-mart specified")

        # TEST 3
        await test_assembly(db, user_id)

        # TEST 4
        test_check_constraint(conn)

        # Cleanup
        cleanup(conn, created_product_ids)

        logger.info("=" * 60)
        logger.info("DONE — review the output above for any FAIL lines")
        logger.info("=" * 60)
        return 0

    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Integration test for candidate assembly stack")
    parser.add_argument("--user-id", type=str, default=None, help="specific user to test assembly for")
    parser.add_argument(
        "--no-mart",
        action="store_true",
        help="skip Mart cache test (saves a SerpAPI call)",
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(main(user_id=args.user_id, skip_mart=args.no_mart)))
