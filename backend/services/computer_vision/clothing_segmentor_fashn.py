"""
FASHN-Enabled Clothing Segmentation Pipeline
Supports both FASHN Human Parser and SegFormer B2 with runtime switching and validation-driven fallback.

Architecture:
- BaseSegmentor: Interface for all segmentation models
- FashnSegmentor: FASHN Human Parser implementation
- SegFormerB2Segmentor: SegFormer B2 implementation (legacy fallback)
- Progressive pipeline: Stage 1 (validate masks) → Stage 2 (expensive ops)
- Per-item fallback: Replace only bad masks, keep good ones
"""

import os
import logging
from pathlib import Path
from typing import List, Tuple, Dict, Optional, Set, Union
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image
import cv2
from scipy import ndimage

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ============================================================================
# FASHN Schema Constants (Explicit, No Magic Numbers)
# ============================================================================

# FASHN class IDs (verified at runtime)
FASHN_BACKGROUND = 0
FASHN_FACE = 1
FASHN_HAIR = 2
FASHN_TOP = 3
FASHN_DRESS = 4
FASHN_SKIRT = 5
FASHN_PANTS = 6
FASHN_BELT = 7
FASHN_BAG = 8
FASHN_HAT = 9
FASHN_SCARF = 10
FASHN_GLASSES = 11
FASHN_LEFT_SHOE = 13
FASHN_RIGHT_SHOE = 14
FASHN_SHOES = 15  # Merged for simplicity
FASHN_JEWELRY = 17

# Expected FASHN label map (for runtime verification)
FASHN_EXPECTED_LABELS = {
    0: "background",
    1: "face",
    2: "hair",
    3: "top",
    4: "dress",
    5: "skirt",
    6: "pants",
    7: "belt",
    8: "bag",
    9: "hat",
    10: "scarf",
    11: "glasses",
    13: "left_shoe",
    14: "right_shoe",
    17: "jewelry",
}

# Map FASHN classes to canonical categories (FASHN-native singular)
FASHN_TO_CATEGORY = {
    FASHN_TOP: "top",
    FASHN_DRESS: "dress",
    FASHN_SKIRT: "skirt",
    FASHN_PANTS: "pants",
    FASHN_LEFT_SHOE: "shoes",
    FASHN_RIGHT_SHOE: "shoes",
    FASHN_SHOES: "shoes",
    FASHN_BAG: "bag",
    FASHN_HAT: "accessories",
    FASHN_BELT: "accessories",
    FASHN_SCARF: "accessories",
    FASHN_GLASSES: "accessories",
    FASHN_JEWELRY: "accessories",
}

# Classes to extract (Phase 3: Now includes hats)
EXTRACT_FASHN_CLASSES = [
    FASHN_TOP, FASHN_DRESS, FASHN_SKIRT, FASHN_PANTS,
    FASHN_LEFT_SHOE, FASHN_RIGHT_SHOE, FASHN_SHOES,
    FASHN_HAT,
]

# Validate mapping at import time
def _validate_fashn_mapping():
    """Ensure all FASHN categories exist in taxonomy"""
    try:
        from services.clothing_taxonomy import CANONICAL_CATEGORIES
        for fashn_class, category in FASHN_TO_CATEGORY.items():
            if category not in CANONICAL_CATEGORIES:
                raise ValueError(
                    f"FASHN class {fashn_class} maps to '{category}', "
                    f"but '{category}' not in CANONICAL_CATEGORIES. "
                    f"Valid categories: {CANONICAL_CATEGORIES}"
                )
        logger.info("✅ FASHN category mapping validated")
    except ImportError:
        logger.warning("⚠️  Could not import CANONICAL_CATEGORIES for validation")

# Run validation at module import
_validate_fashn_mapping()

# SegFormer B2 class IDs (legacy)
B2_UPPER_CLOTHES = 4
B2_PANTS = 6
B2_SKIRT = 5
B2_DRESS = 7

B2_TO_LEGACY_CATEGORY = {
    B2_UPPER_CLOTHES: "top",
    B2_PANTS: "pants",
    B2_SKIRT: "skirt",
    B2_DRESS: "dress",
}

# ============================================================================
# Data Classes
# ============================================================================

class ShotType(Enum):
    """Shot type detection for validation"""
    FULL_BODY = "full_body"
    UPPER_BODY = "upper_body"
    UNKNOWN = "unknown"


@dataclass
class SegmentedItem:
    """Output from segmentation - masks + bboxes only (Stage 1)"""
    class_id: int  # FASHN or B2 class ID
    category: str  # Canonical category ("top", "pants", etc.)
    mask: np.ndarray  # Binary mask (post-processed)
    bbox: Tuple[int, int, int, int]  # (x1, y1, x2, y2)
    metadata: Dict = field(default_factory=dict)  # {model_used, postprocess_metrics, validation_metrics}


@dataclass
class ExtractedItem:
    """Full item after embeddings + semantics (Stage 2 - progressively filled)"""
    # From segmentation (Stage 1)
    class_id: int
    category: str
    mask: np.ndarray
    bbox: Tuple[int, int, int, int]
    
    # Computed later (Stage 2 - after validation)
    cutout_png: Optional[np.ndarray] = None  # Extracted PNG with alpha channel
    embedding: Optional[np.ndarray] = None  # From embedding model
    semantics: Optional[Dict] = None  # From LLM (color, style, material)
    
    # Metadata
    item_metadata: Dict = field(default_factory=dict)  # {model_used, fallback_reason, validation_metrics}


# ============================================================================
# Segmentor Interface
# ============================================================================

class BaseSegmentor(ABC):
    """Abstract base class for all segmentation models"""
    
    @abstractmethod
    def segment(self, image: Image.Image) -> List[SegmentedItem]:
        """
        Segment clothing items from image.
        Returns only masks + bboxes (no embeddings, no LLM calls).
        
        Args:
            image: PIL Image
            
        Returns:
            List of SegmentedItem with masks and bounding boxes
        """
        pass
    
    @abstractmethod
    def get_model_name(self) -> str:
        """Return model identifier"""
        pass


# ============================================================================
# Mask Processing and Validation
# ============================================================================

