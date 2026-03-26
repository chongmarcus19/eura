"""
Image utilities for compression, display normalization, and storage.
"""
from PIL import Image
from io import BytesIO
from typing import Tuple, Optional, Union
import numpy as np
import logging

logger = logging.getLogger(__name__)


def get_image_bytes_from_item(item: dict, prefer_original: bool = False) -> Optional[bytes]:
    """Get image bytes from S3 URL or DB blob.

    Args:
        item: Dict with item data (from DB query).
        prefer_original: If True, prefer image_url (transparent PNG) over
                         display_image_url (JPG with background).

    Returns:
        Image bytes, or None if unavailable.
    """
    if prefer_original:
        url = item.get('image_url') or item.get('display_image_url')
    else:
        url = item.get('display_image_url') or item.get('image_url')
    if url:
        try:
            import requests as _req
            resp = _req.get(url, timeout=10)
            resp.raise_for_status()
            return resp.content
        except Exception:
            pass
    # Fallback to DB blob
    return item.get('display_image_data') or item.get('image_data')


# Category-aware content box config for display image normalization.
# width/height: fraction of canvas the item should fit within.
# anchor_y: vertical center placement (0.0=top, 0.5=center, 1.0=bottom).
CATEGORY_DISPLAY_CONFIG = {
    "shoes":     {"width": 0.70, "height": 0.55, "anchor_y": 0.55},
    "top":       {"width": 0.80, "height": 0.75, "anchor_y": 0.48},
    "pants":     {"width": 0.70, "height": 0.85, "anchor_y": 0.52},
    "dress":     {"width": 0.75, "height": 0.85, "anchor_y": 0.50},
    "outerwear": {"width": 0.80, "height": 0.80, "anchor_y": 0.48},
}
DEFAULT_DISPLAY_CONFIG = {"width": 0.75, "height": 0.70, "anchor_y": 0.50}


