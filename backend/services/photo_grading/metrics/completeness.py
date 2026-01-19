"""
Completeness Check - Ensure person isn't cropped at edges
"""

import numpy as np
from typing import Dict, Optional

try:
    from ..config import GradingConfig
except ImportError:
    from config import GradingConfig


def check_completeness(mask: Optional[np.ndarray], image_shape: tuple) -> Dict:
    """
    Check if person's segmentation mask is cut off at image edges.
    Uses the actual mask to detect if body parts are cropped.
    
    Args:
        mask: Binary segmentation mask (person pixels = True/1, background = False/0)
        image_shape: Tuple of (height, width) from original image
        
    Returns:
        dict with keys: pass, score, feedback
    """
    # If no mask provided (YOLO not set up yet), skip this check
    if mask is None:
        return {
            "pass": True,
            "score": 100,  # Default to passing
            "feedback": None,
            "raw_value": None,
            "skipped": True
        }
    
    img_h, img_w = image_shape
    
    # Define edge threshold - how many pixels from edge to check
    edge_pixels = GradingConfig.COMPLETENESS_EDGE_THRESHOLD
    
    # Check if person mask touches the edges of the image
    # This detects actual cutoff, not just proximity
    is_cropped_top = np.any(mask[:edge_pixels, :])
    is_cropped_bottom = np.any(mask[-edge_pixels:, :])
    is_cropped_left = np.any(mask[:, :edge_pixels])
    is_cropped_right = np.any(mask[:, -edge_pixels:])
    
    # If person's mask actually touches edges, they're cut off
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
