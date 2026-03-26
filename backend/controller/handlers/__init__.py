# Handler mixins for MiraController

import base64
import logging

logger = logging.getLogger(__name__)


def attach_display_images(db, items: list) -> None:
    """Attach base64 display images to a list of item dicts in-place.

    Replaces the repeated N+1 pattern of fetching images one-by-one
    inside every handler. The item dicts are mutated directly.

    Prefers S3 URL (display_image_url) when available, falls back to DB blob.
    """
    from utils.image_utils import get_image_bytes_from_item

    for item in items:
        item_id = item.get('item_id')
        if not item_id:
            continue
        try:
            # Try S3 URL first (item dict may already have URL fields from DB query)
            s3_url = item.get('display_image_url') or item.get('image_url')
            if s3_url:
                image_data = get_image_bytes_from_item(item)
            else:
                # Fallback: fetch from DB (legacy items without S3)
                image_data = db.get_item_display_image(item_id)
            if image_data:
                item['image_base64'] = base64.b64encode(image_data).decode('utf-8')
        except Exception as e:
            logger.warning(f"Could not load display image for {item_id[:8]}: {e}")