def create_display_image(
    image_input: Union[Image.Image, np.ndarray, bytes],
    category: Optional[str] = None,
    canvas_size: Tuple[int, int] = (800, 1000),
    bg_color: Tuple[int, int, int] = (28, 28, 32),
) -> bytes:
    """
    Normalize a segmented clothing cutout into a professional display thumbnail.

    Takes an RGBA cutout (from segmentation pipeline), detects the item's bounding
    box via alpha channel, scales it to fit a category-specific content box, and
    composites it centered on a dark 4:5 canvas.

    Args:
        image_input: RGBA image as PIL Image, numpy array, or PNG bytes
        category: Item category for sizing rules ("shoes", "top", "pants", "dress")
        canvas_size: Output dimensions (width, height), default 800x1000 (4:5)
        bg_color: Background RGB color, default dark theme #1C1C20

    Returns:
        JPEG bytes of the normalized display image
    """
    # --- Normalize input to PIL RGBA ---
    if isinstance(image_input, bytes):
        img = Image.open(BytesIO(image_input))
    elif isinstance(image_input, np.ndarray):
        if image_input.shape[2] == 4:
            img = Image.fromarray(image_input, mode='RGBA')
        else:
            img = Image.fromarray(image_input, mode='RGB')
    elif isinstance(image_input, Image.Image):
        img = image_input
    else:
        raise ValueError(f"Unsupported image_input type: {type(image_input)}")

    has_alpha = img.mode == 'RGBA'
    if not has_alpha:
        # Defensive fallback: no alpha channel (shouldn't happen after RGBA unification)
        # Use corner-color background estimation
        img = img.convert('RGBA')
        img = _add_alpha_from_background(img)
        has_alpha = True

    # --- Find bounding box of non-transparent pixels ---
    alpha = np.array(img.split()[3])
    # Threshold alpha > 10 to avoid bbox inflation from anti-aliasing
    foreground_mask = alpha > 10
    foreground_coords = np.where(foreground_mask)

    if len(foreground_coords[0]) == 0:
        # Empty alpha -- fall back to entire image
        logger.warning("create_display_image: empty alpha channel, using full image")
        bbox = (0, 0, img.width, img.height)
    else:
        y_min, y_max = foreground_coords[0].min(), foreground_coords[0].max()
        x_min, x_max = foreground_coords[1].min(), foreground_coords[1].max()
        bbox_area = (y_max - y_min) * (x_max - x_min)
        total_area = img.width * img.height

        if total_area > 0 and bbox_area / total_area < 0.005:
            # Bbox < 0.5% of image -- likely garbage, fall back to full image
            logger.warning(
                f"create_display_image: bbox too small ({bbox_area/total_area:.1%}), using full image"
            )
            bbox = (0, 0, img.width, img.height)
        else:
            bbox = (x_min, y_min, x_max + 1, y_max + 1)

    # --- Crop to bounding box ---
    item = img.crop(bbox)
    item_w, item_h = item.size

    # --- Scale to fit category content box ---
    config = CATEGORY_DISPLAY_CONFIG.get(category, DEFAULT_DISPLAY_CONFIG)
    canvas_w, canvas_h = canvas_size
    box_w = canvas_w * config["width"]
    box_h = canvas_h * config["height"]

    scale = min(box_w / item_w, box_h / item_h)
    # Cap upscale at 6x to avoid extreme pixelation on garbage cutouts
    # (content box already constrains the max size; 2x was too aggressive
    # and left shoes/small items tiny on the canvas)
    scale = min(scale, 6.0)

    new_w = max(1, int(item_w * scale))
    new_h = max(1, int(item_h * scale))
    item_resized = item.resize((new_w, new_h), Image.Resampling.LANCZOS)

    # --- Composite onto canvas using premultiplied alpha ---
    # Premultiply to avoid halos from semi-transparent edges
    canvas = Image.new('RGBA', canvas_size, (*bg_color, 255))

    # Position: center horizontally, anchor_y vertically
    x = (canvas_w - new_w) // 2
    anchor_y = config["anchor_y"]
    y = int(canvas_h * anchor_y) - (new_h // 2)
    # Clamp to canvas bounds
    y = max(0, min(y, canvas_h - new_h))

    # Use alpha_composite for correct premultiplied blending (avoids halos)
    temp = Image.new('RGBA', canvas_size, (0, 0, 0, 0))
    temp.paste(item_resized, (x, y))
    canvas = Image.alpha_composite(canvas, temp)

    # --- Convert to RGB and encode as JPEG ---
    rgb_canvas = canvas.convert('RGB')
    output = BytesIO()
    rgb_canvas.save(output, format='JPEG', quality=90, optimize=True)
    return output.getvalue()


def _add_alpha_from_background(img: Image.Image) -> Image.Image:
    """
    Estimate background color from corners and add alpha channel.
    Used as fallback when no alpha channel exists.
    """
    pixels = np.array(img)
    h, w = pixels.shape[:2]

    # Sample corner regions (5x5 patches)
    patch = 5
    corners = [
        pixels[:patch, :patch, :3],          # top-left
        pixels[:patch, w-patch:, :3],         # top-right
        pixels[h-patch:, :patch, :3],         # bottom-left
        pixels[h-patch:, w-patch:, :3],       # bottom-right
    ]
    corner_pixels = np.concatenate([c.reshape(-1, 3) for c in corners], axis=0)
    bg_color = np.median(corner_pixels, axis=0).astype(np.uint8)

    # Foreground = pixels with color distance > 30 from estimated background
    rgb = pixels[:, :, :3].astype(np.float32)
    bg = bg_color.astype(np.float32)
    distance = np.sqrt(np.sum((rgb - bg) ** 2, axis=2))

    alpha = np.where(distance > 30, 255, 0).astype(np.uint8)

    result = pixels.copy()
    if result.shape[2] == 3:
        result = np.concatenate([result, alpha[:, :, np.newaxis]], axis=2)
    else:
        result[:, :, 3] = alpha

    return Image.fromarray(result, mode='RGBA')


def create_display_image_from_photo(
    image_bytes: bytes,
    canvas_size: Tuple[int, int] = (800, 1000),
    bg_color: Tuple[int, int, int] = (28, 28, 32),
) -> bytes:
    """
    Create a display thumbnail from a raw photo (not a segmented cutout).

    Simply scales the photo to fit the canvas and centers it (letterboxed).
    Used for REST API upload routes where images are raw user photos.

    Args:
        image_bytes: Raw image bytes (JPEG, PNG, etc.)
        canvas_size: Output dimensions (width, height), default 800x1000 (4:5)
        bg_color: Background RGB color

    Returns:
        JPEG bytes of the letterboxed display image
    """
    img = Image.open(BytesIO(image_bytes))
    if img.mode not in ('RGB', 'RGBA'):
        img = img.convert('RGB')

    canvas_w, canvas_h = canvas_size
    img_w, img_h = img.size

    # Scale to fit within canvas preserving aspect ratio
    scale = min(canvas_w / img_w, canvas_h / img_h)
    new_w = max(1, int(img_w * scale))
    new_h = max(1, int(img_h * scale))
    img_resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    # Center on canvas
    canvas = Image.new('RGB', canvas_size, bg_color)
    x = (canvas_w - new_w) // 2
    y = (canvas_h - new_h) // 2

    if img_resized.mode == 'RGBA':
        canvas.paste(img_resized, (x, y), mask=img_resized.split()[3])
    else:
        canvas.paste(img_resized, (x, y))

    output = BytesIO()
    canvas.save(output, format='JPEG', quality=90, optimize=True)
    return output.getvalue()


def compress_image(image_bytes: bytes, quality: int = 99, 
                  max_size: Tuple[int, int] = (2000, 2000)) -> bytes:
    """
    Compress image data for efficient storage.
    
    Args:
        image_bytes: Raw image bytes (JPG, PNG, etc.)
        quality: JPEG quality (1-100, default 99 for near-lossless)
        max_size: Maximum dimensions (width, height) - will resize if larger
        
    Returns:
        Compressed image bytes (JPEG format) - returns original if already smaller
        
    Example:
        >>> with open('shirt.jpg', 'rb') as f:
        ...     original_bytes = f.read()
        >>> compressed_bytes = compress_image(original_bytes, quality=80)
        >>> # Typically 40-70% smaller!
    """
    original_size = len(image_bytes)
    
    # Skip compression if image is already small and optimized (<8MB)
    if original_size < 8 * 1024 * 1024:  # 8MB threshold
        try:
            # Verify it's a valid image
            img = Image.open(BytesIO(image_bytes))
            # If already JPEG and small, return as-is
            if img.format == 'JPEG' and img.size[0] <= max_size[0] and img.size[1] <= max_size[1]:
                return image_bytes
        except:
            pass  # If validation fails, proceed with compression
    
    # Load image from bytes
    img = Image.open(BytesIO(image_bytes))
    
    # Convert RGBA to RGB (JPEG doesn't support transparency)
    if img.mode in ('RGBA', 'LA', 'P'):
        # Create white background
        background = Image.new('RGB', img.size, (255, 255, 255))
        if img.mode == 'P':
            img = img.convert('RGBA')
        background.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
        img = background
    elif img.mode != 'RGB':
        img = img.convert('RGB')
    
    # Resize if image is too large (this is where we get real savings)
    did_resize = False
    if img.size[0] > max_size[0] or img.size[1] > max_size[1]:
        img.thumbnail(max_size, Image.Resampling.LANCZOS)
        did_resize = True
    
    # Compress to JPEG with specified quality
    output = BytesIO()
    img.save(output, format='JPEG', quality=quality, optimize=True)
    compressed_bytes = output.getvalue()
    
    # Only return compressed version if it's smaller OR we resized
    # (already-optimized JPEGs might get larger with recompression)
    if did_resize or len(compressed_bytes) < original_size:
        return compressed_bytes
    else:
        # Return original if compression didn't help
        return image_bytes


def decompress_image(compressed_bytes: bytes, format: str = 'JPEG') -> bytes:
    """
    Decompress image data (if needed) for use.
    
    Args:
        compressed_bytes: Compressed image bytes from database
        format: Output format (default 'JPEG', can be 'PNG', etc.)
        
    Returns:
        Image bytes in specified format
        
    Note:
        For most uses, you can return compressed_bytes directly since
        they're already in a valid image format (JPEG).
        This function is here if you need format conversion.
    """
    # Already in valid JPEG format, can use directly
    # But if you need to convert format:
    img = Image.open(BytesIO(compressed_bytes))
    output = BytesIO()
    img.save(output, format=format)
    return output.getvalue()


def get_image_info(image_bytes: bytes) -> dict:
    """
    Get information about an image without loading it fully.
    
    Args:
        image_bytes: Image bytes
        
    Returns:
        Dictionary with image metadata (size, format, dimensions)
    """
    img = Image.open(BytesIO(image_bytes))
    return {
        'format': img.format,
        'mode': img.mode,
        'size': img.size,  # (width, height)
        'width': img.size[0],
        'height': img.size[1],
        'bytes': len(image_bytes)
    }


def compare_compression(original_bytes: bytes, quality: int = 85) -> dict:
    """
    Compare original vs compressed image sizes.
    
    Returns:
        Dictionary with comparison statistics
    """
    compressed_bytes = compress_image(original_bytes, quality=quality)
    
    original_size = len(original_bytes)
    compressed_size = len(compressed_bytes)
    savings = original_size - compressed_size
    savings_pct = (savings / original_size) * 100
    
    return {
        'original_bytes': original_size,
        'compressed_bytes': compressed_size,
        'savings_bytes': savings,
        'savings_percent': savings_pct,
        'compression_ratio': original_size / compressed_size if compressed_size > 0 else 0
    }
