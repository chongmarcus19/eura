"""
Utility methods for Mira closet system.
Provides visualization, serialization, and logging helpers.
"""

import json
import base64
import logging
from typing import Dict, List, Any
from pathlib import Path

logger = logging.getLogger(__name__)


def visualize_response(
    data: Dict,
    output_dir: str = "/tmp/mira_images"
) -> Dict:
    """
    Extracts and saves all images from response data to disk.
    For testing/debugging - shows you what Mira is suggesting/displaying.
    
    Args:
        data: Response data containing image_base64 fields (from controller)
        output_dir: Where to save images (default: /tmp/mira_images)
        
    Returns:
        Dictionary with:
        {
            'saved_files': List[str] - Paths to saved image files,
            'metadata': Dict[str, Dict] - Mapping of item_id → item details
        }
    
    Use Cases:
        - Visualize outfit suggestions during testing
        - Debug what items are being returned
        - Preview closet contents
        - Save generated outfit images
    
    Example:
        >>> result = await controller.process_user_request("Show my closet")
        >>> viz = visualize_response(result)
        >>> print(f"Saved {len(viz['saved_files'])} images to {output_dir}")
        >>> # Open /tmp/mira_images/ to see the clothing cutouts
    """
    
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    
    saved_files = []
    metadata = {}
    
    # Recursively find all items with image_base64
    items = _extract_items_with_images(data)
    
    if not items:
        logger.warning("No images found in response data")
        return {
            'saved_files': [],
            'metadata': {}
        }
    
    logger.info(f"Found {len(items)} items with images")
    
    # Save each image
    for item in items:
        try:
            item_id = item.get('item_id', '')
            if not item_id:
                logger.warning("Item missing item_id, skipping")
                continue
            
            # Get short ID for filename
            short_id = item_id[:8] if len(item_id) > 8 else item_id
            
            # Decode base64 image
            image_base64 = item.get('image_base64', '')
            if not image_base64:
                logger.warning(f"Item {short_id} missing image_base64, skipping")
                continue
            
            image_data = base64.b64decode(image_base64)
            
            # Save image
            filename = f"{short_id}.jpg"
            filepath = output_path / filename
            
            with open(filepath, 'wb') as f:
                f.write(image_data)
            
            saved_files.append(str(filepath))
            
            # Store metadata
            metadata[short_id] = {
                'item_id': item_id,
                'category': item.get('category', 'unknown'),
                'color': item.get('color', 'unknown'),
                'style': item.get('style', 'unknown'),
                'description': item.get('description', ''),
                'filepath': str(filepath)
            }
            
            logger.info(f"Saved {filename} → {item.get('color')} {item.get('category')}")
            
        except Exception as e:
            logger.error(f"Failed to save image for item {item.get('item_id', 'unknown')}: {e}")
            continue
    
    # Save metadata.json
    metadata_path = output_path / "metadata.json"
    with open(metadata_path, 'w') as f:
        json.dump(metadata, f, indent=2)
    
    logger.info(f"✓ Saved {len(saved_files)} images to {output_dir}")
    logger.info(f"✓ Saved metadata to {metadata_path}")
    
    return {
        'saved_files': saved_files,
        'metadata': metadata
    }


def _extract_items_with_images(data: Any, items: List[Dict] = None) -> List[Dict]:
    """
    Recursively extract all items with image_base64 fields from nested data.
    
    Args:
        data: Response data (can be dict, list, or any nested structure)
        items: Accumulator for found items (used in recursion)
        
    Returns:
        List of item dictionaries containing image_base64
    """
    if items is None:
        items = []
    
    if isinstance(data, dict):
        # Check if this dict is an item with image_base64
        if 'image_base64' in data and 'item_id' in data:
            items.append(data)
        
        # Recurse into nested dicts
        for value in data.values():
            _extract_items_with_images(value, items)
    
    elif isinstance(data, list):
        # Recurse into list items
        for item in data:
            _extract_items_with_images(item, items)
    
    return items


def print_visualization_summary(result: Dict):
    """
    Print a formatted summary of saved images.
    Helper for terminal output.
    
    Args:
        result: Return value from visualize_response()
    """
    if not result['saved_files']:
        print("❌ No images found to save")
        return
    
    print(f"\n📸 Saved {len(result['saved_files'])} images")
    print(f"   Location: {Path(result['saved_files'][0]).parent}\n")
    
    print("Items:")
    for short_id, meta in result['metadata'].items():
        color = meta.get('color', 'unknown')
        category = meta.get('category', 'unknown')
        style = meta.get('style', '')
        
        desc = f"{color} {category}"
        if style:
            desc += f" ({style})"
        
        print(f"  {short_id}.jpg → {desc}")
    
    print()
