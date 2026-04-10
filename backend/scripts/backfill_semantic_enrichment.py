#!/usr/bin/env python3
"""
Backfill semantic enrichment for existing closet items with sparse metadata.

Queries items where key fields are missing (vibes empty, formality=5 default,
material unknown), runs GPT-4V analysis on each item's image, and merges
enriched data into existing semantic_data without overwriting user-provided values.

Usage:
    python3 scripts/backfill_semantic_enrichment.py                    # All users, sparse items only
    python3 scripts/backfill_semantic_enrichment.py --user <user_id>   # Single user
    python3 scripts/backfill_semantic_enrichment.py --dry-run           # Preview without writing
    python3 scripts/backfill_semantic_enrichment.py --force             # Re-enrich all items (not just sparse)
    python3 scripts/backfill_semantic_enrichment.py --batch-size 10     # Control concurrency
    python3 scripts/backfill_semantic_enrichment.py --delay 0.5         # Seconds between API calls
"""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from services.computer_vision.fashion_clip import generate_text_embedding
from services.llm.openai_client import OpenAIClient
from services.storage.closet_db import ClosetDatabase

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def is_sparse(item: dict) -> bool:
    """Check if an item has sparse semantic_data that would benefit from enrichment."""
    sd = item.get("semantic_data") or {}

    # No vibes or empty vibes
    vibes = sd.get("vibes", [])
    if not vibes or vibes == ["versatile"]:
        return True

    # Formality at default (5) or missing
    formality = sd.get("formality")
    if formality is None or formality == 5:
        return True

    # Material missing
    material = sd.get("material", "")
    if not material or material.lower() in ("unknown", "none", ""):
        return True

    # Warmth rating missing (key for weather scoring)
    if sd.get("warmth_rating") is None:
        return True

    return False


