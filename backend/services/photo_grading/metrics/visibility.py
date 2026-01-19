"""
Garment Visibility Check

Requires YOLO segmentation mask to calculate what % of frame is garment
"""

import numpy as np
from typing import Dict, Optional

try:
    from ..config import GradingConfig
except ImportError:
    from config import GradingConfig


def check_visibility(mask: Optional[np.ndarray], image_shape: tuple) -> Dict:
    """
    Check what percentage of the garment is visible in frame.
    
    Requires segmentation mask from YOLO detection.
    
    Args:
        mask: Binary segmentation mask (1 = garment, 0 = background)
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
    
    # Calculate visibility ratio
    garment_pixels = np.sum(mask > 0)
    total_pixels = image_shape[0] * image_shape[1]
    visibility_ratio = garment_pixels / total_pixels
    
    # Check if too little of garment visible
    if visibility_ratio < GradingConfig.VISIBILITY_MIN:
        return {
            "pass": False,
            "score": 0,
            "feedback": "Move closer - can't see item clearly",
            "raw_value": visibility_ratio,
            "skipped": False
        }
    
    # Check if too much (too zoomed in - just fabric)
    if visibility_ratio > GradingConfig.VISIBILITY_MAX:
        return {
            "pass": False,
            "score": 0,
            "feedback": "Step back - too zoomed in",
            "raw_value": visibility_ratio,
            "skipped": False
        }
    
    # Calculate score based on optimal range (70-85% is best)
    # Penalize being far from optimal 75%
    distance_from_optimal = abs(visibility_ratio - GradingConfig.VISIBILITY_OPTIMAL)
    score = 100 - (distance_from_optimal * 200)
    score = max(60, min(100, score))  # Clamp to 60-100 range
    
    return {
        "pass": True,
        "score": score,
        "feedback": None,
        "raw_value": visibility_ratio,
        "skipped": False
    }