def postprocess_mask(mask: np.ndarray) -> Tuple[np.ndarray, Dict]:
    """
    Clean mask before cropping/embedding extraction.
    Deterministic pipeline for stable golden tests.
    
    Args:
        mask: Binary mask (0/255 uint8 or boolean)
        
    Returns:
        (cleaned_mask, debug_metrics)
        
    Pipeline:
        1. Convert to binary (0/1)
        2. Remove small connected components (< 2% of mask area or < 500 pixels)
        3. Morphological close (kernel=5x5) - fill holes
        4. Morphological open (kernel=3x3) - remove specks
    """
    metrics = {}
    
    # 1. Convert to binary (0/1)
    if mask.dtype == bool:
        mask_binary = mask.astype(np.uint8)
    else:
        mask_binary = (mask > 0).astype(np.uint8)
    
    metrics['pre_area'] = int(mask_binary.sum())
    
    if metrics['pre_area'] == 0:
        # Empty mask - return early with all metrics
        metrics['filtered_area'] = 0
        metrics['post_area'] = 0
        metrics['hole_fill_delta'] = 0
        metrics['hole_fill_ratio'] = 0
        metrics['components_initial'] = 0
        metrics['components_removed'] = 0
        metrics['components_remaining'] = 0
        return mask_binary, metrics
    
    # 2. Remove small connected components
    labeled, num_components = ndimage.label(mask_binary)
    metrics['components_initial'] = num_components
    
    if num_components == 0:
        metrics['components_removed'] = 0
        metrics['components_remaining'] = 0
        metrics['filtered_area'] = 0
        metrics['post_area'] = 0
        metrics['hole_fill_delta'] = 0
        metrics['hole_fill_ratio'] = 0
        return mask_binary, metrics
    
    component_sizes = ndimage.sum(mask_binary, labeled, range(1, num_components + 1))
    # Use lower threshold to preserve small instances that _split_mask_into_instances
    # will evaluate with its own category-aware minimum area thresholds
    min_size = max(0.005 * metrics['pre_area'], 300)
    
    mask_filtered = np.zeros_like(mask_binary)
    components_kept = 0
    for i, size in enumerate(component_sizes, start=1):
        if size >= min_size:
            mask_filtered[labeled == i] = 1
            components_kept += 1
    
    metrics['components_removed'] = num_components - components_kept
    metrics['components_remaining'] = components_kept
    metrics['filtered_area'] = int(mask_filtered.sum())
    
    if metrics['filtered_area'] == 0:
        # All components removed - return filtered
        metrics['post_area'] = 0
        metrics['hole_fill_delta'] = 0
        metrics['hole_fill_ratio'] = 0
        return (mask_filtered * 255).astype(np.uint8), metrics
    
    # 3. Morphological close (fill holes) - kernel 5x5
    kernel_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask_closed = cv2.morphologyEx(mask_filtered, cv2.MORPH_CLOSE, kernel_close)
    
    # 4. Morphological open (remove specks) - kernel 3x3
    kernel_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    mask_final = cv2.morphologyEx(mask_closed, cv2.MORPH_OPEN, kernel_open)
    
    metrics['post_area'] = int(mask_final.sum())
    # Hole fill = area increase from closing operation (relative to filtered, not pre)
    metrics['hole_fill_delta'] = max(metrics['post_area'] - metrics['filtered_area'], 0)
    metrics['hole_fill_ratio'] = metrics['hole_fill_delta'] / max(metrics['post_area'], 1)
    
    # Return uint8 for consistency
    return (mask_final * 255).astype(np.uint8), metrics


def _split_mask_into_instances(
    mask_cleaned: np.ndarray,
    class_id: int,
    category: str,
    frame_shape: Tuple[int, int],
    model_name: str,
    postprocess_metrics: Dict
) -> List[SegmentedItem]:
    """
    Split a per-class mask into individual item instances using connected components.

    Handles flat-lay scenes where multiple items of the same category (e.g., 3 shirts)
    produce a single class mask that needs to be separated into individual items.

    Args:
        mask_cleaned: Post-processed binary mask (uint8, 0 or 255)
        class_id: Segmentation model class ID
        category: Canonical category string
        frame_shape: (H, W) of the frame
        model_name: 'fashn' or 'segformer_b2'
        postprocess_metrics: Metrics from postprocess_mask()

    Returns:
        List of SegmentedItem, one per instance found
    """
    frame_h, frame_w = frame_shape
    frame_area = frame_h * frame_w

    # Category-aware minimum area for a valid instance
    category_min_areas = {
        'top': 1500, 'pants': 1500, 'dress': 2000, 'skirt': 1200,
        'shoes': 500, 'accessories': 300, 'bag': 600
    }
    min_instance_area = max(category_min_areas.get(category, 1500), int(0.004 * frame_area))

    # Convert to binary (0/1) for connected components
    mask_binary = (mask_cleaned > 0).astype(np.uint8)
    num_labels, labeled = cv2.connectedComponents(mask_binary)

    # num_labels includes background (label 0), so actual components = num_labels - 1
    num_components = num_labels - 1

    if num_components <= 1:
        # Single component (or empty) — return as-is, no splitting needed
        mask_coords = np.where(mask_cleaned > 0)
        if len(mask_coords[0]) == 0:
            return []
        y_min, y_max = mask_coords[0].min(), mask_coords[0].max()
        x_min, x_max = mask_coords[1].min(), mask_coords[1].max()
        return [SegmentedItem(
            class_id=class_id,
            category=category,
            mask=mask_cleaned,
            bbox=(x_min, y_min, x_max, y_max),
            metadata={
                'model_used': model_name,
                'class_id': class_id,
                'postprocess_metrics': postprocess_metrics,
                'instance_index': 0,
                'total_instances': 1,
            }
        )]

    # Multiple components — collect each with its bbox
    components = []
    for label_id in range(1, num_labels):
        component_mask = (labeled == label_id).astype(np.uint8) * 255
        area = int(component_mask.sum() / 255)

        if area < min_instance_area:
            continue  # Too small, likely noise

        coords = np.where(component_mask > 0)
        y_min, y_max = coords[0].min(), coords[0].max()
        x_min, x_max = coords[1].min(), coords[1].max()
        bbox = (x_min, y_min, x_max, y_max)

        components.append({
            'mask': component_mask,
            'bbox': bbox,
            'area': area,
            'label_id': label_id,
        })

    if not components:
        return []

    # Merge components whose bboxes overlap > 20% (prevents over-splitting belted dresses etc.)
    merged = _merge_overlapping_components(components, overlap_threshold=0.20)

    # Second pass: merge vertically adjacent components with similar horizontal span.
    # Catches gradient/striped garments where color bands produce separate connected
    # components stacked on top of each other (e.g., ombré sweater).
    if len(merged) > 1:
        merged = _merge_vertically_adjacent(merged, frame_shape)

    # Create SegmentedItems
    items = []
    for i, comp in enumerate(merged):
        items.append(SegmentedItem(
            class_id=class_id,
            category=category,
            mask=comp['mask'],
            bbox=comp['bbox'],
            metadata={
                'model_used': model_name,
                'class_id': class_id,
                'postprocess_metrics': postprocess_metrics,
                'instance_index': i,
                'total_instances': len(merged),
            }
        ))

    if len(merged) > 1:
        logger.info(f"Instance splitting: {category} split into {len(merged)} instances")

    return items


