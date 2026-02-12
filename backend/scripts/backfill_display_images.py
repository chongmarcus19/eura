#!/usr/bin/env python3
"""
Backfill display images for existing closet items.

Reads each item's backend image (image_data), runs create_display_image()
to generate a normalized display thumbnail, and updates display_image_data.

Usage:
    python3 scripts/backfill_display_images.py
    python3 scripts/backfill_display_images.py --user <user_id>
    python3 scripts/backfill_display_images.py --dry-run
    python3 scripts/backfill_display_images.py --dry-run --output-dir /tmp/backfill_preview
    python3 scripts/backfill_display_images.py --force
    python3 scripts/backfill_display_images.py --batch-size 50
"""
import sys
import argparse
import logging
from pathlib import Path
from io import BytesIO
from collections import defaultdict

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from PIL import Image
from services.storage.closet_db import ClosetDatabase
from utils.image_utils import create_display_image, create_display_image_from_photo

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def has_alpha_channel(image_bytes: bytes) -> bool:
    """Check if image bytes contain an alpha channel."""
    try:
        img = Image.open(BytesIO(image_bytes))
        return img.mode in ('RGBA', 'LA', 'PA')
    except Exception:
        return False


def get_bbox_coverage(image_bytes: bytes) -> float:
    """Calculate foreground pixel coverage (non-transparent / total)."""
    try:
        img = Image.open(BytesIO(image_bytes))
        if img.mode != 'RGBA':
            return 1.0
        import numpy as np
        alpha = np.array(img.split()[3])
        total = alpha.size
        foreground = (alpha > 10).sum()
        return foreground / total if total > 0 else 0.0
    except Exception:
        return 0.0


def run_backfill(args):
    print("=" * 60)
    print("BACKFILL: Generate normalized display images")
    print("=" * 60)

    if args.dry_run:
        print("  MODE: DRY RUN (no database writes)")
    if args.force:
        print("  MODE: FORCE (re-process all items)")
    if args.output_dir:
        output_dir = Path(args.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        print(f"  OUTPUT DIR: {output_dir}")

    db = ClosetDatabase()

    with db.get_connection() as conn:
        cursor = conn.cursor()

        # Build query
        query = """
            SELECT item_id, category, image_data, display_image_data
            FROM closet_items
            WHERE image_data IS NOT NULL
        """
        params = []

        if args.user:
            query += " AND user_id = %s"
            params.append(args.user)

        if not args.force:
            query += " AND (display_image_data IS NULL)"

        query += " ORDER BY created_at"
        if args.limit:
            query += " LIMIT %s"
            params.append(args.limit)
        cursor.execute(query, params)
        items = cursor.fetchall()

        total = len(items)
        print(f"\n  Found {total} items to process")
        if total == 0:
            print("  Nothing to do.")
            return

        success = 0
        failed = 0
        skipped = 0
        failures = []
        bbox_coverage = defaultdict(list)

        for i, item in enumerate(items):
            item_id = item['item_id']
            category = item['category']
            image_data = bytes(item['image_data'])

            try:
                # Track bbox coverage for stats
                coverage = get_bbox_coverage(image_data)
                bbox_coverage[category or 'unknown'].append(coverage)

                if coverage < 0.03 and has_alpha_channel(image_data):
                    logger.warning(
                        f"  Item {item_id} ({category}): very low bbox coverage "
                        f"({coverage:.1%}) -- cutout may be garbage"
                    )

                # Choose processing path based on image format
                if has_alpha_channel(image_data):
                    display_bytes = create_display_image(image_data, category=category)
                else:
                    display_bytes = create_display_image_from_photo(image_data)

                # Save preview if output dir specified
                if args.output_dir:
                    filename = f"{category or 'unknown'}_{item_id[:8]}.jpg"
                    with open(output_dir / filename, 'wb') as f:
                        f.write(display_bytes)

                # Write to database unless dry run
                if not args.dry_run:
                    cursor.execute(
                        "UPDATE closet_items SET display_image_data = %s WHERE item_id = %s",
                        (display_bytes, item_id)
                    )

                    # Commit in batches
                    if (i + 1) % args.batch_size == 0:
                        conn.commit()
                        logger.info(f"  Committed batch ({i + 1}/{total})")

                success += 1

            except Exception as e:
                failed += 1
                failures.append((item_id, category, str(e)))
                logger.error(f"  Failed item {item_id} ({category}): {e}")
                continue

        # Final commit
        if not args.dry_run:
            conn.commit()

    # --- Summary ---
    print("\n" + "=" * 60)
    print("BACKFILL COMPLETE")
    print("=" * 60)
    print(f"  Processed: {total}")
    print(f"  Success:   {success}")
    print(f"  Failed:    {failed}")
    print(f"  Skipped:   {skipped}")

    if failures:
        print(f"\n  Failed items:")
        for item_id, cat, err in failures[:20]:
            print(f"    {item_id} ({cat}): {err}")
        if len(failures) > 20:
            print(f"    ... and {len(failures) - 20} more")

    if bbox_coverage:
        import numpy as np
        print(f"\n  Avg bounding box coverage by category:")
        for cat in sorted(bbox_coverage.keys()):
            ratios = bbox_coverage[cat]
            print(f"    {cat}: {np.mean(ratios):.1%} (n={len(ratios)})")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Backfill display images for closet items')
    parser.add_argument('--dry-run', action='store_true', help='Preview only, no database writes')
    parser.add_argument('--force', action='store_true', help='Re-process items that already have display images')
    parser.add_argument('--user', type=str, help='Process only items for this user ID')
    parser.add_argument('--batch-size', type=int, default=50, help='Commit batch size (default: 50)')
    parser.add_argument('--output-dir', type=str, help='Save preview images to this directory')
    parser.add_argument('--limit', type=int, default=None, help='Max number of items to process')
    args = parser.parse_args()

    run_backfill(args)
