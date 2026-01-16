"""
Resolution Check
"""

import numpy as np
from typing import Dict

try:
    from ..config import GradingConfig
except ImportError:
    from config import GradingConfig


def check_resolution(image: np.ndarray) -> Dict:
    """
    Check if image resolution is sufficient for processing.
    
    Args:
        image: BGR image from cv2.imread or camera frame
        
    Returns:
        dict with keys: pass, score, feedback
    """
    height, width = image.shape[:2]
    
    # Check minimum dimensions
    if width < GradingConfig.RESOLUTION_MIN_WIDTH or height < GradingConfig.RESOLUTION_MIN_HEIGHT:
        return {
            "pass": False,
            "score": 0,
            "feedback": "Image quality too low",
            "raw_value": {"width": width, "height": height}
        }
    
    # Calculate score based on total pixels
    # Higher resolution = better score (capped at 100)
    actual_area = width * height
    score = min(100, (actual_area / GradingConfig.RESOLUTION_OPTIMAL_AREA) * 100)
    
    return {
        "pass": True,
        "score": score,
        "feedback": None,
        "raw_value": {"width": width, "height": height}
    }
