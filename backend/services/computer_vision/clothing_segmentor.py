"""
Clothing Segmentation Pipeline
1. Uses person cutout from person_segmentation.py
2. Runs SegFormer B2 Clothes model for detailed clothing segmentation
3. Saves and visualizes results

PHASE 2 & 3 IMPROVEMENTS:
- Confidence-weighted visibility scoring
- Item-type-specific thresholds from clothing_taxonomy
- Structured rejection data for analytics
"""

import os
import shutil
import argparse
from pathlib import Path
import torch
import torch.nn.functional as F
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image
import cv2
import logging
from typing import Dict, List, Tuple, Optional
from services.photo_grading.metrics.visibility import check_visibility
from services.photo_grading.metrics.completeness import check_completeness_v2 as check_completeness
from services.photo_grading.config import GradingConfig
from services.clothing_taxonomy import classify_clothing_item

# Get the backend directory path
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent

# Check if transformers is available
try:
    from transformers import SegformerImageProcessor, AutoModelForSemanticSegmentation
    TRANSFORMERS_AVAILABLE = True
except ImportError:
    TRANSFORMERS_AVAILABLE = False
    print("⚠️  Transformers not available. Please install with: pip install transformers")

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class ClothingSegmentor:
    """
    Clothing segmentation using SegFormer B2 Clothes model
    """
    
    # SegFormer B2 Clothes class labels
    CLOTHING_LABELS = {
        0: "Background",
        1: "Hat", 
        2: "Hair",
        3: "Sunglasses",
        4: "Upper-clothes",
        5: "Skirt",
        6: "Pants",
        7: "Dress",
        8: "Belt",
        9: "Left-shoe",
        10: "Right-shoe",
        11: "Face",
        12: "Left-leg",
        13: "Right-leg",
        14: "Left-arm",
        15: "Right-arm",
        16: "Bag",
        17: "Scarf"
    }
    
    # Color map for visualization
    COLORS = [
        [0, 0, 0],       # Background - Black
        [128, 0, 0],     # Hat - Maroon
        [255, 255, 0],   # Hair - Yellow
        [0, 128, 0],     # Sunglasses - Green
        [128, 128, 0],   # Upper-clothes - Olive
        [0, 0, 128],     # Skirt - Navy
        [128, 0, 128],   # Pants - Purple
        [0, 128, 128],   # Dress - Teal
        [128, 128, 128], # Belt - Gray
        [64, 0, 0],      # Left-shoe - Dark Red
        [192, 0, 0],     # Right-shoe - Red
        [64, 128, 0],    # Face - Olive Green
        [192, 128, 0],   # Left-leg - Orange
        [64, 0, 128],    # Right-leg - Dark Purple
        [192, 0, 128],   # Left-arm - Pink
        [64, 128, 128],  # Right-arm - Dark Cyan
        [192, 128, 128], # Bag - Light Gray
        [0, 64, 0]       # Scarf - Dark Green
    ]
    
    def __init__(self):
        """Initialize the clothing segmentor"""
        if not TRANSFORMERS_AVAILABLE:
            raise ImportError("Transformers library is required. Install with: pip install transformers")
        
        self.processor = None
        self.model = None
        self._load_model()
    
    def _load_model(self):
        """Load the SegFormer B2 Clothes model"""
        try:
            logger.info("Loading SegFormer B2 Clothes model...")
            self.processor = SegformerImageProcessor.from_pretrained("mattmdjaga/segformer_b2_clothes")
            self.model = AutoModelForSemanticSegmentation.from_pretrained("mattmdjaga/segformer_b2_clothes")
            
            # Set to evaluation mode
            self.model.eval()
            
            logger.info("✅ Model loaded successfully")
            
        except Exception as e:
            logger.error(f"Failed to load model: {e}")
            raise
    
    def segment_clothing(self, image_path: str):
        """
        Perform clothing segmentation on an image
        
        Args:
            image_path: Path to the input image
            
        Returns:
            tuple: (original_image, segmentation_map, colored_segmentation)
        """
        try:
            # Load and validate image
            image_path = Path(image_path)
            if not image_path.exists():
                raise FileNotFoundError(f"Image not found: {image_path}")
            
            # Load image
            image = Image.open(image_path).convert('RGB')
            logger.info(f"Processing image: {image_path.name} (size: {image.size})")
            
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
            pred_seg = upsampled_logits.argmax(dim=1)[0].cpu().numpy()
            
            # Create colored segmentation map
            colored_seg = self._create_colored_segmentation(pred_seg)
            
            logger.info("✅ Segmentation completed successfully")
            return image, pred_seg, colored_seg
            
        except Exception as e:
            logger.error(f"Segmentation failed: {e}")
            raise
    
    def _create_colored_segmentation(self, segmentation_map):
        """Create a colored segmentation map"""
        height, width = segmentation_map.shape
        colored_seg = np.zeros((height, width, 3), dtype=np.uint8)
        
        for class_id, color in enumerate(self.COLORS):
            if class_id < len(self.CLOTHING_LABELS):
                mask = segmentation_map == class_id
                colored_seg[mask] = color
        
        return colored_seg
    
    def analyze_clothing(self, segmentation_map):
        """
        Analyze the segmentation map and return clothing statistics
        
        Args:
            segmentation_map: numpy array of segmentation results
            
        Returns:
            dict: Analysis results
        """
        unique_classes, counts = np.unique(segmentation_map, return_counts=True)
        total_pixels = segmentation_map.size
        
        results = {
            'detected_items': [],
            'total_pixels': total_pixels,
            'clothing_coverage': {}
        }
        
        for class_id, count in zip(unique_classes, counts):
            if class_id in self.CLOTHING_LABELS:
                label = self.CLOTHING_LABELS[class_id]
                percentage = (count / total_pixels) * 100
                
                if class_id > 0:  # Ignore background
                    results['detected_items'].append({
                        'class_id': int(class_id),
                        'label': label,
                        'pixel_count': int(count),
                        'percentage': round(percentage, 2)
                    })
                
                results['clothing_coverage'][label] = {
                    'pixel_count': int(count),
                    'percentage': round(percentage, 2)
                }
        
        # Sort by percentage (descending)
        results['detected_items'].sort(key=lambda x: x['percentage'], reverse=True)
        
        return results
    
    def save_results(self, original_image, segmentation_map, colored_segmentation, 
                    output_dir: str, base_name: str = "clothing_segmentation"):
        """
        Save segmentation results
        
        Args:
            original_image: PIL Image
            segmentation_map: numpy array of segmentation IDs
            colored_segmentation: numpy array of colored segmentation
            output_dir: Output directory path
            base_name: Base name for output files
        """
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        
        # Save original
        original_path = output_dir / f"{base_name}_original.jpg"
        original_image.save(original_path)
        
        # Save segmentation map
        seg_map_path = output_dir / f"{base_name}_segmentation_map.png"
        plt.figure(figsize=(10, 10))
        plt.imshow(segmentation_map, cmap='tab20')
        plt.axis('off')
        plt.title('Clothing Segmentation Map')
        plt.colorbar(label='Class ID')
        plt.savefig(seg_map_path, bbox_inches='tight', dpi=150)
        plt.close()
        
        # Save colored segmentation
        colored_path = output_dir / f"{base_name}_colored_segmentation.jpg"
        colored_image = Image.fromarray(colored_segmentation)
        colored_image.save(colored_path)
        
        # Create overlay
        overlay_path = output_dir / f"{base_name}_overlay.jpg"
        self._create_overlay(original_image, colored_segmentation, overlay_path)
        
        # Create side-by-side comparison
        comparison_path = output_dir / f"{base_name}_comparison.jpg"
        self._create_comparison(original_image, colored_segmentation, comparison_path)
        
        saved_files = [original_path, seg_map_path, colored_path, overlay_path, comparison_path]
        logger.info(f"✅ Saved {len(saved_files)} result files to {output_dir}")
        
        return saved_files
    
    def _create_overlay(self, original_image, colored_segmentation, output_path, alpha=0.6):
        """Create an overlay of original image and segmentation"""
        # Convert PIL to numpy
        original_np = np.array(original_image)
        
        # Create overlay
        overlay = cv2.addWeighted(original_np, 1-alpha, colored_segmentation, alpha, 0)
        overlay_image = Image.fromarray(overlay)
        overlay_image.save(output_path)
    
    def _create_comparison(self, original_image, colored_segmentation, output_path):
        """Create side-by-side comparison"""
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16, 8))
        
        # Original image
        ax1.imshow(original_image)
        ax1.set_title('Original Image', fontsize=14)
        ax1.axis('off')
        
        # Colored segmentation
        ax2.imshow(colored_segmentation)
        ax2.set_title('Clothing Segmentation', fontsize=14)
        ax2.axis('off')
        
        plt.tight_layout()
        plt.savefig(output_path, bbox_inches='tight', dpi=150)
        plt.close()
    
    # ============================================================================
    # PHASE 2 & 3: Confidence-Weighted Visibility & Item-Specific Thresholds
    # ============================================================================
    
    def _calculate_weighted_visibility(
        self, 
        raw_coverage: float, 
        detection_confidence: float
    ) -> float:
        """
        PHASE 2: Calculate confidence-weighted visibility score.
        
        High-confidence detections can pass with lower coverage.
        Low-confidence detections need higher coverage to pass.
        
        Args:
            raw_coverage: Raw coverage as fraction of frame (0.0-1.0)
            detection_confidence: Detection confidence (0.0-1.0)
            
        Returns:
            Weighted score (coverage * confidence^power)
        """
        power = GradingConfig.CONFIDENCE_WEIGHT_POWER
        weighted_score = raw_coverage * (detection_confidence ** power)
        return weighted_score
    
    def _get_item_threshold(
        self, 
        category: str, 
        subcategory: Optional[str] = None,
        item_type: Optional[str] = None,
        formality: int = 5
    ) -> float:
        """
        PHASE 3: Get item-type-specific visibility threshold.
        
        Args:
            category: Top-level category (e.g., 'upper_clothes', 'pants')
            subcategory: Subcategory (e.g., 'shorts', 'tees')
            item_type: Specific type for classification (e.g., 't-shirt', 'jeans')
            formality: Formality score 1-10 (helps with edge cases)
            
        Returns:
            Visibility threshold as fraction (e.g., 0.03 for shorts)
        """
        thresholds = GradingConfig.VISIBILITY_THRESHOLDS
        
        # If subcategory provided, look up hierarchically
        if subcategory and category in thresholds:
            if isinstance(thresholds[category], dict):
                threshold = thresholds[category].get(subcategory)
                if threshold:
                    return threshold
        
        # If item_type provided, classify to get subcategory
        if item_type and not subcategory:
            category_classified, subcategory_classified = classify_clothing_item(item_type, formality)
            if category_classified in thresholds and isinstance(thresholds[category_classified], dict):
                threshold = thresholds[category_classified].get(subcategory_classified)
                if threshold:
                    return threshold
        
        # Fall back to category-level threshold (for accessories, bags)
        if category in thresholds and not isinstance(thresholds[category], dict):
            return thresholds[category]
        
        # Ultimate fallback: use general segmentation minimum
        return GradingConfig.VISIBILITY_MIN_SEGMENTATION
    
    def _create_rejection_metadata(
        self,
        class_id: int,
        label: str,
        raw_coverage: float,
        detection_confidence: float,
        weighted_score: float,
        threshold_used: float,
        rejection_reason: str,
        category: Optional[str] = None,
        subcategory: Optional[str] = None,
        item_type: Optional[str] = None,
        completeness_data: Optional[Dict] = None
    ) -> Dict:
        """
        PHASE 2: Create structured rejection metadata.
        
        Returns machine-readable data on why item was rejected.
        Used for analytics, A/B testing, and user feedback.
        
        Args:
            class_id: SegFormer class ID
            label: Human-readable label
            raw_coverage: Raw coverage fraction
            detection_confidence: Detection confidence score
            weighted_score: Confidence-weighted score
            threshold_used: Threshold that was applied
            rejection_reason: Why item was rejected
            category: Category (if known)
            subcategory: Subcategory (if known)
            item_type: Specific type (if known)
            completeness_data: Completeness check result
            
        Returns:
            Structured rejection data dict
        """
        rejection = {
            "segformer_class_id": class_id,
            "segformer_label": label,
            "rejection_reason": rejection_reason,
            "metrics": {
                "raw_coverage": round(raw_coverage, 4),
                "detection_confidence": round(detection_confidence, 3),
                "weighted_score": round(weighted_score, 4),
                "threshold_used": round(threshold_used, 4),
                "threshold_difference": round(threshold_used - weighted_score, 4)
            },
            "classification": {
                "category": category,
                "subcategory": subcategory,
                "item_type": item_type
            }
        }
        
        # Add completeness data if available
        if completeness_data:
            rejection["completeness"] = {
                "truncation_score": completeness_data.get('raw_value', {}).get('truncation_score'),
                "contributing_edges": completeness_data.get('raw_value', {}).get('contributing_edges', []),
                "feedback": completeness_data.get('feedback')
            }
        
        # Generate recommendations
        recommendations = []
        if rejection_reason == "visibility_below_threshold":
            coverage_deficit = (threshold_used - weighted_score) / threshold_used * 100
            if coverage_deficit > 50:
                recommendations.append("Move much closer to item or zoom in significantly")
            elif coverage_deficit > 20:
                recommendations.append("Move closer to item or zoom in")
            else:
                recommendations.append("Slight adjustment needed - move slightly closer")
            
            # If close to threshold, mention confidence
            if raw_coverage * 0.95 >= threshold_used:
                recommendations.append("Retake with better lighting/focus for higher confidence")
        
        elif rejection_reason == "completeness_failed":
            edges = completeness_data.get('raw_value', {}).get('contributing_edges', [])
            if edges:
                recommendations.append(f"Item cut off at edges: {', '.join(edges)}")
                recommendations.append("Step back or adjust frame to capture full item")
        
        rejection["recommendations"] = recommendations
        
        # Could have passed if...
        could_pass_conditions = []
        if rejection_reason == "visibility_below_threshold":
            # Calculate what threshold would have passed
            safe_threshold = weighted_score * 0.95
            if safe_threshold < GradingConfig.VISIBILITY_ABSOLUTE_MIN:
                could_pass_conditions.append(f"increase coverage to {GradingConfig.VISIBILITY_ABSOLUTE_MIN:.1%}")
            else:
                could_pass_conditions.append(f"lower threshold to {safe_threshold:.1%}")
            
            # Or increase confidence
            required_confidence = (threshold_used / raw_coverage) if raw_coverage > 0 else 1.0
            if required_confidence <= 1.0:
                could_pass_conditions.append(f"improve detection confidence to {required_confidence:.1%}")
        
        rejection["could_have_passed_if"] = could_pass_conditions
        
        return rejection
    
    def _refine_mask(self, mask: np.ndarray) -> np.ndarray:
        """
        Refine segmentation mask with morphology cleaning, dilation, and edge feathering
        
        Args:
            mask: Binary mask (boolean or uint8)
            
        Returns:
            Refined mask with clean edges and expanded boundaries
        """
        # Ensure mask is uint8
        if mask.dtype == bool:
            mask = mask.astype(np.uint8) * 255
        
        # Step 1: Morphology Cleaning (~10ms)
        # Close small holes and remove noise
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        
        # Close operation: fills small holes in clothing
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
        
        # Open operation: removes small noise
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
        
        # Step 2: Mask Dilation (~3ms)
        # Expand mask boundaries to ensure we capture all edge pixels
        dilation_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        mask = cv2.dilate(mask, dilation_kernel, iterations=2)
        
        # Step 3: Edge Feathering (~5ms)
        # Minimal edge smoothing for anti-aliasing only
        mask_float = mask.astype(np.float32) / 255.0
        mask_blurred = cv2.GaussianBlur(mask_float, (3, 3), 0.5)
        mask_refined = (mask_blurred * 255).astype(np.uint8)
        
        return mask_refined
    
    def extract_clothing_items(
        self, 
        original_image, 
        segmentation_map, 
        output_dir: str,
        semantic_data: Optional[Dict] = None
    ) -> Dict:
        """
        PHASE 2 & 3: Extract clothing items with confidence-weighting and structured rejections.
        
        Args:
            original_image: PIL Image
            segmentation_map: numpy array of segmentation results
            output_dir: Output directory for clothing items
            semantic_data: Optional AI-classified semantic data for item-specific thresholds
            
        Returns:
            dict: {
                'extracted_items': [{'backend': path, 'display': path}],
                'rejected_items': [rejection_metadata]
            }
        """
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        
        original_np = np.array(original_image)
        extracted_items = []
        rejected_items = []
        
        # Get unique clothing classes (exclude background)
        unique_classes = np.unique(segmentation_map)
        clothing_classes = [cls for cls in unique_classes if cls > 0 and cls in self.CLOTHING_LABELS]
        
        # Debug: Show ALL detected classes (PHASE 2: don't filter anymore)
        detected_labels = [f"{cls}:{self.CLOTHING_LABELS.get(cls, 'unknown')}" for cls in clothing_classes]
        logger.info(f"   🔍 All detected classes: {detected_labels}")
        
        # PHASE 2 CHANGE: Process ALL clothing classes, not just upper-clothes and pants
        # Previously filtered to target_classes = [4, 6]
        # Now extract shoes, accessories, bags, dresses, etc.
        logger.info(f"   🎯 Processing all {len(clothing_classes)} detected items")
        
        for class_id in clothing_classes:
            label = self.CLOTHING_LABELS[class_id]
            
            # Create mask for this clothing item
            mask = (segmentation_map == class_id).astype(np.uint8) * 255
            
            # Calculate raw coverage
            total_pixels = original_np.shape[0] * original_np.shape[1]
            garment_pixels = np.sum(mask > 0)
            raw_coverage = garment_pixels / total_pixels
            
            # Use mock detection confidence (SegFormer doesn't provide per-class confidence)
            # In practice, you'd get this from the model's logits
            # For now, use high confidence since SegFormer is reliable
            detection_confidence = 0.85
            
            # PHASE 2: Calculate confidence-weighted visibility score
            weighted_score = self._calculate_weighted_visibility(raw_coverage, detection_confidence)
            
            # Map SegFormer class to category for threshold lookup
            category_map = {
                4: 'upper_clothes',  # Upper-clothes
                6: 'pants',          # Pants
                5: 'skirts',         # Skirt
                7: 'dresses',        # Dress
                9: 'shoes',          # Left-shoe (treat both as shoes)
                10: 'shoes',         # Right-shoe
                16: 'bags',          # Bag
                1: 'accessories',    # Hat
                8: 'accessories',    # Belt
                17: 'accessories'    # Scarf
            }
            category = category_map.get(class_id, 'upper_clothes')
            
            # PHASE 3: Get item-type-specific threshold
            # Try to use semantic data if available
            subcategory = None
            item_type = None
            if semantic_data:
                item_type = semantic_data.get('type') or semantic_data.get('base_type')
                formality = semantic_data.get('formality', 5)
                
                # Classify to get subcategory
                if item_type:
                    category_classified, subcategory = classify_clothing_item(item_type, formality)
                    # Use classified category if more specific
                    if category_classified != category and category == 'upper_clothes':
                        category = category_classified
            
            # Get threshold for this item type
            threshold = self._get_item_threshold(
                category=category,
                subcategory=subcategory,
                item_type=item_type,
                formality=semantic_data.get('formality', 5) if semantic_data else 5
            )
            
            logger.info(f"   📐 {label}: coverage={raw_coverage:.2%}, confidence={detection_confidence:.2%}, "
                       f"weighted={weighted_score:.2%}, threshold={threshold:.2%} ({category}/{subcategory or 'default'})")
            
            # PHASE 2: Check weighted visibility score against threshold
            if weighted_score < threshold:
                # PHASE 2: Create structured rejection metadata
                rejection = self._create_rejection_metadata(
                    class_id=class_id,
                    label=label,
                    raw_coverage=raw_coverage,
                    detection_confidence=detection_confidence,
                    weighted_score=weighted_score,
                    threshold_used=threshold,
                    rejection_reason="visibility_below_threshold",
                    category=category,
                    subcategory=subcategory,
                    item_type=item_type
                )
                rejected_items.append(rejection)
                logger.info(f"   ⚠️  {label} REJECTED - weighted score {weighted_score:.2%} < threshold {threshold:.2%}")
                continue
            
            logger.info(f"   ✅ {label} PASSED visibility check (weighted: {weighted_score:.2%})")
            
            # Check completeness (cut-off detection)
            completeness_result = check_completeness(
                mask, 
                original_np.shape[:2], 
                category=category
            )
            
            if not completeness_result["pass"]:
                # PHASE 2: Create structured rejection with completeness data
                edge_analysis = completeness_result.get('raw_value', {})
                truncation_score = edge_analysis.get('truncation_score', 0)
                contributing = edge_analysis.get('contributing_edges', [])
                
                rejection = self._create_rejection_metadata(
                    class_id=class_id,
                    label=label,
                    raw_coverage=raw_coverage,
                    detection_confidence=detection_confidence,
                    weighted_score=weighted_score,
                    threshold_used=threshold,
                    rejection_reason="completeness_failed",
                    category=category,
                    subcategory=subcategory,
                    item_type=item_type,
                    completeness_data=completeness_result
                )
                rejected_items.append(rejection)
                logger.info(f"   ⚠️  {label} REJECTED - truncation: {truncation_score:.3f} (edges: {', '.join(contributing)})")
                continue
            
            logger.info(f"   ✅ {label} PASSED completeness check")
            
            # Check if the item has significant pixels
            if garment_pixels < 100:
                logger.info(f"   ⚠️  {label} SKIPPED - too few pixels ({garment_pixels})")
                continue
            
            # Extract the item
            mask_refined = self._refine_mask(mask)
            
            # Find bounding box to crop
            mask_coords = np.where(mask_refined > 0)
            if len(mask_coords[0]) == 0:
                continue
            
            y_min, y_max = mask_coords[0].min(), mask_coords[0].max()
            x_min, x_max = mask_coords[1].min(), mask_coords[1].max()
            
            # Add small padding
            padding = 10
            y_min = max(0, y_min - padding)
            y_max = min(original_np.shape[0], y_max + padding)
            x_min = max(0, x_min - padding)
            x_max = min(original_np.shape[1], x_max + padding)
            
            # Crop both image and mask
            cropped_item = original_np[y_min:y_max, x_min:x_max]
            cropped_mask = mask_refined[y_min:y_max, x_min:x_max]
            
            # Create RGBA image with alpha channel from mask
            h, w = cropped_item.shape[:2]
            cropped_rgba = np.zeros((h, w, 4), dtype=np.uint8)
            cropped_rgba[:, :, :3] = cropped_item  # Copy RGB
            cropped_rgba[:, :, 3] = cropped_mask    # Set alpha from mask
            
            # Save backend image (transparent PNG for processing)
            backend_path = output_dir / f"clothing_item_{class_id:02d}_{label.lower().replace('-', '_')}.png"
            item_image = Image.fromarray(cropped_rgba, mode='RGBA')
            item_image.save(backend_path, format='PNG')
            
            # Create display image (natural depth-of-field effect for frontend)
            mask_float = cropped_mask.astype(float) / 255.0
            mask_smooth = cv2.GaussianBlur(mask_float, (3, 3), 0.5)
            
            # Create distance-based blur for bokeh effect
            binary_mask = (mask_float > 0.5).astype(np.uint8)
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
            
            distance_field = np.zeros_like(mask_float)
            dilated = binary_mask.copy()
            for i in range(1, 20):
                dilated = cv2.dilate(dilated, kernel, iterations=1)
                distance_field = np.where((dilated > 0) & (distance_field == 0) & (binary_mask == 0), 
                                           i / 20.0, distance_field)
            
            distance_field = cv2.GaussianBlur(distance_field, (5, 5), 1)
            
            # Apply subtle variable blur
            light_blur = cv2.GaussianBlur(cropped_item, (3, 3), 0.5)
            medium_blur = cv2.GaussianBlur(cropped_item, (5, 5), 1.0)
            
            blur_3ch = np.stack([distance_field] * 3, axis=-1)
            blurred_bg = (light_blur * (1 - blur_3ch) + medium_blur * blur_3ch).astype(np.uint8)
            
            mask_3ch = np.stack([mask_smooth] * 3, axis=-1)
            display_item = (cropped_item * mask_3ch + blurred_bg * (1 - mask_3ch)).astype(np.uint8)
            
            display_path = output_dir / f"clothing_item_{class_id:02d}_{label.lower().replace('-', '_')}_display.jpg"
            Image.fromarray(display_item, mode='RGB').save(display_path, format='JPEG', quality=99, optimize=True, subsampling=0)
            
            extracted_items.append({
                'backend': backend_path, 
                'display': display_path,
                'class_id': class_id,
                'label': label,
                'category': category,
                'subcategory': subcategory,
                'coverage': raw_coverage,
                'weighted_score': weighted_score
            })
            logger.info(f"   💾 EXTRACTED {label}: {backend_path.name}")
        
        logger.info(f"✅ Extracted {len(extracted_items)} items, rejected {len(rejected_items)} items")
        
        # PHASE 2: Return both extracted and rejected items
        return {
            'extracted_items': extracted_items,
            'rejected_items': rejected_items
        }