async def enrich_item(client: OpenAIClient, db: ClosetDatabase, item: dict, dry_run: bool = False) -> bool:
    """Enrich a single item with GPT-4V semantic analysis.

    Returns True if the item was updated, False otherwise.
    """
    item_id = str(item["item_id"])
    image_data = item.get("image_data")

    if not image_data:
        logger.warning(f"  [{item_id[:8]}] No image data — skipping")
        return False

    try:
        result = await client.analyze_clothing_semantics_async(image_data)

        if not result.get("success"):
            logger.warning(f"  [{item_id[:8]}] GPT-4V failed: {result.get('error')}")
            return False

        semantics = result.get("semantics", {})
        description = result.get("description", "")

        if dry_run:
            sd = item.get("semantic_data") or {}
            new_fields = [k for k in semantics if k not in sd or not sd[k]]
            logger.info(
                f"  [{item_id[:8]}] DRY RUN — would add: {new_fields[:6]}... "
                f"formality={semantics.get('formality')}, vibes={semantics.get('vibes')}, "
                f"warmth={semantics.get('warmth_rating')}"
            )
            return True

        # Merge: enriched fields fill gaps, user-provided values preserved
        from utils.semantic_utils import merge_semantic_data

        existing_sd = item.get("semantic_data") or {}
        merged = merge_semantic_data(semantics, existing_sd)

        # Generate text embedding from enriched description
        text_embedding = None
        if description:
            text_embedding = generate_text_embedding(description)

        update_fields = {"semantic_data": merged}
        if text_embedding is not None:
            update_fields["text_embedding"] = (
                text_embedding.tolist() if hasattr(text_embedding, "tolist") else text_embedding
            )

        db.update_item(item_id, **update_fields)

        # Only update top-level columns when existing value is null/empty/default
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE closet_items
                SET color = CASE WHEN color IS NULL OR color = '' THEN %s ELSE color END,
                    style = CASE WHEN style IS NULL OR style = '' THEN %s ELSE style END,
                    material = CASE WHEN material IS NULL OR material = '' THEN %s ELSE material END,
                    formality = CASE WHEN formality IS NULL OR formality = 5 THEN %s ELSE formality END,
                    subcategory = CASE WHEN subcategory IS NULL OR subcategory = '' THEN %s ELSE subcategory END
                WHERE item_id = %s
            """,
                (
                    semantics.get("primary_color"),
                    semantics.get("pattern"),
                    semantics.get("material"),
                    semantics.get("formality", 5),
                    semantics.get("type"),
                    item_id,
                ),
            )

        # Union semantic-derived tags with existing tags (don't replace)
        from utils.semantic_utils import tags_from_semantic_data

        existing_tags = set(item.get("tags") or [])
        enriched_tags = tags_from_semantic_data(merged)
        combined_tags = sorted(existing_tags | enriched_tags)
        if combined_tags:
            db.update_item_tags(item_id, combined_tags, user_id=item.get("user_id"))

        logger.info(
            f"  [{item_id[:8]}] Enriched — formality={semantics.get('formality')}, "
            f"vibes={semantics.get('vibes')}, warmth={semantics.get('warmth_rating')}"
        )
        return True

    except Exception as e:
        logger.error(f"  [{item_id[:8]}] Error: {e}")
        return False


async def main():
    parser = argparse.ArgumentParser(description="Backfill semantic enrichment for closet items")
    parser.add_argument("--user", type=str, help="Enrich items for a specific user ID only")
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing changes")
    parser.add_argument("--force", action="store_true", help="Re-enrich all items, not just sparse ones")
    parser.add_argument("--batch-size", type=int, default=10, help="Items per progress-log chunk (default: 10)")
    parser.add_argument("--delay", type=float, default=0.3, help="Seconds between API calls (default: 0.3)")
    args = parser.parse_args()

    db = ClosetDatabase()
    client = OpenAIClient()

    # Pass 1: fetch metadata only (no image blobs) to identify sparse items
    if args.user:
        logger.info(f"Fetching metadata for user {args.user[:8]}...")
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT item_id, user_id, category, color, semantic_data, tags
                FROM closet_items
                WHERE user_id = %s AND lifecycle_state = 'ACTIVE'
                ORDER BY created_at DESC
            """,
                (args.user,),
            )
            metadata_rows = cursor.fetchall()
    else:
        logger.info("Fetching metadata for ALL active items...")
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT item_id, user_id, category, color, semantic_data, tags
                FROM closet_items
                WHERE lifecycle_state = 'ACTIVE'
                ORDER BY created_at DESC
            """)
            metadata_rows = cursor.fetchall()

    logger.info(f"Found {len(metadata_rows)} active items")

    # Filter to sparse items unless --force
    if not args.force:
        sparse_rows = [i for i in metadata_rows if is_sparse(i)]
        logger.info(
            f"Filtered to {len(sparse_rows)} items with sparse semantic_data "
            f"({len(metadata_rows) - len(sparse_rows)} already enriched)"
        )
        metadata_rows = sparse_rows

    # Pass 2: fetch image_data only for items that need enrichment
    items = []
    if metadata_rows:
        sparse_ids = [str(r["item_id"]) for r in metadata_rows]
        logger.info(f"Fetching image data for {len(sparse_ids)} sparse items...")
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT item_id, image_data FROM closet_items WHERE item_id = ANY(%s::uuid[])", (sparse_ids,)
            )
            image_map = {str(r["item_id"]): r["image_data"] for r in cursor.fetchall()}
        for row in metadata_rows:
            row_copy = dict(row)
            row_copy["image_data"] = image_map.get(str(row["item_id"]))
            items.append(row_copy)

    if not items:
        logger.info("Nothing to enrich. Done.")
        return

    # Estimate cost
    estimated_cost = len(items) * 0.015
    logger.info(f"Estimated cost: ~${estimated_cost:.2f} ({len(items)} items × ~$0.015/item)")

    if args.dry_run:
        logger.info("=== DRY RUN MODE ===")

    # Process in batches
    enriched = 0
    failed = 0
    for batch_start in range(0, len(items), args.batch_size):
        batch = items[batch_start : batch_start + args.batch_size]
        logger.info(f"Batch {batch_start // args.batch_size + 1}: items {batch_start + 1}-{batch_start + len(batch)}")

        for item in batch:
            success = await enrich_item(client, db, item, dry_run=args.dry_run)
            if success:
                enriched += 1
            else:
                failed += 1

            if args.delay > 0:
                await asyncio.sleep(args.delay)

    action = "Would enrich" if args.dry_run else "Enriched"
    logger.info(f"\nDone. {action} {enriched}/{enriched + failed} items. Failed: {failed}")


if __name__ == "__main__":
    asyncio.run(main())
