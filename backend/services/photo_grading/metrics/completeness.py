"""
Completeness Check - Ensure garment isn't cropped at edges
"""

from typing import Dict, Optional, Tuple

try:
    from ..config import GradingConfig
except ImportError:
    from config import GradingConfig


def check_completeness(bbox: Optional[Tuple[int, int, int, int]], image_shape: tuple) -> Dict:
    """
    Check if garment bounding box is cropped at image edges.
    
    Args:
        bbox: Bounding box (x1, y1, x2, y2) from YOLO detection
        image_shape: Tuple of (height, width) from original image
        
    Returns:
        dict with keys: pass, score, feedback
    """
    # If no bbox provided (YOLO not set up yet), skip this check
    if bbox is None:
        return {
            "pass": True,
            "score": 100,  # Default to passing
            "feedback": None,
            "raw_value": None,
            "skipped": True
        }
    
    x1, y1, x2, y2 = bbox
    img_h, img_w = image_shape
    
    # Check if bbox touches edges (with threshold)
    threshold = GradingConfig.COMPLETENESS_EDGE_THRESHOLD
    
    is_cropped_top = y1 < threshold
    is_cropped_bottom = y2 > (img_h - threshold)
    is_cropped_left = x1 < threshold
    is_cropped_right = x2 > (img_w - threshold)
    
    # If any edge is cropped, fail
    if any([is_cropped_top, is_cropped_bottom, is_cropped_left, is_cropped_right]):
        cropped_sides = []
        if is_cropped_top: cropped_sides.append("top")
        if is_cropped_bottom: cropped_sides.append("bottom")
        if is_cropped_left: cropped_sides.append("left")
        if is_cropped_right: cropped_sides.append("right")
        
        return {
            "pass": False,
            "score": 0,
            "feedback": "Item is cut off - adjust framing",
            "raw_value": {"cropped_sides": cropped_sides},
            "skipped": False
        }
    
    return {
        "pass": True,
        "score": 100,
        "feedback": None,
        "raw_value": {"cropped_sides": []},
        "skipped": False
    }