def cleanup_previous_results():
    """Clean up previous segmentation results"""
    cleanup_dirs = [
        BACKEND_DIR / "clothing_segmentation_results",
        BACKEND_DIR / "demo_segmentation_results"
    ]
    
    print("🧹 Cleaning up previous results...")
    
    for dir_path in cleanup_dirs:
        if Path(dir_path).exists():
            try:
                # Remove all files in the directory
                for item in Path(dir_path).rglob('*'):
                    if item.is_file():
                        item.unlink()
                        
                # Remove empty subdirectories
                for item in Path(dir_path).rglob('*'):
                    if item.is_dir() and not any(item.iterdir()):
                        item.rmdir()
                        
                print(f"   ✅ Cleaned: {dir_path}")
                
            except Exception as e:
                print(f"   ⚠️  Warning: Could not clean {dir_path}: {e}")
        else:
            print(f"   📁 Directory doesn't exist: {dir_path}")
    
    print("✨ Cleanup completed!")

def main():
    """Main function with command-line argument support"""
    parser = argparse.ArgumentParser(description="Clothing segmentation using SegFormer B2")
    parser.add_argument("--input", "-i", 
                       default=None,
                       help="Path to person cutout image")
    parser.add_argument("--output", "-o",
                       default=str(BACKEND_DIR / "clothing_segmentation_results"),
                       help="Output directory for results")
    
    args = parser.parse_args()
    
    # Use command-line arguments
    person_cutout_path = args.input
    output_dir = args.output
    
    print("🚀 Starting Clothing Segmentation Pipeline")
    print(f"📸 Input image: {person_cutout_path}")
    print(f"📁 Output directory: {output_dir}")
    
    try:
        # Check if input image exists
        if not Path(person_cutout_path).exists():
            print(f"❌ Input image not found: {person_cutout_path}")
            print("💡 Run person_segmentation.py first to generate the person cutout")
            return
        
        # Initialize clothing segmentor
        print("\n🔧 Initializing SegFormer B2 Clothes model...")
        segmentor = ClothingSegmentor()
        
        # Perform clothing segmentation
        print("\n👕 Running clothing segmentation...")
        original_image, segmentation_map, colored_segmentation = segmentor.segment_clothing(person_cutout_path)
        
        # Analyze results
        print("\n📊 Analyzing clothing items...")
        analysis = segmentor.analyze_clothing(segmentation_map)
        
        print(f"\n✅ Found {len(analysis['detected_items'])} clothing items:")
        for item in analysis['detected_items'][:10]:  # Show top 10
            print(f"   - {item['label']}: {item['percentage']:.1f}% ({item['pixel_count']} pixels)")
        
        # Save results (skip the visualization files - we don't need them)
        print(f"\n💾 Skipping visualization files (not needed)...")
        # saved_files = segmentor.save_results(
        #     original_image, 
        #     segmentation_map, 
        #     colored_segmentation,
        #     output_dir,
        #     "detectron_frame_clothing"
        # )
        
        # Extract individual clothing items (only upper clothes and pants)
        print("\n✂️  Extracting individual clothing items (upper clothes & pants only)...")
        clothing_items_dir = Path(output_dir) / "individual_items"
        clothing_items = segmentor.extract_clothing_items(
            original_image,
            segmentation_map, 
            clothing_items_dir
        )
        
        print(f"\n🎉 Pipeline completed successfully!")
        print(f"📁 Results saved in: {output_dir}")
        print(f"🗂️  Individual items in: {clothing_items_dir}")
        print(f"📈 Total clothing items generated: {len(clothing_items)} (upper clothes & pants only)")
        
    except ImportError as e:
        print(f"❌ Import error: {e}")
        print("💡 Install required packages: pip install transformers torch matplotlib")
    except Exception as e:
        logger.error(f"Pipeline failed: {e}")
        print(f"❌ Error: {e}")

if __name__ == "__main__":
    main()