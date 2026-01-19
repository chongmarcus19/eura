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
    
    # Calculate score based on optimal ranges
    # Optimal brightness: 120 (middle of acceptable range)
    # Optimal contrast: higher is better (cap at 60)
    
    # Brightness score: penalize heavily outside 15-250 range, moderately outside 25-245
    if mean_brightness < 15:
        brightness_score = 0
        brightness_feedback = "Too dark - better lighting needed"
    elif mean_brightness > 250:
        brightness_score = 0
        brightness_feedback = "Too bright - reduce lighting"
    else:
        # Calculate distance from optimal
        distance = abs(mean_brightness - GradingConfig.LIGHTING_OPTIMAL)
        brightness_score = max(0, 100 - (distance / 1.3))
        brightness_feedback = None
    
    # Contrast score
    if std_dev < 10:
        contrast_score = 0
        contrast_feedback = "Low contrast - adjust lighting"
    else:
        contrast_score = min(100, (std_dev / 60) * 100)
        contrast_feedback = None
    
    # Weighted combination (70% brightness, 30% contrast)
    score = (brightness_score * 0.7 + contrast_score * 0.3)
    score = max(0, min(100, score))
    
    # Determine pass/fail (threshold: 30%)
    passes = score >= 30
    feedback = brightness_feedback or contrast_feedback
    
    return {
        "pass": passes,
        "score": score,
        "feedback": feedback,
        "raw_value": {"brightness": mean_brightness, "contrast": std_dev}
    }