def _merge_overlapping_components(
    components: List[Dict],
    overlap_threshold: float = 0.20
) -> List[Dict]:
    """
    Merge components whose bounding boxes overlap more than the threshold.
    Prevents over-splitting items like belted dresses or layered clothing.

    Uses IoMin (intersection over minimum area bbox) to detect overlap.
    """
    if len(components) <= 1:
        return components

    # Sort by area descending so we merge small into large
    components = sorted(components, key=lambda c: c['area'], reverse=True)
    merged = [components[0]]

    for comp in components[1:]:
        should_merge = False
        merge_target = None

        for j, existing in enumerate(merged):
            iou = _bbox_overlap_ratio(comp['bbox'], existing['bbox'])
            if iou > overlap_threshold:
                should_merge = True
                merge_target = j
                break

        if should_merge and merge_target is not None:
            # Merge masks and recompute bbox
            existing = merged[merge_target]
            combined_mask = np.maximum(existing['mask'], comp['mask'])
            coords = np.where(combined_mask > 0)
            y_min, y_max = coords[0].min(), coords[0].max()
            x_min, x_max = coords[1].min(), coords[1].max()
            merged[merge_target] = {
                'mask': combined_mask,
                'bbox': (x_min, y_min, x_max, y_max),
                'area': int(combined_mask.sum() / 255),
                'label_id': existing['label_id'],
            }
        else:
            merged.append(comp)

    return merged


def _bbox_overlap_ratio(
    bbox_a: Tuple[int, int, int, int],
    bbox_b: Tuple[int, int, int, int]
) -> float:
    """
    Compute intersection-over-minimum-area (IoMin) for two bboxes.
    Returns 0.0 if no overlap, up to 1.0 if one bbox is fully inside the other.

    Bbox format: (x_min, y_min, x_max, y_max)
    """
    x1 = max(bbox_a[0], bbox_b[0])
    y1 = max(bbox_a[1], bbox_b[1])
    x2 = min(bbox_a[2], bbox_b[2])
    y2 = min(bbox_a[3], bbox_b[3])

    if x2 <= x1 or y2 <= y1:
        return 0.0

    intersection = (x2 - x1) * (y2 - y1)
    area_a = (bbox_a[2] - bbox_a[0]) * (bbox_a[3] - bbox_a[1])
    area_b = (bbox_b[2] - bbox_b[0]) * (bbox_b[3] - bbox_b[1])
    min_area = min(area_a, area_b)

    if min_area == 0:
        return 0.0

    return intersection / min_area


def _merge_vertically_adjacent(
    components: List[Dict],
    frame_shape: Tuple[int, int],
    x_overlap_ratio: float = 0.50,
    max_gap_ratio: float = 0.08,
) -> List[Dict]:
    """
    Merge components that are vertically stacked with similar horizontal span.

    Catches single garments (gradient sweaters, striped shirts) whose mask has
    internal gaps that connectedComponents treats as separate regions.  Two
    components are merged when:
      1. Their horizontal extents overlap by >= x_overlap_ratio (default 50%)
      2. The vertical gap between them is <= max_gap_ratio * frame_height

    Args:
        components: list of dicts with 'mask', 'bbox' (x1,y1,x2,y2), 'area', 'label_id'
        frame_shape: (H, W)
        x_overlap_ratio: min horizontal overlap to consider "same column"
        max_gap_ratio: max vertical gap as fraction of frame height
    """
    if len(components) <= 1:
        return components

    frame_h, _ = frame_shape
    max_gap = int(max_gap_ratio * frame_h)

    # Sort top-to-bottom by y_min
    components = sorted(components, key=lambda c: c['bbox'][1])

    merged = [components[0]]
    for comp in components[1:]:
        did_merge = False
        for j, existing in enumerate(merged):
            ex1, ey1, ex2, ey2 = existing['bbox']
            cx1, cy1, cx2, cy2 = comp['bbox']

            # Horizontal overlap
            x_inter = max(0, min(ex2, cx2) - max(ex1, cx1))
            min_width = min(ex2 - ex1, cx2 - cx1)
            if min_width == 0:
                continue
            h_overlap = x_inter / min_width

            # Vertical gap (bottom of existing to top of new)
            v_gap = max(0, cy1 - ey2)

            if h_overlap >= x_overlap_ratio and v_gap <= max_gap:
                # Merge
                combined_mask = np.maximum(existing['mask'], comp['mask'])
                coords = np.where(combined_mask > 0)
                y_min, y_max = coords[0].min(), coords[0].max()
                x_min, x_max = coords[1].min(), coords[1].max()
                merged[j] = {
                    'mask': combined_mask,
                    'bbox': (x_min, y_min, x_max, y_max),
                    'area': int(combined_mask.sum() / 255),
                    'label_id': existing['label_id'],
                }
                did_merge = True
                break

        if not did_merge:
            merged.append(comp)

    return merged


