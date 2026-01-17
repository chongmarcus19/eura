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
    
    # Calculate score (normalize to 0-100 scale)
    # Very blurry (< 10): 0%
    # Slightly blurry (10-20): 20-40%
    # Acceptable (20-50): 40-70%
    # Good (50-150): 70-90%
    # Excellent (> 150): 90-100%
    if variance < 10:
        score = 0
        feedback = "Too blurry - hold camera steady"
    elif variance < 20:
        score = 20 + (variance - 10) * 2  # 20-40%
        feedback = "Slightly blurry - try to hold steady"
    else:
        score = min(100, 40 + (variance / 300) * 60)
        feedback = None
    
    # Pass threshold: 30% score (variance ~15)
    passes = score >= 30
    
    return {
        "pass": passes,
        "score": score,
        "feedback": feedback,
        "raw_value": variance
    }
