"""
Outfit Preview Generation
Generates composite images for outfit previews using the deterministic collage renderer.
"""

import logging
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

THUMBNAIL_SIZE = (400, 533)   # 3:4 ratio, for list views
DETAIL_SIZE = (900, 1200)     # 3:4 ratio, for detail views


def _build_collage_items(items_data: List[dict]) -> List[dict]:
    """Build items list for collage renderer, preferring transparent PNG."""
    from utils.image_utils import get_image_bytes_from_item

    collage_items = []
    for item in items_data:
        # Prefer S3 URL (original transparent PNG), fall back to DB blob
        image_data = get_image_bytes_from_item(item, prefer_original=True)
        if not image_data:
            # Final fallback: check raw DB fields directly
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
    return collage_items


def generate_outfit_preview(
    items_data: List[dict],
    output_size: Tuple[int, int] = THUMBNAIL_SIZE,
    background_color: Tuple[int, int, int, int] = (250, 250, 248, 255)
) -> Optional[bytes]:
    """
    Generate a flat-lay collage preview from clothing items (thumbnail size).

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

        collage_items = _build_collage_items(items_data)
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


def generate_outfit_previews(
    items_data: List[dict],
) -> Dict[str, Optional[bytes]]:
    """
    Generate both thumbnail and detail collage previews.

    Returns:
        Dict with 'thumbnail' (400x533) and 'detail' (900x1200) PNG bytes.
        Either may be None on failure.
    """
    try:
        if not items_data:
            return {'thumbnail': None, 'detail': None}

        collage_items = _build_collage_items(items_data)
        if not collage_items:
            return {'thumbnail': None, 'detail': None}

        from services.visualization.collage import generate_collage
        thumbnail = generate_collage(collage_items, canvas_size=THUMBNAIL_SIZE)
        detail = generate_collage(collage_items, canvas_size=DETAIL_SIZE)

        logger.info(f"Generated outfit previews: thumb={len(thumbnail)}B, detail={len(detail)}B")
        return {'thumbnail': thumbnail, 'detail': detail}

    except Exception as e:
        logger.error(f"Error generating outfit previews: {e}", exc_info=True)
        return {'thumbnail': None, 'detail': None}