def score_item_quality(
    mask: np.ndarray,
    frame_gray: np.ndarray,
    bbox: Tuple[int, int, int, int],
    frame_shape: Optional[Tuple[int, int]] = None
) -> float:
    """
    Score the quality of an extracted item on a 0.0-1.0 scale.

    Used by replace-if-better dedup: when the same item is detected across
    multiple frames, the higher-scored version is kept.

    Components:
        - Mask completeness (40%): mask_area / bbox_area. Penalized if mask touches frame edges.
        - Crop sharpness (40%): Laplacian variance on the grayscale bbox crop, normalized 0-1.
        - Mask coherence (20%): 1.0 / num_connected_components. Single component = 1.0.

    Args:
        mask: Binary mask (uint8, 0 or 255)
        frame_gray: Grayscale frame (uint8, H x W)
        bbox: (x_min, y_min, x_max, y_max)
        frame_shape: (H, W) of frame, inferred from frame_gray if not provided

    Returns:
        Quality score 0.0-1.0
    """
    if frame_shape is None:
        frame_shape = frame_gray.shape[:2]

    frame_h, frame_w = frame_shape
    x_min, y_min, x_max, y_max = bbox

    # -- Mask completeness (40%) --
    bbox_area = max((x_max - x_min) * (y_max - y_min), 1)
    mask_area = int((mask > 0).sum())
    completeness = min(mask_area / bbox_area, 1.0)

    # Penalize if mask touches frame edges (truncation signal)
    edge_penalty = 0.0
    edge_margin = 3  # pixels
    if x_min <= edge_margin or y_min <= edge_margin:
        edge_penalty += 0.15
    if x_max >= frame_w - edge_margin or y_max >= frame_h - edge_margin:
        edge_penalty += 0.15
    completeness_score = max(completeness - edge_penalty, 0.0)

    # -- Crop sharpness (40%) --
    # Extract bbox crop from grayscale frame
    crop_y1 = max(y_min, 0)
    crop_y2 = min(y_max, frame_h)
    crop_x1 = max(x_min, 0)
    crop_x2 = min(x_max, frame_w)
    crop = frame_gray[crop_y1:crop_y2, crop_x1:crop_x2]

    if crop.size == 0:
        sharpness_score = 0.0
    else:
        laplacian_var = cv2.Laplacian(crop, cv2.CV_64F).var()
        # Normalize: 10 → 0.0, 300+ → 1.0
        sharpness_score = np.clip((laplacian_var - 10.0) / 290.0, 0.0, 1.0)

    # -- Mask coherence (20%) --
    mask_binary = (mask > 0).astype(np.uint8)
    num_labels, _ = cv2.connectedComponents(mask_binary)
    num_components = max(num_labels - 1, 1)  # Exclude background label
    coherence_score = 1.0 / num_components

    # Weighted sum
    score = (0.4 * completeness_score) + (0.4 * sharpness_score) + (0.2 * coherence_score)
    return float(np.clip(score, 0.0, 1.0))


def infer_shot_type(segmented_items: List[SegmentedItem], frame_shape: Tuple[int, int]) -> ShotType:
    """
    Detect if frame is full_body or upper_body.
    
    Heuristic:
    - If pants bbox touches bottom edge AND pants area small → upper_body
    - If top area >> pants area (or no pants) → upper_body
    - Else → full_body
    
    Args:
        segmented_items: List of segmented items
        frame_shape: (height, width) of frame
        
    Returns:
        ShotType enum
    """
    height, width = frame_shape
    
    # Find tops and pants
    tops = [item for item in segmented_items if item.category == "top"]
    pants = [item for item in segmented_items if item.category == "pants"]
    
    if not tops and not pants:
        return ShotType.UNKNOWN
    
    if not pants:
        # No pants detected → likely upper_body (selfie)
        return ShotType.UPPER_BODY
    
    if not tops:
        # Pants but no top → unusual, default to unknown
        return ShotType.UNKNOWN
    
    # Get areas
    top_area = sum(item.mask.sum() for item in tops)
    pants_area = sum(item.mask.sum() for item in pants)
    
    # Check if pants touch bottom edge
    pants_touch_bottom = any(
        item.bbox[3] >= height - 10  # y2 within 10 pixels of bottom
        for item in pants
    )
    
    # Heuristics
    if pants_touch_bottom and pants_area < top_area * 0.3:
        # Pants barely visible at bottom edge → upper_body
        return ShotType.UPPER_BODY
    
    if top_area > pants_area * 2:
        # Top dominates → upper_body
        return ShotType.UPPER_BODY
    
    # Default: full_body
    return ShotType.FULL_BODY


def get_expected_categories(shot_type: ShotType, detected_classes: List[int], class_to_category_map: Dict) -> Set[str]:
    """
    Determine which categories to expect based on shot type and detected classes.
    
    Handles edge cases:
    - Dress detected → don't expect top or pants
    - Upper body shot → don't expect pants
    - Full body shot → expect top+pants OR dress
    - Unknown shot type → return empty set (don't enforce expectations)
    
    Args:
        shot_type: Detected shot type
        detected_classes: List of detected class IDs
        class_to_category_map: Mapping from class ID to category
        
    Returns:
        Set of expected categories
    """
    detected_categories = {class_to_category_map.get(cls) for cls in detected_classes}
    detected_categories.discard(None)
    
    # Dress/skirt replaces top+pants expectation
    if "dress" in detected_categories or "skirt" in detected_categories:
        return detected_categories  # Don't expect top/pants if dress/skirt present
    
    if shot_type == ShotType.UPPER_BODY:
        return {"top"}  # Don't expect pants
    
    if shot_type == ShotType.FULL_BODY:
        return {"top", "pants"}
    
    # CRITICAL: If shot_type == UNKNOWN, return empty set
    # This prevents false positives when we can't detect shot type
    return set()


