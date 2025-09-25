#!/usr/bin/env python3
"""
Mira Clothing Segmentation Module
Integrates SAM (Segment Anything Model) for automatic clothing detection and segmentation
"""

import os
import sys
import cv2
import numpy as np
import torch
import torch.nn.functional as F
from pathlib import Path
import json
from datetime import datetime
from typing import List, Dict, Tuple, Optional
import argparse
import time

try:
    from segment_anything import sam_model_registry, SamAutomaticMaskGenerator
    from ultralytics import YOLO
except ImportError as e:
    print(f"Error: Missing required packages. Please install: {e}")
    print("Run: pip install segment-anything-py ultralytics")
    sys.exit(1)

class ClothingSegmentation:
    """
    Automatic clothing segmentation using SAM and YOLO for fashion analysis
    """
    
    # COCO class IDs for clothing items and accessories
    CLOTHING_CLASS_IDS = {
        # People and accessories
        0: 'person',
        26: 'handbag', 
        27: 'tie',
        31: 'skis',  # Sometimes confused with shoes
        32: 'snowboard',
        
        # Common clothing items that YOLO can detect
        # Note: YOLO doesn't have specific clothing classes, so we'll use SAM for detailed segmentation
    }
    
    # Keywords to identify clothing in potential mask areas
    CLOTHING_KEYWORDS = [
        'shirt', 'pants', 'dress', 'jacket', 'coat', 'sweater', 'blouse',
        'skirt', 'jeans', 'shorts', 'hoodie', 'cardigan', 'blazer',
        'suit', 'uniform', 'top', 'bottom', 'outfit', 'clothing',
        'shoes', 'sneakers', 'boots', 'sandals', 'heels', 'footwear',
        'hat', 'cap', 'scarf', 'gloves', 'belt', 'tie', 'bag', 'handbag'
    ]
    
    def __init__(self, sam_model_type="vit_b", device=None):
        """
        Initialize the clothing segmentation system
        
        Args:
            sam_model_type (str): SAM model type ('vit_b', 'vit_l', 'vit_h')
            device (str): Device to run on ('cuda', 'cpu', or None for auto)
        """
        self.device = device if device else ('cuda' if torch.cuda.is_available() else 'cpu')
        self.sam_model_type = sam_model_type
        self.sam = None
        self.mask_generator = None
        self.yolo_model = None
        
        print(f"🔧 Initializing Mira Clothing Segmentation")
        print(f"   Device: {self.device}")
        print(f"   SAM Model: {sam_model_type}")
        
        self._initialize_models()
    
    def _initialize_models(self):
        """Initialize SAM and YOLO models"""
        try:
            # Initialize YOLO for person detection and general object detection
            print("📦 Loading YOLO model...")
            self.yolo_model = YOLO('yolov8n.pt')
            print("✅ YOLO model loaded successfully")
            
            # Initialize SAM model
            print("📦 Loading SAM model...")
            sam_checkpoint = self._download_sam_model()
            self.sam = sam_model_registry[self.sam_model_type](checkpoint=sam_checkpoint)
            self.sam.to(device=self.device)
            
            # Create automatic mask generator with optimized parameters for clothing
            self.mask_generator = SamAutomaticMaskGenerator(
                model=self.sam,
                points_per_side=32,  # Good balance of detail vs speed
                pred_iou_thresh=0.7,  # High quality masks
                stability_score_thresh=0.8,
                crop_n_layers=1,
                crop_n_points_downscale_factor=2,
                min_mask_region_area=500  # Filter out very small regions
            )
            
            print("✅ SAM model loaded successfully")
            
        except Exception as e:
            print(f"❌ Error initializing models: {e}")
            raise
    
    def _download_sam_model(self):
        """Download SAM model checkpoint if not exists"""
        model_urls = {
            'vit_b': 'https://dl.fbaipublicfiles.com/segment_anything/sam_vit_b_01ec64.pth',
            'vit_l': 'https://dl.fbaipublicfiles.com/segment_anything/sam_vit_l_0b3195.pth',
            'vit_h': 'https://dl.fbaipublicfiles.com/segment_anything/sam_vit_h_4b8939.pth'
        }
        
        model_dir = Path("models")
        model_dir.mkdir(exist_ok=True)
        
        model_filename = f"sam_{self.sam_model_type}.pth"
        model_path = model_dir / model_filename
        
        if not model_path.exists():
            print(f"📥 Downloading SAM model: {self.sam_model_type}")
            import urllib.request
            urllib.request.urlretrieve(model_urls[self.sam_model_type], model_path)
            print(f"✅ Downloaded SAM model to: {model_path}")
        
        return str(model_path)
    
    def detect_person_region(self, image: np.ndarray) -> Optional[Tuple[int, int, int, int]]:
        """
        Detect person in image and return bounding box
        
        Args:
            image: Input image as numpy array
            
        Returns:
            Tuple of (x1, y1, x2, y2) or None if no person detected
        """
        results = self.yolo_model(image, verbose=False)
        
        for result in results:
            boxes = result.boxes
            if boxes is not None:
                for box in boxes:
                    class_id = int(box.cls[0])
                    confidence = float(box.conf[0])
                    
                    # Look for person class (class_id = 0)
                    if class_id == 0 and confidence >= 0.5:
                        x1, y1, x2, y2 = map(int, box.xyxy[0])
                        return (x1, y1, x2, y2)
        
        return None
    
    def generate_clothing_masks(self, image: np.ndarray, person_bbox: Optional[Tuple] = None) -> List[Dict]:
        """
        Generate clothing segmentation masks from image
        
        Args:
            image: Input image as numpy array
            person_bbox: Optional person bounding box to focus segmentation
            
        Returns:
            List of mask dictionaries with clothing information
        """
        print("🎯 Generating clothing masks with SAM...")
        
        # If person bbox provided, crop to focus on person area
        if person_bbox:
            x1, y1, x2, y2 = person_bbox
            # Expand bbox slightly to ensure we don't clip clothing
            h, w = image.shape[:2]
            x1 = max(0, x1 - 20)
            y1 = max(0, y1 - 20)
            x2 = min(w, x2 + 20)
            y2 = min(h, y2 + 20)
            
            cropped_image = image[y1:y2, x1:x2]
            print(f"   Focusing on person region: {x2-x1}x{y2-y1}")
        else:
            cropped_image = image
            x1, y1 = 0, 0
        
        # Generate masks
        start_time = time.time()
        masks = self.mask_generator.generate(cropped_image)
        generation_time = time.time() - start_time
        
        print(f"   Generated {len(masks)} masks in {generation_time:.1f}s")
        
        # Filter and classify masks as potential clothing
        clothing_masks = []
        for i, mask_data in enumerate(masks):
            mask = mask_data['segmentation']
            
            # Calculate mask properties
            mask_area = np.sum(mask)
            bbox = mask_data['bbox']  # [x, y, w, h]
            stability_score = mask_data['stability_score']
            
            # Adjust coordinates if we used cropped image
            if person_bbox:
                bbox = bbox.copy()  # Don't modify the original
                bbox[0] += x1  # Adjust x coordinate
                bbox[1] += y1  # Adjust y coordinate
            
            # STRICT filtering for better quality
            if mask_area < 2500:  # Much larger minimum size
                continue
            if mask_area > 80000:  # Maximum size to avoid background
                continue
            if stability_score < 0.9:  # Higher quality threshold
                continue
            
            # Check aspect ratio to filter out weird shapes
            x, y, w, h = bbox
            aspect_ratio = w / h if h > 0 else 0
            if aspect_ratio < 0.2 or aspect_ratio > 5.0:  # Filter extreme aspect ratios
                continue
            
            # Analyze mask region for clothing characteristics
            clothing_confidence = self._analyze_mask_for_clothing(cropped_image, mask, bbox)
            
            if clothing_confidence > 0.6:  # MUCH stricter threshold
                # Transform mask back to original image coordinates if cropped
                if person_bbox:
                    # Create full-size mask
                    full_mask = np.zeros(image.shape[:2], dtype=bool)
                    full_mask[y1:y2, x1:x2] = mask
                    final_mask = full_mask
                else:
                    final_mask = mask

                clothing_masks.append({
                    'mask': final_mask,
                    'bbox': bbox,  # [x, y, w, h]
                    'area': mask_area,
                    'stability_score': stability_score,
                    'clothing_confidence': clothing_confidence,
                    'predicted_type': self._predict_clothing_type(cropped_image, mask, bbox)
                })
        
        print(f"   Identified {len(clothing_masks)} potential clothing items")
        return clothing_masks
    
    def _analyze_mask_for_clothing(self, image: np.ndarray, mask: np.ndarray, bbox: List) -> float:
        """
        Analyze a mask region to determine if it's likely clothing
        
        Args:
            image: Original image
            mask: Binary mask
            bbox: Bounding box [x, y, w, h]
            
        Returns:
            Confidence score (0-1) that this mask represents clothing
        """
        x, y, w, h = bbox
        
        # Extract mask region
        mask_region = image[mask]
        
        # STRICT clothing heuristics - start with negative score
        confidence = -0.2
        
        # Size heuristics - much stricter size requirements
        mask_size = np.sum(mask)
        if 3000 <= mask_size <= 40000:  # Stricter size range
            confidence += 0.4
        elif mask_size > 40000:  # Penalize very large masks (likely background)
            confidence -= 0.3
        
        # Shape heuristics - stricter aspect ratios
        aspect_ratio = w / h if h > 0 else 0
        if 0.4 <= aspect_ratio <= 2.5:  # More reasonable clothing proportions
            confidence += 0.3
        else:
            confidence -= 0.2  # Penalize weird shapes
        
        # Position heuristics - clothing should be in person area
        image_h, image_w = image.shape[:2]
        center_x, center_y = x + w/2, y + h/2
        
        # Much stricter position requirements
        if 0.3 <= center_x/image_w <= 0.7 and 0.2 <= center_y/image_h <= 0.8:
            confidence += 0.4
        else:
            confidence -= 0.1  # Penalize items outside person area
        
        # Color variance - clothing should have reasonable color variation
        if len(mask_region) > 0:
            color_std = np.std(mask_region, axis=0).mean()
            if 10 < color_std < 60:  # Good color variation
                confidence += 0.2
        
        # Color variation - clothing typically has more uniform colors than background
        if len(mask_region) > 0:
            color_std = np.std(mask_region, axis=0).mean()
            if color_std < 30:  # Relatively uniform color
                confidence += 0.2
        
        return min(confidence, 1.0)
    
    def _predict_clothing_type(self, image: np.ndarray, mask: np.ndarray, bbox: List) -> str:
        """
        Predict the type of clothing item based on mask properties
        
        Args:
            image: Original image
            mask: Binary mask
            bbox: Bounding box [x, y, w, h]
            
        Returns:
            Predicted clothing type
        """
        x, y, w, h = bbox
        
        # Simple heuristics based on position and shape
        aspect_ratio = w / h if h > 0 else 0
        image_h, image_w = image.shape[:2]
        center_y = (y + h/2) / image_h
        
        # Upper body items
        if center_y < 0.6:  
            if aspect_ratio > 1.2:
                return "shirt/top"
            else:
                return "jacket/coat"
        
        # Lower body items  
        elif center_y > 0.6:
            if center_y > 0.85:
                return "shoes/footwear"
            elif aspect_ratio < 0.8:
                return "pants/bottoms"
            else:
                return "skirt/shorts"
        
        # Middle region
        else:
            if aspect_ratio > 1.5:
                return "dress/long_top"
            else:
                return "clothing_item"
    
    def create_clothing_cutouts(self, image: np.ndarray, masks: List[Dict], 
                              output_dir: str, session_id: str, 
                              use_transparency: bool = True) -> List[str]:
        """
        Create individual clothing item cutouts from masks
        
        Args:
            image: Original image
            masks: List of clothing masks
            output_dir: Output directory for cutouts
            session_id: Session identifier
            use_transparency: Whether to use PNG with transparency or white background
            
        Returns:
            List of saved file paths
        """
        print(f"✂️  Creating clothing cutouts...")
        
        # Store cutouts directly in the cutouts directory
        cutout_dir = Path(output_dir) / "cutouts"
        cutout_dir.mkdir(parents=True, exist_ok=True)
        
        saved_files = []
        
        for i, mask_data in enumerate(masks):
            mask = mask_data['mask']
            clothing_type = mask_data['predicted_type']
            confidence = mask_data['clothing_confidence']
            
            try:
                if use_transparency:
                    # Ensure mask is boolean for proper indexing
                    binary_mask = mask.astype(bool)
                    
                    # Create RGBA image with transparency
                    result = np.zeros((image.shape[0], image.shape[1], 4), dtype=np.uint8)
                    
                    # Copy RGB channels - only for masked pixels to preserve colors
                    if len(image.shape) == 3:
                        result[binary_mask, :3] = image[binary_mask]  # Only copy masked pixels
                    else:
                        result[binary_mask, :3] = np.stack([image[binary_mask]]*3, axis=-1)
                    
                    # Set alpha channel - 255 for clothing, 0 for background
                    result[binary_mask, 3] = 255
                    result[~binary_mask, 3] = 0
                    
                    filename = f"{session_id}_clothing_{i+1:02d}_{clothing_type.replace('/', '_')}_conf{confidence:.2f}.png"
                    filepath = cutout_dir / filename
                    
                    # Save as PNG with transparency (OpenCV handles RGBA correctly with IMWRITE_PNG_COMPRESSION)
                    cv2.imwrite(str(filepath), result, [cv2.IMWRITE_PNG_COMPRESSION, 9])
                    
                else:
                    # Create image with white background, preserving colors
                    binary_mask = mask.astype(bool)
                    result = np.full_like(image, 255, dtype=np.uint8)  # White background
                    
                    # Copy only the masked region with original colors
                    if len(image.shape) == 3:
                        result[binary_mask] = image[binary_mask]
                    else:
                        result[binary_mask] = np.stack([image[binary_mask]]*3, axis=-1)
                    
                    filename = f"{session_id}_clothing_{i+1:02d}_{clothing_type.replace('/', '_')}_conf{confidence:.2f}.jpg"
                    filepath = cutout_dir / filename
                    
                    # Save with high quality to preserve colors
                    cv2.imwrite(str(filepath), result, [cv2.IMWRITE_JPEG_QUALITY, 95])
                
                saved_files.append(str(filepath))
                print(f"   ✅ Saved: {filename}")
                
            except Exception as e:
                print(f"   ❌ Error saving cutout {i+1}: {e}")
        
        return saved_files
    
    def create_mask_visualization(self, image: np.ndarray, masks: List[Dict], 
                                 output_path: str) -> str:
        """
        Create visualization showing all detected clothing masks
        
        Args:
            image: Original image
            masks: List of clothing masks
            output_path: Path to save visualization
            
        Returns:
            Path to saved visualization
        """
        print("🎨 Creating mask visualization...")
        
        # Create visualization
        vis_image = image.copy()
        
        # Generate distinct colors for each mask
        colors = [
            (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0),
            (255, 0, 255), (0, 255, 255), (128, 0, 255), (255, 128, 0),
            (128, 255, 0), (0, 128, 255), (255, 0, 128), (128, 128, 128)
        ]
        
        for i, mask_data in enumerate(masks):
            mask = mask_data['mask']
            bbox = mask_data['bbox']
            clothing_type = mask_data['predicted_type']
            confidence = mask_data['clothing_confidence']
            
            # Color for this mask
            color = colors[i % len(colors)]
            
            # Create colored overlay
            colored_mask = np.zeros_like(image)
            colored_mask[mask] = color
            
            # Blend with original image
            vis_image = cv2.addWeighted(vis_image, 0.7, colored_mask, 0.3, 0)
            
            # Add bounding box and label
            x, y, w, h = bbox
            cv2.rectangle(vis_image, (x, y), (x + w, y + h), color, 2)
            
            # Add text label
            label = f"{i+1}: {clothing_type} ({confidence:.2f})"
            cv2.putText(vis_image, label, (x, y - 10), 
                       cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
        
        # Save visualization
        cv2.imwrite(output_path, vis_image)
        print(f"   ✅ Visualization saved: {output_path}")
        
        return output_path
    
    def process_frame(self, image_path: str, output_dir: str, 
                     use_transparency: bool = True, 
                     create_visualization: bool = True) -> Dict:
        """
        Process a single frame for clothing segmentation
        
        Args:
            image_path: Path to input image
            output_dir: Output directory for results
            use_transparency: Whether to use PNG with transparency
            create_visualization: Whether to create mask visualization
            
        Returns:
            Dictionary with processing results
        """
        print(f"\n🖼️  Processing frame: {Path(image_path).name}")
        
        # Load image
        image = cv2.imread(image_path)
        if image is None:
            raise ValueError(f"Could not load image: {image_path}")
        
        # Extract session ID from filename
        filename = Path(image_path).stem
        if "session_" in filename:
            session_parts = filename.split("session_")[1].split("_")[:3]
            session_id = "session_" + "_".join(session_parts)
        else:
            session_id = f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        
        # Detect person region
        print("👤 Detecting person...")
        person_bbox = self.detect_person_region(image)
        if person_bbox:
            print(f"   ✅ Person detected: {person_bbox}")
        else:
            print("   ⚠️  No person detected, processing full image")
        
        # Generate clothing masks
        masks = self.generate_clothing_masks(image, person_bbox)
        
        # Create cutouts
        cutout_files = []
        if masks:
            cutout_files = self.create_clothing_cutouts(
                image, masks, output_dir, session_id, use_transparency
            )
        
        # Create visualization
        visualization_path = None
        if create_visualization and masks:
            vis_filename = f"{session_id}_clothing_masks.jpg"
            visualization_path = str(Path(output_dir) / "visualizations" / vis_filename)
            Path(visualization_path).parent.mkdir(parents=True, exist_ok=True)
            self.create_mask_visualization(image, masks, visualization_path)
        
        # Prepare metadata
        metadata = {
            'session_id': session_id,
            'input_image': image_path,
            'person_detected': person_bbox is not None,
            'person_bbox': [int(x) for x in person_bbox] if person_bbox else None,
            'num_clothing_items': len(masks),
            'clothing_items': [
                {
                    'type': mask['predicted_type'],
                    'confidence': float(mask['clothing_confidence']),
                    'bbox': [int(x) for x in mask['bbox']],
                    'area': int(mask['area'])
                }
                for mask in masks
            ],
            'cutout_files': cutout_files,
            'visualization': visualization_path,
            'processing_timestamp': datetime.now().isoformat()
        }
        
        # Save metadata
        metadata_path = Path(output_dir) / "metadata" / f"{session_id}_clothing_metadata.json"
        metadata_path.parent.mkdir(parents=True, exist_ok=True)
        with open(metadata_path, 'w') as f:
            json.dump(metadata, f, indent=2)
        
        print(f"📊 Results: {len(masks)} clothing items detected")
        print(f"💾 Metadata saved: {metadata_path}")
        
        return metadata

def main():
    """Command line interface for clothing segmentation"""
    parser = argparse.ArgumentParser(description="Mira Clothing Segmentation")
    parser.add_argument("--input", "-i", required=True, help="Input image path or directory")
    parser.add_argument("--output", "-o", default="segmentation_output", help="Output directory")
    parser.add_argument("--sam-model", default="vit_b", choices=['vit_b', 'vit_l', 'vit_h'], 
                       help="SAM model type")
    parser.add_argument("--transparency", action="store_true", default=True,
                       help="Use PNG with transparency (default: True)")
    parser.add_argument("--no-transparency", action="store_true",
                       help="Use JPG with white background")
    parser.add_argument("--no-visualization", action="store_true",
                       help="Skip creating mask visualization")
    parser.add_argument("--device", choices=['cuda', 'cpu'], 
                       help="Device to run on (default: auto-detect)")
    
    args = parser.parse_args()
    
    # Handle transparency argument
    use_transparency = args.transparency and not args.no_transparency
    
    print("🌟 Mira Clothing Segmentation System")
    print("=" * 50)
    
    try:
        # Initialize segmentation system
        segmenter = ClothingSegmentation(
            sam_model_type=args.sam_model,
            device=args.device
        )
        
        # Process input
        input_path = Path(args.input)
        
        if input_path.is_file():
            # Single file
            result = segmenter.process_frame(
                str(input_path), 
                args.output,
                use_transparency=use_transparency,
                create_visualization=not args.no_visualization
            )
            
            print(f"\n✅ Processing completed successfully!")
            print(f"📁 Output directory: {args.output}")
            print(f"👕 Clothing items found: {result['num_clothing_items']}")
            
        elif input_path.is_dir():
            # Directory of images
            image_extensions = {'.jpg', '.jpeg', '.png', '.bmp'}
            image_files = [f for f in input_path.iterdir() 
                          if f.suffix.lower() in image_extensions]
            
            if not image_files:
                print("❌ No image files found in directory")
                return 1
            
            print(f"📂 Processing {len(image_files)} images from directory...")
            
            results = []
            for i, image_file in enumerate(image_files, 1):
                print(f"\n[{i}/{len(image_files)}]", end=" ")
                try:
                    result = segmenter.process_frame(
                        str(image_file),
                        args.output,
                        use_transparency=use_transparency,
                        create_visualization=not args.no_visualization
                    )
                    results.append(result)
                except Exception as e:
                    print(f"❌ Error processing {image_file.name}: {e}")
            
            # Summary
            total_items = sum(r['num_clothing_items'] for r in results)
            print(f"\n✅ Batch processing completed!")
            print(f"📁 Output directory: {args.output}")
            print(f"📸 Images processed: {len(results)}/{len(image_files)}")
            print(f"👕 Total clothing items found: {total_items}")
            
        else:
            print("❌ Input path does not exist")
            return 1
            
        return 0
        
    except Exception as e:
        print(f"❌ Error: {e}")
        return 1

if __name__ == "__main__":
    sys.exit(main())