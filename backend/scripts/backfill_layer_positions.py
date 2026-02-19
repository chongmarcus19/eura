#!/usr/bin/env python3
"""
Backfill layer_position for existing closet_items where layer_position IS NULL.

Uses derive_layer_position(category, subcategory) — the same function called at
ingestion — so results are consistent with newly-added items.

Runs in batches to avoid long-running transactions.
Safe to re-run: only touches rows where layer_position IS NULL.

Usage (from /backend):
    python scripts/backfill_layer_positions.py

    # Dry-run (print what would change, no writes):
    python scripts/backfill_layer_positions.py --dry-run

    # Adjust batch size:
    python scripts/backfill_layer_positions.py --batch-size 500
"""
import sys
import argparse
from pathlib import Path
from collections import defaultdict

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.storage.closet_db import ClosetDatabase
from services.clothing_taxonomy import derive_layer_position


BATCH_SIZE = 200


def fetch_null_items(cursor) -> list:
    cursor.execute("""
        SELECT item_id, category, subcategory
        FROM closet_items
        WHERE layer_position IS NULL
        ORDER BY created_at
    """)
    return cursor.fetchall()


def backfill(dry_run: bool = False, batch_size: int = BATCH_SIZE):
    db = ClosetDatabase()

    print("=" * 60)
    print("BACKFILL: layer_position for closet_items")
    print(f"  mode:       {'DRY RUN' if dry_run else 'LIVE'}")
    print(f"  batch size: {batch_size}")
    print("=" * 60)

    with db.get_connection() as conn:
        cursor = conn.cursor()

        # Check column exists
        cursor.execute("""
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'closet_items' AND column_name = 'layer_position'
        """)
        if not cursor.fetchone():
            print("❌ layer_position column doesn't exist — run run_002_migration.py first.")
            sys.exit(1)

        rows = fetch_null_items(cursor)
        total_null = len(rows)

        if total_null == 0:
            print("\n✅ No NULL layer_position rows found — nothing to do.")
            return

        print(f"\n   Found {total_null} items with layer_position = NULL\n")

        # Compute derived values
        updates: list[tuple[str, str]] = []   # (layer_position, item_id)
        skipped = []
        tally = defaultdict(int)

        for row in rows:
            item_id   = row['item_id']
            category  = row['category'] or ''
            subcategory = row['subcategory'] or ''

            derived = derive_layer_position(category, subcategory)

            if derived:
                updates.append((derived, item_id))
                tally[derived] += 1
            else:
                skipped.append({'item_id': item_id, 'category': category, 'subcategory': subcategory})

        print(f"   Will update: {len(updates)}")
        print(f"   Cannot derive (will stay NULL): {len(skipped)}")

        # Tally by position
        if tally:
            print("\n   Breakdown by layer_position:")
            for pos, count in sorted(tally.items(), key=lambda x: -x[1]):
                print(f"     {pos:<14} {count}")

        if skipped:
            print("\n   Items that could not be classified:")
            for s in skipped[:20]:
                print(f"     {s['item_id'][:8]}…  category={s['category']!r:14} subcategory={s['subcategory']!r}")
            if len(skipped) > 20:
                print(f"     … and {len(skipped) - 20} more")

        if dry_run:
            print("\n   DRY RUN — no writes performed.")
            return

        if not updates:
            print("\n   Nothing to write.")
            return

        # Write in batches
        print(f"\n   Writing {len(updates)} updates in batches of {batch_size}…")
        written = 0

        for i in range(0, len(updates), batch_size):
            batch = updates[i:i + batch_size]
            # Use executemany for clean parameterisation
            cursor.executemany(
                "UPDATE closet_items SET layer_position = %s WHERE item_id = %s",
                batch,
            )
            conn.commit()
            written += len(batch)
            print(f"   … {written}/{len(updates)}")

        print(f"\n✅ Backfill complete — {written} rows updated.")

        if skipped:
            print(f"⚠️  {len(skipped)} rows left NULL (unrecognised category/subcategory).")


def main():
    parser = argparse.ArgumentParser(description="Backfill layer_position on closet_items")
    parser.add_argument('--dry-run', action='store_true', help="Print changes without writing")
    parser.add_argument('--batch-size', type=int, default=BATCH_SIZE, help=f"Rows per commit (default {BATCH_SIZE})")
    args = parser.parse_args()
    backfill(dry_run=args.dry_run, batch_size=args.batch_size)


if __name__ == '__main__':
    main()