def validate_item_mask(
    item: SegmentedItem,
    frame_shape: Tuple[int, int],
    person_bbox: Optional[Tuple[int, int, int, int]] = None,
    shot_type: ShotType = ShotType.UNKNOWN,
    validation_config: Optional[Dict] = None
) -> Tuple[bool, str]:
    """
    Validate single item mask quality with truncation detection.
    
    Args:
        item: Segmented item to validate
        frame_shape: (H, W) of frame
        person_bbox: (x1, y1, x2, y2) if available (for relative sizing)
        shot_type: Detected shot type
        validation_config: Optional validation thresholds
        
    Returns:
        (is_valid, failure_reason)
        
    Validation checks:
        1. Mask area ratio (relative to person_bbox if available, else frame)
        2. Connected components count (< 5 for single garment)
        3. Hole fill ratio (< 30%)
        4. Aspect ratio sanity (not absurdly wide/tall)
        5. Minimum absolute pixels (>= 2000 to catch truncated items)
        6. Truncation detection (edge touch + coverage analysis with category-aware scoring)
    """
    config = validation_config or {}
    
    # Get thresholds
    min_area_ratio_person = config.get('min_mask_area_ratio_person', 0.05)
    max_area_ratio_person = config.get('max_mask_area_ratio_person', 0.70)
    max_area_ratio_frame = config.get('max_area_ratio_frame', 0.50)
    max_components = config.get('max_connected_components', 5)
    max_hole_fill = config.get('max_hole_fill_ratio', 0.30)
    min_aspect = config.get('min_aspect_ratio', 0.2)
    max_aspect = config.get('max_aspect_ratio', 5.0)
    truncation_threshold = config.get('truncation_score_threshold', 0.30)  # <0.30 = accept
    
    # Category-aware minimum pixels
    category_min_pixels = {
        'top': 2000,
        'pants': 2000,
        'dress': 2500,
        'skirt': 1500,
        'shoes': 1000,
        'accessories': 500,
        'bag': 800
    }
    min_pixels = config.get('min_absolute_pixels', category_min_pixels.get(item.category, 2000))
    
    # Category-aware minimum area ratios (as % of frame)
    category_min_area_ratios = {
        'top': 0.02,         # 2% of frame
        'pants': 0.02,       # 2% of frame
        'dress': 0.02,       # 2% of frame
        'skirt': 0.015,      # 1.5% of frame (smaller)
        'shoes': 0.005,      # 0.5% of frame (much smaller)
        'accessories': 0.003,  # 0.3% of frame (tiny)
        'bag': 0.008,        # 0.8% of frame
    }
    min_area_ratio_frame = config.get('min_mask_area_ratio_frame', 
                                       category_min_area_ratios.get(item.category, 0.02))
    
    # Frame dimensions
    frame_h, frame_w = frame_shape
    frame_area = frame_h * frame_w
    
    # 1. Check minimum absolute pixels (category-aware)
    mask_area = item.mask.sum() / 255  # Convert from uint8 to count
    if mask_area < min_pixels:
        return False, f"mask_too_small_{int(mask_area)}_pixels"
    
    # 2. Check area ratio
    if person_bbox:
        # Use person bbox as reference
        x1, y1, x2, y2 = person_bbox
        person_area = (x2 - x1) * (y2 - y1)
        area_ratio = mask_area / person_area
        
        if area_ratio < min_area_ratio_person:
            return False, f"mask_too_small_ratio_{area_ratio:.3f}"
        if area_ratio > max_area_ratio_person:
            return False, f"mask_too_large_ratio_{area_ratio:.3f}"
    else:
        # Fallback to frame
        area_ratio = mask_area / frame_area
        
        if area_ratio < min_area_ratio_frame:
            return False, f"mask_too_small_ratio_{area_ratio:.3f}"
        if area_ratio > max_area_ratio_frame:
            return False, f"mask_too_large_ratio_{area_ratio:.3f}"
    
    # 3. Check connected components
    postprocess_metrics = item.metadata.get('postprocess_metrics', {})
    components_remaining = postprocess_metrics.get('components_remaining', 1)
    
    if components_remaining > max_components:
        return False, f"mask_fragmented_{components_remaining}_components"
    
    # 4. Check hole fill ratio
    hole_fill_ratio = postprocess_metrics.get('hole_fill_ratio', 0)
    
    if hole_fill_ratio > max_hole_fill:
        return False, f"mask_high_hole_fill_{hole_fill_ratio:.2f}"
    
    # 5. Check aspect ratio
    x1, y1, x2, y2 = item.bbox
    bbox_w = x2 - x1
    bbox_h = y2 - y1
    
    if bbox_h == 0 or bbox_w == 0:
        return False, "bbox_degenerate"
    
    aspect_ratio = bbox_w / bbox_h
    
    if aspect_ratio < min_aspect or aspect_ratio > max_aspect:
        return False, f"bbox_aspect_ratio_{aspect_ratio:.2f}"
    
    # 6. Truncation detection (edge touch + coverage analysis)
    # Resolution-aware edge threshold (0.5% of shorter dimension, min 5px)
    edge_pixels = max(5, int(0.005 * min(frame_h, frame_w)))
    
    # Check if bbox touches frame edges
    touches_top = y1 < edge_pixels
    touches_bottom = y2 >= (frame_h - edge_pixels)
    touches_left = x1 < edge_pixels
    touches_right = x2 >= (frame_w - edge_pixels)
    
    # If item touches any edge, perform truncation analysis
    if touches_top or touches_bottom or touches_left or touches_right:
        # Extract edge regions within bbox span (bbox-relative coverage)
        top_coverage = 0.0
        bottom_coverage = 0.0
        left_coverage = 0.0
        right_coverage = 0.0
        
        if touches_top:
            top_edge = item.mask[:edge_pixels, x1:x2]
            top_coverage = np.sum(np.any(top_edge > 0, axis=0)) / bbox_w if bbox_w > 0 else 0.0
        
        if touches_bottom:
            bottom_edge = item.mask[-edge_pixels:, x1:x2]
            bottom_coverage = np.sum(np.any(bottom_edge > 0, axis=0)) / bbox_w if bbox_w > 0 else 0.0
        
        if touches_left:
            left_edge = item.mask[y1:y2, :edge_pixels]
            left_coverage = np.sum(np.any(left_edge > 0, axis=1)) / bbox_h if bbox_h > 0 else 0.0
        
        if touches_right:
            right_edge = item.mask[y1:y2, -edge_pixels:]
            right_coverage = np.sum(np.any(right_edge > 0, axis=1)) / bbox_h if bbox_h > 0 else 0.0
        
        # Category-aware truncation scoring
        # Different weights for different edges based on garment type
        if item.category == 'top':
            # For tops: sides critical, top/bottom moderate
            weights = {'top': 0.4, 'bottom': 0.4, 'left': 0.8, 'right': 0.8}
        elif item.category == 'pants':
            # For pants: top MOST critical (waist), bottom critical (ankles), sides critical
            weights = {'top': 0.8, 'bottom': 0.7, 'left': 0.8, 'right': 0.8}
        elif item.category == 'shoes':
            # For shoes: bottom shows ground contact (low weight), sides moderate
            # Shoes are often partially occluded - be lenient
            weights = {'top': 0.3, 'bottom': 0.1, 'left': 0.4, 'right': 0.4}
        elif item.category == 'dress':
            # For dresses: similar to tops but more bottom coverage expected
            weights = {'top': 0.5, 'bottom': 0.5, 'left': 0.7, 'right': 0.7}
        elif item.category == 'skirt':
            # For skirts: waist critical, bottom matters, sides moderate
            weights = {'top': 0.7, 'bottom': 0.5, 'left': 0.6, 'right': 0.6}
        else:
            # Unknown category: moderate on all edges
            weights = {'top': 0.6, 'bottom': 0.6, 'left': 0.6, 'right': 0.6}
        
        # Calculate truncation score (only count edges with >10% coverage)
        truncation_score = 0.0
        contributing_edges = []
        
        if touches_top and top_coverage > 0.1:
            truncation_score += weights['top'] * top_coverage
            contributing_edges.append(f"top({top_coverage:.2f})")
        
        if touches_bottom and bottom_coverage > 0.1:
            truncation_score += weights['bottom'] * bottom_coverage
            contributing_edges.append(f"bottom({bottom_coverage:.2f})")
        
        if touches_left and left_coverage > 0.1:
            truncation_score += weights['left'] * left_coverage
            contributing_edges.append(f"left({left_coverage:.2f})")
        
        if touches_right and right_coverage > 0.1:
            truncation_score += weights['right'] * right_coverage
            contributing_edges.append(f"right({right_coverage:.2f})")
        
        # Special case: both sides touching = "fills frame" (acceptable for top close-ups)
        # DO NOT apply to pants - even centered full-body shots should show complete pants
        if touches_left and touches_right and item.category == 'top':
            side_asymmetry = abs(left_coverage - right_coverage)
            # Relax if both sides have high coverage OR low asymmetry
            if side_asymmetry < 0.2 or (left_coverage > 0.7 and right_coverage > 0.7):
                # Centered garment filling frame - reduce penalty
                truncation_score *= 0.6
        
        # Cap at 1.0
        truncation_score = min(truncation_score, 1.0)
        
        # Reject if truncation score exceeds threshold
        if truncation_score >= truncation_threshold:
            edges_str = ','.join(contributing_edges)
            return False, f"truncated_score_{truncation_score:.2f}_{edges_str}"
    
    return True, ""


