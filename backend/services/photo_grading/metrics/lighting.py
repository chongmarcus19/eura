"""
Lighting Quality using Histogram Analysis
"""

import cv2
import numpy as np
from typing import Dict

try:
    from ..config import GradingConfig
except ImportError:
    from config import GradingConfig


def check_lighting(image: np.ndarray) -> Dict:
    """
    Check if image has proper lighting (exposure and contrast).
    
    Args:
        image: BGR image from cv2.imread or camera frame
        
    Returns:
        dict with keys: pass, score, feedback
    """
    # Convert to grayscale
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    
    # Calculate brightness and contrast
    mean_brightness = np.mean(gray)
    std_dev = np.std(gray)
    
    # Check if too dark
    if mean_brightness < GradingConfig.LIGHTING_MIN:
        return {
            "pass": False,
            "score": 0,
            "feedback": "Too dark - better lighting needed",
            "raw_value": {"brightness": mean_brightness, "contrast": std_dev}
        }
    
    # Check if too bright
    if mean_brightness > GradingConfig.LIGHTING_MAX:
        return {
            "pass": False,
            "score": 0,
            "feedback": "Too bright - reduce lighting",
            "raw_value": {"brightness": mean_brightness, "contrast": std_dev}
        }
    
    # Check if low contrast
    if std_dev < GradingConfig.LIGHTING_CONTRAST_MIN:
        return {
            "pass": False,
            "score": 0,
            "feedback": "Low contrast - adjust lighting",
            "raw_value": {"brightness": mean_brightness, "contrast": std_dev}
        }
    
    # Calculate score based on optimal ranges
    # Optimal brightness: 115 (middle of 30-220 range)
    # Optimal contrast: higher is better (cap at 60)
    brightness_score = 100 - abs(mean_brightness - GradingConfig.LIGHTING_OPTIMAL) / GradingConfig.LIGHTING_OPTIMAL * 100
    contrast_score = min(100, (std_dev / 60) * 100)
    
    # Weighted combination (70% brightness, 30% contrast)
    score = (brightness_score * 0.7 + contrast_score * 0.3)
    score = max(0, min(100, score))
    
    return {
        "pass": True,
        "score": score,
        "feedback": None,
        "raw_value": {"brightness": mean_brightness, "contrast": std_dev}
    }
