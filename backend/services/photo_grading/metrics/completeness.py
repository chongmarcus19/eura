"""
Completeness Check V2 - Detect truncated clothing items using truncation scoring

KEY IMPROVEMENT: Separates "zoom level" from "truncation"
- Old approach: Used mask area % as "visibility" (conflated scale with completeness)
- New approach: Compute truncation score based on edge contact + bbox behavior
"""

import numpy as np
from typing import Dict, Optional, Tuple

try:
    from ..config import GradingConfig
except ImportError:
    from config import GradingConfig


def _get_bbox(mask: np.ndarray) -> Tuple[int, int, int, int]:
    """Get bounding box of mask (y_min, y_max, x_min, x_max)"""
    coords = np.where(mask > 0)
    if len(coords[0]) == 0:
        return 0, 0, 0, 0
    return coords[0].min(), coords[0].max(), coords[1].min(), coords[1].max()


def _compute_perimeter_touch(mask: np.ndarray, edge_pixels: int, img_h: int, img_w: int) -> float:
    """
    Compute what % of mask perimeter touches image edges.
    Helps distinguish "tiny accidental touch" vs "true cut".
    """
    try:
        from scipy.ndimage import binary_erosion
        
        eroded = binary_erosion(mask > 0)
        perimeter = (mask > 0) & ~eroded
        perimeter_count = np.sum(perimeter)
        
        if perimeter_count == 0:
            return 0.0
        
        # Count perimeter pixels near edges - use | for element-wise OR, not bitwise
        edge_mask = np.zeros_like(perimeter, dtype=bool)
        edge_mask[:edge_pixels, :] = True  # top
        edge_mask[-edge_pixels:, :] = True  # bottom
        edge_mask[:, :edge_pixels] = True   # left
        edge_mask[:, -edge_pixels:] = True  # right
        
        edge_perimeter = np.sum(perimeter & edge_mask)
        
        return edge_perimeter / perimeter_count
    except ImportError:
        # Fallback if scipy not available: simple approximation
        return 0.0