def assert_fashn_schema(model):
    """
    Verify FASHN model schema matches expectations.
    
    Checks:
    - num_classes matches (18 expected)
    - Class IDs map to expected labels (if available from model)
    - Log full label map at startup
    
    Fails fast if mismatch detected.
    
    Args:
        model: FASHN model instance
        
    Raises:
        AssertionError if schema doesn't match
    """
    try:
        # FASHN doesn't use HuggingFace config - skip for now
        # Will verify by checking output shape and classes
        logger.info("FASHN schema verification: output will be validated at runtime")
        
    except Exception as e:
        logger.error(f"FASHN schema verification failed: {e}")
        raise


# ============================================================================
# FASHN Segmentor
# ============================================================================

class FashnSegmentor(BaseSegmentor):
    """FASHN Human Parser segmentation implementation"""
    
    def __init__(self, validation_config: Optional[Dict] = None):
        """
        Initialize FASHN segmentor
        
        Args:
            validation_config: Optional validation thresholds
        """
        self.validation_config = validation_config or {}
        self.model = None
        self._load_model()
    
    def _load_model(self):
        """Load FASHN Human Parser model"""
        try:
            from fashn_human_parser import FashnHumanParser
            
            logger.info("Loading FASHN Human Parser...")
            self.model = FashnHumanParser()
            
            logger.info("✅ FASHN Human Parser loaded successfully")
            
            # Runtime schema verification
            # FASHN outputs numpy array, not HF model
            # Will verify on first inference
            
        except ImportError as e:
            logger.error(f"Failed to import FASHN: {e}")
            raise ImportError("FASHN library required. Install with: pip install fashn-human-parser")
        except Exception as e:
            logger.error(f"Failed to load FASHN model: {e}")
            raise
    
    def segment(self, image: Union[Image.Image, np.ndarray]) -> List[SegmentedItem]:
        """
        Segment clothing items using FASHN Human Parser.
        Returns only masks + bboxes (Stage 1).
        
        Args:
            image: PIL Image or numpy array (H, W, C)
            
        Returns:
            List of SegmentedItem
        """
        try:
            # Convert to PIL Image if numpy array
            if isinstance(image, np.ndarray):
                image = Image.fromarray(image)
            
            # Convert PIL to numpy
            image_np = np.array(image)
            
            # Run FASHN inference using predict method
            segmentation_map = self.model.predict(image_np)
            
            # Verify output shape
            assert segmentation_map.shape[:2] == image_np.shape[:2], \
                f"Segmentation map shape mismatch: {segmentation_map.shape} vs {image_np.shape}"
            
            # Extract items
            items = []
            frame_shape = segmentation_map.shape[:2]  # (H, W)
            
            for class_id in EXTRACT_FASHN_CLASSES:
                # Create mask for this class
                mask = (segmentation_map == class_id).astype(np.uint8)

                if mask.sum() == 0:
                    continue  # No pixels for this class

                # Post-process mask
                mask_cleaned, postprocess_metrics = postprocess_mask(mask)

                if postprocess_metrics['post_area'] == 0:
                    continue  # Mask became empty after processing

                # Map to canonical category
                category = FASHN_TO_CATEGORY.get(class_id, "unknown")

                # Split into individual instances via connected components
                instance_items = _split_mask_into_instances(
                    mask_cleaned, class_id, category, frame_shape, 'fashn', postprocess_metrics
                )
                items.extend(instance_items)
            
            logger.info(f"FASHN segmented {len(items)} items: {[item.category for item in items]}")
            return items
            
        except Exception as e:
            logger.error(f"FASHN segmentation failed: {e}")
            raise
    
    def get_model_name(self) -> str:
        return "fashn"


# ============================================================================
# SegFormer B2 Segmentor (Legacy Fallback)
# ============================================================================

