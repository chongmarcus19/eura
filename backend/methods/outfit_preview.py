"""
Outfit Preview Generation
Generates composite images for outfit previews using the deterministic collage renderer.
"""

import logging
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)


def generate_outfit_preview(
    items_data: List[dict],
    output_size: Tuple[int, int] = (400, 533),
    background_color: Tuple[int, int, int, int] = (250, 250, 248, 255)
) -> Optional[bytes]:
    """
    Generate a flat-lay collage preview from clothing items.

    Delegates to the collage renderer with a thumbnail-sized canvas (400x533, 3:4 ratio).
    Prefers transparent PNG (image_data) over blurred JPG (display_image_data).

    Args:
        items_data: List of dicts from db.get_item(include_image=True)
        output_size: (width, height) of output image
        background_color: RGBA tuple for background (ignored, collage uses its own)

    Returns:
        PNG bytes of composite image, or None if generation fails
    """
    try:
        if not items_data:
            logger.warning("No items provided for outfit preview generation")
            return None

        # Build items list for collage renderer, preferring transparent PNG
        collage_items = []
        for item in items_data:
            image_data = item.get('image_data') or item.get('display_image_data')
            if not image_data:
                logger.warning(f"Item {item.get('item_id')} has no image data, skipping")
                continue

            collage_items.append({
                'image_data': bytes(image_data),
                'category': item.get('category', 'top'),
                'subcategory': item.get('subcategory'),
                'layer_position': item.get('layer_position'),
            })

        if not collage_items:
            logger.warning("No items with image data for preview generation")
            return None

        from services.visualization.collage import generate_collage
        preview_bytes = generate_collage(collage_items, canvas_size=output_size)

        logger.info(f"Generated outfit preview: {len(preview_bytes)} bytes")
        return preview_bytes

    except Exception as e:
        logger.error(f"Error generating outfit preview: {e}", exc_info=True)
        return None
