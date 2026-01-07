"""
Image compression utilities for efficient database storage.
Handles compression/decompression of image data.
"""
from PIL import Image
from io import BytesIO
from typing import Tuple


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