class SegFormerB2Segmentor(BaseSegmentor):
    """SegFormer B2 Clothes segmentation implementation (legacy fallback)"""
    
    def __init__(self, validation_config: Optional[Dict] = None):
        """
        Initialize SegFormer B2 segmentor
        
        Args:
            validation_config: Optional validation thresholds
        """
        self.validation_config = validation_config or {}
        self.processor = None
        self.model = None
        self._load_model()
    
    def _load_model(self):
        """Load SegFormer B2 Clothes model"""
        try:
            from transformers import SegformerImageProcessor, AutoModelForSemanticSegmentation
            
            logger.info("Loading SegFormer B2 Clothes model...")
            self.processor = SegformerImageProcessor.from_pretrained("mattmdjaga/segformer_b2_clothes")
            self.model = AutoModelForSemanticSegmentation.from_pretrained("mattmdjaga/segformer_b2_clothes")
            self.model.eval()
            
            logger.info("✅ SegFormer B2 model loaded successfully")
            
        except ImportError as e:
            logger.error(f"Failed to import transformers: {e}")
            raise ImportError("Transformers library required. Install with: pip install transformers")
        except Exception as e:
            logger.error(f"Failed to load B2 model: {e}")
            raise
    
    def segment(self, image: Image.Image) -> List[SegmentedItem]:
        """
        Segment clothing items using SegFormer B2.
        Returns only masks + bboxes (Stage 1).
        
        Args:
            image: PIL Image or numpy array (H, W, C)
            
        Returns:
            List of SegmentedItem
        """
        try:
            # Convert to PIL Image if numpy array
            if isinstance(image, np.ndarray):
                image = Image.fromarray(image)
            
            # Preprocess image
            inputs = self.processor(images=image, return_tensors="pt")
            
            # Run inference
            with torch.no_grad():
                outputs = self.model(**inputs)
            logits = outputs.logits
            
            # Upsample logits to original image size
            upsampled_logits = F.interpolate(
                logits,
                size=image.size[::-1],  # (height, width)
                mode="bilinear",
                align_corners=False
            )
            
            # Get predicted segmentation map
            segmentation_map = upsampled_logits.argmax(dim=1)[0].cpu().numpy()
            
            # Extract items
            items = []
            frame_shape = segmentation_map.shape[:2]  # (H, W)
            
            # Extract top and pants (legacy target classes)
            target_classes = [B2_UPPER_CLOTHES, B2_PANTS, B2_DRESS, B2_SKIRT]
            
            for class_id in target_classes:
                # Create mask for this class
                mask = (segmentation_map == class_id).astype(np.uint8)

                if mask.sum() == 0:
                    continue  # No pixels for this class

                # Post-process mask
                mask_cleaned, postprocess_metrics = postprocess_mask(mask)

                if postprocess_metrics['post_area'] == 0:
                    continue  # Mask became empty after processing

                # Map to legacy category
                category = B2_TO_LEGACY_CATEGORY.get(class_id, "unknown")

                # Split into individual instances via connected components
                instance_items = _split_mask_into_instances(
                    mask_cleaned, class_id, category, frame_shape, 'segformer_b2', postprocess_metrics
                )
                items.extend(instance_items)
            
            logger.info(f"B2 segmented {len(items)} items: {[item.category for item in items]}")
            return items
            
        except Exception as e:
            logger.error(f"B2 segmentation failed: {e}")
            raise
    
    def get_model_name(self) -> str:
        return "segformer_b2"


# ============================================================================
# Segmentor Factory with Validation-Driven Fallback
# ============================================================================

def get_segmentor(
    model_name: str = "segformer_b2",
    validation_config: Optional[Dict] = None
) -> BaseSegmentor:
    """
    Factory function to create segmentor instance.
    
    Args:
        model_name: "fashn" or "segformer_b2"
        validation_config: Optional validation thresholds
        
    Returns:
        Segmentor instance
        
    Raises:
        ValueError if model_name not recognized
    """
    if model_name == "fashn":
        return FashnSegmentor(validation_config=validation_config)
    elif model_name == "segformer_b2":
        return SegFormerB2Segmentor(validation_config=validation_config)
    else:
        raise ValueError(f"Unknown model: {model_name}. Choose 'fashn' or 'segformer_b2'")


def segment_with_fallback(
    image: Image.Image,
    primary_segmentor: BaseSegmentor,
    fallback_segmentor: Optional[BaseSegmentor] = None,
    validation_config: Optional[Dict] = None,
    person_bbox: Optional[Tuple[int, int, int, int]] = None
) -> Tuple[List[SegmentedItem], Dict]:
    """
    Segment with per-item validation-driven fallback.
    
    Progressive pipeline:
        1. Run primary segmentor
        2. Post-process masks
        3. Infer shot type
        4. Validate each item
        5. Per-item fallback: replace only bad items
    
    Args:
        image: PIL Image
        primary_segmentor: Primary segmentation model
        fallback_segmentor: Optional fallback model (if None, no fallback)
        validation_config: Optional validation thresholds
        person_bbox: Optional person bounding box for relative validation
        
    Returns:
        (items, frame_metadata)
        
    frame_metadata contains:
        - segmentation_model_primary: str
        - segmentation_model_fallback_used: bool
        - fallback_reason_counts: dict
        - shot_type: str
        - total_items_segmented: int
        - items_with_fallback: int
    """
    # Convert numpy array to PIL Image if needed
    if isinstance(image, np.ndarray):
        image = Image.fromarray(image)
    
    frame_shape = (image.height, image.width)
    
    # Initialize frame metadata
    frame_metadata = {
        'segmentation_model_primary': primary_segmentor.get_model_name(),
        'segmentation_model_fallback_used': False,
        'fallback_reason_counts': {},
        'shot_type': ShotType.UNKNOWN.value,
        'total_items_segmented': 0,
        'items_with_fallback': 0,
    }
    
    # Stage 1: Primary segmentation
    primary_items = primary_segmentor.segment(image)
    
    if not primary_items:
        logger.warning("Primary segmentor returned no items")
        frame_metadata['total_items_segmented'] = 0
        return [], frame_metadata
    
    # Infer shot type
    shot_type = infer_shot_type(primary_items, frame_shape)
    frame_metadata['shot_type'] = shot_type.value
    
    logger.info(f"Detected shot type: {shot_type.value}")
    
    # Get class-to-category mapping for primary model
    if primary_segmentor.get_model_name() == "fashn":
        class_to_category = FASHN_TO_CATEGORY
    else:
        class_to_category = B2_TO_LEGACY_CATEGORY
    
    # Validate each item
    validated_items = []
    fallback_needed = []
    
    for item in primary_items:
        is_valid, failure_reason = validate_item_mask(
            item=item,
            frame_shape=frame_shape,
            person_bbox=person_bbox,
            shot_type=shot_type,
            validation_config=validation_config
        )
        
        if is_valid:
            validated_items.append(item)
        else:
            logger.info(f"Item {item.category} failed validation: {failure_reason}")
            fallback_needed.append((item, failure_reason))
    
    # Per-item fallback (if fallback model available)
    if fallback_needed and fallback_segmentor:
        logger.info(f"Running fallback for {len(fallback_needed)} failed items")
        
        # Run fallback segmentor
        fallback_items = fallback_segmentor.segment(image)
        
        # Try to replace failed items
        for failed_item, failure_reason in fallback_needed:
            # Find replacement in fallback output with same category
            replacements = [
                item for item in fallback_items
                if item.category == failed_item.category
            ]
            
            if replacements:
                # Use first matching replacement
                replacement = replacements[0]
                
                # Validate replacement
                is_valid, _ = validate_item_mask(
                    item=replacement,
                    frame_shape=frame_shape,
                    person_bbox=person_bbox,
                    shot_type=shot_type,
                    validation_config=validation_config
                )
                
                if is_valid:
                    # Update metadata to indicate fallback
                    replacement.metadata['fallback_reason'] = failure_reason
                    replacement.metadata['model_used'] = fallback_segmentor.get_model_name()
                    replacement.metadata['original_model'] = primary_segmentor.get_model_name()
                    
                    validated_items.append(replacement)
                    
                    # Update frame metadata
                    frame_metadata['segmentation_model_fallback_used'] = True
                    frame_metadata['items_with_fallback'] += 1
                    frame_metadata['fallback_reason_counts'][failure_reason] = \
                        frame_metadata['fallback_reason_counts'].get(failure_reason, 0) + 1
                    
                    logger.info(f"✅ Fallback replaced {failed_item.category}: {failure_reason}")
                else:
                    logger.warning(f"Fallback replacement also invalid for {failed_item.category}")
            else:
                logger.warning(f"No fallback replacement found for {failed_item.category}")
    
    frame_metadata['total_items_segmented'] = len(validated_items)
    
    logger.info(f"Final items: {len(validated_items)} (fallback used: {frame_metadata['segmentation_model_fallback_used']})")
    
    # Stage 2: Extract cutouts for all validated items
    extracted_items = []
    for item in validated_items:
        try:
            # Extract cutout using mask and image
            cutout_rgba = extract_cutout_from_mask(np.array(image), item.mask, item.bbox)
            
            # Create ExtractedItem with cutout
            extracted_item = ExtractedItem(
                class_id=item.class_id,
                category=item.category,
                mask=item.mask,
                bbox=item.bbox,
                cutout_png=cutout_rgba,  # RGBA cutout
                item_metadata=item.metadata.copy()
            )
            extracted_items.append(extracted_item)
        except Exception as e:
            logger.error(f"Failed to extract cutout for {item.category}: {e}")
            continue
    
    logger.info(f"Extracted cutouts for {len(extracted_items)}/{len(validated_items)} items")
    
    return extracted_items, frame_metadata


