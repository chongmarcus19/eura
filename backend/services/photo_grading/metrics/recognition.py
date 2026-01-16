"""
Garment Recognition Confidence Check

Uses YOLO detection confidence score
"""

from typing import Dict, Optional

try:
    from ..config import GradingConfig
except ImportError:
    from config import GradingConfig


def check_recognition(confidence: Optional[float]) -> Dict:
    """
    Check if AI model is confident it detected clothing.
    
    Args:
        confidence: YOLO detection confidence (0.0 to 1.0)
        
    Returns:
        dict with keys: pass, score, feedback
    """
    # If no confidence provided (YOLO not set up yet), skip this check
    if confidence is None:
        return {
            "pass": True,
            "score": 100,  # Default to passing
            "feedback": None,
            "raw_value": None,
            "skipped": True
        }
    
    # Check minimum confidence threshold
    if confidence < GradingConfig.RECOGNITION_CONFIDENCE_MIN:
        return {
            "pass": False,
            "score": 0,
            "feedback": "Can't identify clothing clearly",
            "raw_value": confidence,
            "skipped": False
        }
    
    # Scale 70-100% confidence to 0-100 score
    # Higher confidence = better score
    score = ((confidence - 0.70) / 0.30) * 100
    score = max(0, min(100, score))
    
    return {
        "pass": True,
        "score": score,
        "feedback": None,
        "raw_value": confidence,
        "skipped": False
    }
