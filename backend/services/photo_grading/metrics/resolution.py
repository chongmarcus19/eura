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
    actual_area = width * height
    
    # Calculate score based on resolution quality
    # Very low (<400x300): 0-20%
    # Low (400x300 - 640x480): 20-50%
    # Acceptable (640x480 - 800x600): 50-70%
    # Good (800x600 - 1920x1080): 70-100%
    # Excellent (>1920x1080): 100%
    
    min_acceptable = 400 * 300  # 120k pixels
    min_good = 640 * 480        # 307k pixels
    optimal = GradingConfig.RESOLUTION_OPTIMAL_AREA  # 2M pixels
    
    if actual_area < min_acceptable:
        score = (actual_area / min_acceptable) * 20
        feedback = "Very low resolution"
    elif actual_area < min_good:
        score = 20 + ((actual_area - min_acceptable) / (min_good - min_acceptable)) * 30
        feedback = "Low resolution - try higher quality"
    elif actual_area < GradingConfig.RESOLUTION_MIN_WIDTH * GradingConfig.RESOLUTION_MIN_HEIGHT:
        score = 50 + ((actual_area - min_good) / (800*600 - min_good)) * 20
        feedback = None
    else:
        score = 70 + min(30, ((actual_area - 800*600) / (optimal - 800*600)) * 30)
        feedback = None
    
    score = max(0, min(100, score))
    passes = score >= 40  # Pass threshold at 40% (roughly 640x480)
    
    return {
        "pass": passes,
        "score": score,
        "feedback": feedback,
        "raw_value": {"width": width, "height": height}
    }
