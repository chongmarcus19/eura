# Handler mixins for MiraController

import base64
import logging

logger = logging.getLogger(__name__)


def attach_display_images(db, items: list) -> None:
    """Attach base64 display images to a list of item dicts in-place.

    Replaces the repeated N+1 pattern of fetching images one-by-one
    inside every handler. The item dicts are mutated directly.
    """
    for item in items:
        item_id = item.get('item_id')
        if not item_id:
            continue
        try:
            image_data = db.get_item_display_image(item_id)
            if image_data:
                item['image_base64'] = base64.b64encode(image_data).decode('utf-8')
        except Exception as e:
            logger.warning(f"Could not load display image for {item_id[:8]}: {e}")
