#!/usr/bin/env python3
"""
Run migration 002: Add layer_position to closet_items, layer_role to outfit_items.

Safe to run on an existing DB — all statements use IF NOT EXISTS.
The SQL migration includes basic SQL-level backfill; run backfill_layer_positions.py
afterward for a more thorough Python-level backfill using derive_layer_position().

Usage (from /backend):
    python scripts/run_002_migration.py
"""
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from services.storage.closet_db import ClosetDatabase


def run():
    migration_path = Path(__file__).parent.parent / 'migrations' / '002_add_layer_position.sql'

    if not migration_path.exists():
        print(f"❌ Migration file not found: {migration_path}")
        sys.exit(1)

    print("=" * 60)
    print("MIGRATION 002: layer_position + layer_role")
    print("=" * 60)

    sql = migration_path.read_text()
    db = ClosetDatabase()

    with db.get_connection() as conn:
        cursor = conn.cursor()

        # Check if already applied
        cursor.execute("""
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'closet_items' AND column_name = 'layer_position'
        """)
        already_has_col = cursor.fetchone() is not None

        if already_has_col:
            print("ℹ️  layer_position column already exists — migration is idempotent, running anyway.")
        else:
            print("➕ layer_position column not found — will be created.")

        try:
            cursor.execute(sql)
            conn.commit()
            print("\n✅ Migration 002 applied successfully.")
        except Exception as e:
            conn.rollback()
            print(f"\n❌ Migration failed: {e}")
            raise

        # Report final state
        cursor.execute("""
            SELECT
                COUNT(*) AS total,
                COUNT(layer_position) AS has_layer,
                COUNT(*) - COUNT(layer_position) AS null_layer
            FROM closet_items
        """)
        row = cursor.fetchone()
        print(f"\n   closet_items total:      {row['total']}")
        print(f"   with layer_position:     {row['has_layer']}")
        print(f"   still NULL (need backfill): {row['null_layer']}")

        if row['null_layer'] > 0:
            print("\n   ▶ Run backfill_layer_positions.py to fill remaining NULLs.")


if __name__ == '__main__':
    run()
