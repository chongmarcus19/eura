"""
Blur Detection using Laplacian Variance method
"""

import cv2
import numpy as np
from typing import Dict

try:
    from ..config import GradingConfig
except ImportError:
    from config import GradingConfig


def check_blur(image: np.ndarray) -> Dict:
    """
    Check if image is too blurry using Laplacian variance.
    
    Higher variance = sharper image
    Lower variance = blurrier image
    
    Args:
        image: BGR image from cv2.imread or camera frame
        
    Returns:
        dict with keys: pass, score, feedback
    """
    # Convert to grayscale
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    
    # Calculate Laplacian variance
    laplacian = cv2.Laplacian(gray, cv2.CV_64F)
    variance = laplacian.var()
    
    # Check against threshold
    if variance < GradingConfig.BLUR_THRESHOLD:
        return {
            "pass": False,
            "score": 0,
            "feedback": "Too blurry - hold camera steady",
            "raw_value": variance
        }
    
    # Calculate score (normalize 30-300 range to 0-100)
    # Score increases with sharpness, capped at 100
    score = min(100, (variance / 300) * 100)
    
    return {
        "pass": True,
        "score": score,
        "feedback": None,
        "raw_value": variance
    }