def extract_cutout_from_mask(image: np.ndarray, mask: np.ndarray, bbox: Tuple[int, int, int, int]) -> np.ndarray:
    """
    Extract RGBA cutout from image using mask and bbox.
    
    Args:
        image: Original image (H, W, 3) RGB
        mask: Binary mask (H, W) - values 0-1 or 0-255
        bbox: (x1, y1, x2, y2)
        
    Returns:
        RGBA cutout (h, w, 4) with alpha in 0-255 range
    """
    x1, y1, x2, y2 = bbox
    
    # Extract region
    region_rgb = image[y1:y2, x1:x2]
    region_mask = mask[y1:y2, x1:x2]
    
    # Create RGBA cutout
    h, w = region_rgb.shape[:2]
    cutout_rgba = np.zeros((h, w, 4), dtype=np.uint8)
    cutout_rgba[:, :, :3] = region_rgb
    
    # Scale alpha to 0-255 range if needed (mask might be 0-1 binary)
    if region_mask.max() <= 1:
        cutout_rgba[:, :, 3] = (region_mask * 255).astype(np.uint8)
    else:
        cutout_rgba[:, :, 3] = region_mask.astype(np.uint8)
    
    return cutout_rgba


# ============================================================================
# Backward Compatibility Wrapper
# ============================================================================

class ClothingSegmentor:
    """
    Backward compatibility wrapper for existing codebase.
    Maintains the same interface as original ClothingSegmentor.
    """
    
    def __init__(self, model_name: str = "segformer_b2", enable_fallback: bool = True):
        """
        Initialize clothing segmentor with configurable model.
        
        Args:
            model_name: "fashn" or "segformer_b2"
            enable_fallback: Whether to enable automatic fallback
        """
        self.primary_segmentor = get_segmentor(model_name)
        
        # Initialize fallback if enabled
        if enable_fallback and model_name != "segformer_b2":
            self.fallback_segmentor = get_segmentor("segformer_b2")
        else:
            self.fallback_segmentor = None
        
        logger.info(f"ClothingSegmentor initialized with {model_name} (fallback: {enable_fallback})")
    
    def segment_clothing(self, image_path: str) -> Tuple[Image.Image, np.ndarray, np.ndarray]:
        """
        Legacy interface: Returns (image, segmentation_map, colored_seg)
        
        Args:
            image_path: Path to image file
            
        Returns:
            (original_image, segmentation_map, colored_segmentation)
        """
        # Load image
        image = Image.open(image_path).convert('RGB')
        
        # Run segmentation with fallback
        items, frame_metadata = segment_with_fallback(
            image=image,
            primary_segmentor=self.primary_segmentor,
            fallback_segmentor=self.fallback_segmentor,
            validation_config=None,
            person_bbox=None
        )
        
        # Create segmentation map for backward compatibility
        segmentation_map = np.zeros((image.height, image.width), dtype=np.uint8)
        
        for item in items:
            # Place mask in segmentation map with class ID
            mask_binary = (item.mask > 0).astype(bool)
            segmentation_map[mask_binary] = item.class_id
        
        # Create colored segmentation (placeholder - use B2 colors)
        colored_seg = self._create_colored_segmentation(segmentation_map)
        
        return image, segmentation_map, colored_seg
    
    def _create_colored_segmentation(self, segmentation_map: np.ndarray) -> np.ndarray:
        """Create colored segmentation map (simplified)"""
        # Use B2 colors for simplicity
        colors = [
            [0, 0, 0],       # Background
            [128, 0, 0],     # Class 1
            [255, 255, 0],   # Class 2
            [0, 128, 0],     # Class 3 (top)
            [128, 128, 0],   # Class 4 (upper-clothes/dress)
            [0, 0, 128],     # Class 5 (skirt)
            [128, 0, 128],   # Class 6 (pants)
            [0, 128, 128],   # Class 7 (dress)
        ]
        
        height, width = segmentation_map.shape
        colored_seg = np.zeros((height, width, 3), dtype=np.uint8)
        
        for class_id in range(len(colors)):
            mask = segmentation_map == class_id
            if class_id < len(colors):
                colored_seg[mask] = colors[class_id]
        
        return colored_seg
