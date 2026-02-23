#!/usr/bin/env python3
"""
Backfill compatibility edges for all existing users.

Run once after deploying the compatibility graph migration, and again any time
COMPOSITE_WEIGHTS or edge-dimension logic changes (recomputing composite from
stored dimension values requires no model calls — just arithmetic).

Usage:
    python backfill_compatibility_graph.py               # all users
    python backfill_compatibility_graph.py --user <uuid> # single user
    python backfill_compatibility_graph.py --dry-run     # count pairs only
"""

import argparse
import logging
import sys
import time
from pathlib import Path

# Ensure backend root is on the path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


def backfill_user(user_id: str, db, dry_run: bool = False) -> int:
    """
    Compute and store all pairwise edges for a single user.
    Returns the number of edges written (0 if dry_run).
    """
    from services.compatibility import compute_edges_for_item, store_edges

    items = db.get_user_items(user_id, lifecycle_states=["ACTIVE"])
    n = len(items)
    pair_count = n * (n - 1) // 2

    if pair_count == 0:
        logger.info(f"  User {user_id[:8]}: {n} item(s) — no pairs to compute")
        return 0

    if dry_run:
        logger.info(f"  [dry-run] User {user_id[:8]}: {n} items → {pair_count} pairs")
        return 0

    t0 = time.time()
    all_edges = []
    for i, item in enumerate(items):
        others = items[:i] + items[i + 1:]
        edges = compute_edges_for_item(item, others)
        # Only keep canonical pairs (item_a_id < item_b_id) to avoid duplicates
        for e in edges:
            if str(e["item_a_id"]) == str(item["item_id"]) or e["item_a_id"] < e["item_b_id"]:
                all_edges.append(e)

    # Deduplicate by (item_a_id, item_b_id)
    seen = set()
    unique_edges = []
    for e in all_edges:
        key = (e["item_a_id"], e["item_b_id"])
        if key not in seen:
            seen.add(key)
            unique_edges.append(e)

    store_edges(unique_edges, db)
    elapsed = time.time() - t0
    logger.info(
        f"  User {user_id[:8]}: {n} items → {len(unique_edges)} edges in {elapsed:.1f}s"
    )
    return len(unique_edges)


def main():
    parser = argparse.ArgumentParser(description="Backfill compatibility graph edges")
    parser.add_argument("--user", help="Backfill a single user UUID only")
    parser.add_argument("--dry-run", action="store_true",
                        help="Count pairs only, write nothing")
    args = parser.parse_args()

    from services.storage.closet_db import ClosetDatabase
    db = ClosetDatabase()

    if args.user:
        user_ids = [args.user]
    else:
        # Fetch all users with at least one active item
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT DISTINCT user_id FROM closet_items
                WHERE lifecycle_state = 'ACTIVE'
            """)
            user_ids = [str(row["user_id"]) for row in cursor.fetchall()]

    logger.info(f"Backfilling {len(user_ids)} user(s)"
                + (" [dry-run]" if args.dry_run else ""))

    total_edges = 0
    for i, uid in enumerate(user_ids, 1):
        logger.info(f"[{i}/{len(user_ids)}] Processing user {uid[:8]}...")
        try:
            total_edges += backfill_user(uid, db, dry_run=args.dry_run)
        except Exception as e:
            logger.error(f"  Failed for user {uid[:8]}: {e}")

    logger.info(f"Done. Total edges {'counted' if args.dry_run else 'written'}: {total_edges}")


if __name__ == "__main__":
    main()