def check_completeness_v2(mask: Optional[np.ndarray], image_shape: tuple, category: Optional[str] = None) -> Dict:
    """
    Check if clothing item is truncated at image edges using truncation scoring.
    
    Truncation Score Components:
    1. Edge touch detection (resolution-aware)
    2. Edge coverage (bbox-relative, not full image)
    3. Perimeter touch ratio (tiny touch vs true cut)
    4. Side asymmetry (one side cut vs both sides fill frame)
    5. Category-aware penalties
    
    Category Penalties:
    - upper_clothes: top=0.4, bottom=0.4, sides=0.8
    - pants: top=0.6, bottom=0.5, sides=0.8
    - unknown: all edges=0.6
    
    Truncation Score Interpretation:
    - <0.30: Accept (likely natural boundary or properly framed)
    - 0.30-0.70: Uncertain (for now reject; later can prompt user)
    - >0.70: Reject (clear truncation)
    
    Args:
        mask: Binary segmentation mask (item pixels > 0)
        image_shape: (height, width)
        category: 'upper_clothes', 'pants', or None
        
    Returns:
        dict with pass, score, feedback, raw_value with truncation analysis
    """
    # If no mask provided, skip check
    if mask is None:
        return {
            "pass": True,
            "score": 100,
            "feedback": None,
            "raw_value": None,
            "skipped": True
        }
    
    img_h, img_w = image_shape
    
    # Resolution-aware edge threshold (0.5% of shorter dimension, min 5px)
    edge_pixels = max(
        GradingConfig.COMPLETENESS_EDGE_THRESHOLD_MIN,
        int(GradingConfig.COMPLETENESS_EDGE_THRESHOLD_PERCENT * min(img_h, img_w))
    )
    
    # Get bbox of mask
    y_min, y_max, x_min, x_max = _get_bbox(mask)
    bbox_h = y_max - y_min + 1
    bbox_w = x_max - x_min + 1
    
    if bbox_h == 0 or bbox_w == 0:
        return {
            "pass": False,
            "score": 0,
            "feedback": "Empty mask",
            "raw_value": {"truncation_score": 1.0, "reason": "empty_mask"},
            "skipped": False
        }
    
    # Check bbox proximity to edges
    touches_top = y_min < edge_pixels
    touches_bottom = y_max >= (img_h - edge_pixels)
    touches_left = x_min < edge_pixels
    touches_right = x_max >= (img_w - edge_pixels)
    
    # Extract edge regions within bbox span (bbox-relative coverage)
    top_edge = mask[:edge_pixels, x_min:x_max+1] if touches_top else None
    bottom_edge = mask[-edge_pixels:, x_min:x_max+1] if touches_bottom else None
    left_edge = mask[y_min:y_max+1, :edge_pixels] if touches_left else None
    right_edge = mask[y_min:y_max+1, -edge_pixels:] if touches_right else None
    
    # Compute edge coverage (within bbox span, not full image)
    top_coverage = np.sum(np.any(top_edge > 0, axis=0)) / bbox_w if touches_top and top_edge is not None else 0.0
    bottom_coverage = np.sum(np.any(bottom_edge > 0, axis=0)) / bbox_w if touches_bottom and bottom_edge is not None else 0.0
    left_coverage = np.sum(np.any(left_edge > 0, axis=1)) / bbox_h if touches_left and left_edge is not None else 0.0
    right_coverage = np.sum(np.any(right_edge > 0, axis=1)) / bbox_h if touches_right and right_edge is not None else 0.0
    
    # Compute perimeter touch ratio
    perimeter_touch = _compute_perimeter_touch(mask, edge_pixels, img_h, img_w)
    
    # Detect side asymmetry (one side heavily touched vs other)
    side_asymmetry = abs(left_coverage - right_coverage) if (touches_left or touches_right) else 0.0
    
    # Category-aware penalty weights
    if category == 'upper_clothes':
        # For tops: sides are most critical, top/bottom moderate
        # (Allow natural waist endings, but catch hip cutoffs)
        weights = {'top': 0.4, 'bottom': 0.4, 'left': 0.8, 'right': 0.8}
    elif category == 'pants':
        # For pants: top is critical (missing waist bad), bottom moderate (ankles ok), sides critical
        weights = {'top': 0.6, 'bottom': 0.5, 'left': 0.8, 'right': 0.8}
    else:
        # Unknown category: moderate on all edges
        weights = {'top': 0.6, 'bottom': 0.6, 'left': 0.6, 'right': 0.6}
    
    # Compute truncation contributions per edge
    # Formula: weight * coverage * (1 + perimeter_bonus)
    # perimeter_bonus: if high perimeter touch, it's likely a real cut
    perimeter_bonus = min(perimeter_touch * 2, 0.5)  # cap at 0.5
    
    truncation_components = {}
    truncation_score = 0.0
    
    if touches_top and top_coverage > 0.1:  # ignore tiny touches
        component = weights['top'] * top_coverage * (1 + perimeter_bonus)
        truncation_components['top'] = component
        truncation_score += component
    
    if touches_bottom and bottom_coverage > 0.1:
        component = weights['bottom'] * bottom_coverage * (1 + perimeter_bonus)
        truncation_components['bottom'] = component
        truncation_score += component
    
    if touches_left and left_coverage > 0.1:
        # Apply asymmetry penalty if one side is way more than other
        asymmetry_penalty = 1.0 + (side_asymmetry * 0.5) if side_asymmetry > GradingConfig.COMPLETENESS_SIDE_ASYMMETRY_MAX else 1.0
        component = weights['left'] * left_coverage * (1 + perimeter_bonus) * asymmetry_penalty
        truncation_components['left'] = component
        truncation_score += component
    
    if touches_right and right_coverage > 0.1:
        asymmetry_penalty = 1.0 + (side_asymmetry * 0.5) if side_asymmetry > GradingConfig.COMPLETENESS_SIDE_ASYMMETRY_MAX else 1.0
        component = weights['right'] * right_coverage * (1 + perimeter_bonus) * asymmetry_penalty
        truncation_components['right'] = component
        truncation_score += component
    
    # Special case: both left and right touching with similar coverage = "fills frame" (acceptable)
    if touches_left and touches_right:
        if side_asymmetry < 0.2 and abs(left_coverage - right_coverage) < 0.15:
            # Centered garment filling frame - reduce penalty
            truncation_score *= 0.6
            truncation_components['both_sides_centered'] = True
    
    # Cap truncation score at 1.0
    truncation_score = min(truncation_score, 1.0)
    
    # Decision thresholds
    accept_threshold = GradingConfig.COMPLETENESS_TRUNCATION_ACCEPT
    reject_threshold = GradingConfig.COMPLETENESS_TRUNCATION_REJECT
    
    edge_analysis = {
        "truncation_score": truncation_score,
        "truncation_components": truncation_components,
        "edge_touches": {
            "top": touches_top,
            "bottom": touches_bottom,
            "left": touches_left,
            "right": touches_right
        },
        "edge_coverage": {
            "top": top_coverage,
            "bottom": bottom_coverage,
            "left": left_coverage,
            "right": right_coverage
        },
        "perimeter_touch": perimeter_touch,
        "side_asymmetry": side_asymmetry,
        "bbox": {"y_min": int(y_min), "y_max": int(y_max), "x_min": int(x_min), "x_max": int(x_max)},
        "category": category
    }
    
    if truncation_score < accept_threshold:
        return {
            "pass": True,
            "score": 100,
            "feedback": None,
            "raw_value": edge_analysis,
            "skipped": False
        }
    else:
        # Determine which edges contributed most to truncation
        contributing_edges = [edge for edge, val in truncation_components.items() 
                             if isinstance(val, float) and val > 0.2]
        
        return {
            "pass": False,
            "score": 0,
            "feedback": f"Item appears truncated (score: {truncation_score:.2f})",
            "raw_value": {
                **edge_analysis,
                "contributing_edges": contributing_edges
            },
            "skipped": False
        }
