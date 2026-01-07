"""
Outfit Preview Generation
Generates composite images for outfit previews in saved outfits list.
"""

import io
import logging
from typing import List, Optional, Tuple
from PIL import Image
import numpy as np

logger = logging.getLogger(__name__)


def generate_outfit_preview(
    items_data: List[dict],
    output_size: Tuple[int, int] = (400, 800),
    background_color: Tuple[int, int, int, int] = (255, 255, 255, 0)  # Transparent
) -> Optional[bytes]:
    """
    Generate a vertical stack composite image from clothing items.
    
    Args:
        items_data: List of dicts with 'display_image_data' (bytes) and 'category' (str)
        output_size: (width, height) of output image
        background_color: RGBA tuple for background
        
    Returns:
        PNG bytes of composite image, or None if generation fails
        
    Layout:
        ┌──────┐
        │ TOP  │  (400x400)
        ├──────┤
        │BOTTOM│  (400x400)
        └──────┘
    """
    try:
        if not items_data:
            logger.warning("No items provided for outfit preview generation")
            return None
        
        # Categorize items
        tops = []
        bottoms = []
        dresses = []
        
        for item in items_data:
            category = item.get('category', '').lower()
            image_data = item.get('display_image_data')
            
            if not image_data:
                logger.warning(f"Item {item.get('item_id')} has no display_image_data")
                continue
                
            try:
                img = Image.open(io.BytesIO(bytes(image_data)))
                if img.mode != 'RGBA':
                    img = img.convert('RGBA')
                    
                if category in ['upper_clothes', 'tops', 'top']:
                    tops.append(img)
                elif category in ['lower_clothes', 'bottoms', 'bottom', 'pants', 'skirt', 'shorts']:
                    bottoms.append(img)
                elif category == 'dress':
                    dresses.append(img)
            except Exception as e:
                logger.error(f"Failed to load image for item {item.get('item_id')}: {e}")
                continue
        
        # Determine layout
        width, height = output_size
        slot_height = height // 2  # Split height evenly for top and bottom
        
        # Create canvas
        canvas = Image.new('RGBA', (width, height), background_color)
        
        # If we have a dress, center it and use full height
        if dresses:
            dress_img = dresses[0]
            # Resize dress to fit full canvas while maintaining aspect ratio
            dress_img = resize_and_center(dress_img, width, height)
            # Center on canvas
            x_offset = (width - dress_img.width) // 2
            y_offset = (height - dress_img.height) // 2
            canvas.paste(dress_img, (x_offset, y_offset), dress_img)
            
        else:
            # Place top in upper half
            if tops:
                top_img = tops[0]
                top_img = resize_and_center(top_img, width, slot_height)
                x_offset = (width - top_img.width) // 2
                y_offset = (slot_height - top_img.height) // 2
                canvas.paste(top_img, (x_offset, y_offset), top_img)
            
            # Place bottom in lower half
            if bottoms:
                bottom_img = bottoms[0]
                bottom_img = resize_and_center(bottom_img, width, slot_height)
                x_offset = (width - bottom_img.width) // 2
                y_offset = slot_height + (slot_height - bottom_img.height) // 2
                canvas.paste(bottom_img, (x_offset, y_offset), bottom_img)
        
        # Convert to PNG bytes
        output = io.BytesIO()
        canvas.save(output, format='PNG', optimize=True)
        preview_bytes = output.getvalue()
        
        logger.info(f"Generated outfit preview: {len(preview_bytes)} bytes")
        return preview_bytes
        
    except Exception as e:
        logger.error(f"Error generating outfit preview: {e}", exc_info=True)
        return None


def resize_and_center(
    img: Image.Image,
    target_width: int,
    target_height: int,
    max_scale: float = 0.9
) -> Image.Image:
    """
    Resize image to fit within target dimensions while maintaining aspect ratio.
    
    Args:
        img: PIL Image
        target_width: Maximum width
        target_height: Maximum height
        max_scale: Maximum scale factor (0.9 = use 90% of available space)
        
    Returns:
        Resized PIL Image
    """
    # Calculate available space (leave some padding)
    available_width = int(target_width * max_scale)
    available_height = int(target_height * max_scale)
    
    # Get original size
    orig_width, orig_height = img.size
    
    # Calculate scale to fit
    width_ratio = available_width / orig_width
    height_ratio = available_height / orig_height
    scale = min(width_ratio, height_ratio)
    
    # Calculate new size
    new_width = int(orig_width * scale)
    new_height = int(orig_height * scale)
    
    # Resize with high-quality resampling
    resized = img.resize((new_width, new_height), Image.Resampling.LANCZOS)
    
    return resized
