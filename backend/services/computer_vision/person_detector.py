"""
Person Segmentation using Detectron2 COCO model
Simple person detection and segmentation
"""

import cv2
import torch
import numpy as np
from typing import List, Dict
import logging
import shutil
import argparse
from pathlib import Path

# Get the backend directory path
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent

# Detectron2 imports
from detectron2.engine import DefaultPredictor
from detectron2.config import get_cfg
from detectron2.utils.visualizer import Visualizer, ColorMode
from detectron2.data import MetadataCatalog
from detectron2 import model_zoo

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class PersonSegmentor:
    """
    Simple person segmentation using COCO pretrained model
    """
    
    # COCO person class for demonstration
    PERSON_CLASS_ID = 0
    
    def __init__(self, confidence_threshold: float = 0.7):
        """
        Initialize the person segmentor with COCO pretrained model
        
        Args:
            confidence_threshold: Minimum confidence score for detections
        """
        self.confidence_threshold = confidence_threshold
        self.predictor = None
        
        self._setup_model()
        
    def _setup_model(self):
        """Setup the Detectron2 model with COCO pretrained weights"""
        try:
            cfg = get_cfg()
            # Use a working COCO model for demonstration
            cfg.merge_from_file(model_zoo.get_config_file("COCO-InstanceSegmentation/mask_rcnn_R_50_FPN_3x.yaml"))
            cfg.MODEL.WEIGHTS = model_zoo.get_checkpoint_url("COCO-InstanceSegmentation/mask_rcnn_R_50_FPN_3x.yaml")
            cfg.MODEL.ROI_HEADS.SCORE_THRESH_TEST = self.confidence_threshold
            cfg.MODEL.DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
            
            self.predictor = DefaultPredictor(cfg)
            logger.info(f"Model loaded successfully on device: {cfg.MODEL.DEVICE}")
            
        except Exception as e:
            logger.error(f"Failed to setup model: {str(e)}")
            raise
    
    def segment_image(self, image_path: str) -> Dict:
        """
        Perform person segmentation on an input image
        
        Args:
            image_path: Path to the input image
            
        Returns:
            Dict containing segmentation results
        """
        image_path = Path(image_path)
        if not image_path.exists():
            raise FileNotFoundError(f"Input image not found: {image_path}")
            
        try:
            # Load image
            image = cv2.imread(str(image_path))
            if image is None:
                raise ValueError(f"Could not load image: {image_path}")
                
            # Run inference
            outputs = self.predictor(image)
            
            # Extract results
            instances = outputs["instances"].to("cpu")
            
            # Filter for person class only
            if len(instances) > 0:
                person_mask = instances.pred_classes == self.PERSON_CLASS_ID
                instances = instances[person_mask]
                
                # Select the best person(s) based on size and position
                instances = self._select_best_persons(instances, image.shape)
            
            results = {
                "image_path": str(image_path),
                "image_shape": image.shape,
                "num_detections": len(instances),
                "boxes": instances.pred_boxes.tensor.numpy() if len(instances) > 0 else [],
                "masks": instances.pred_masks.numpy() if len(instances) > 0 else [],
                "classes": instances.pred_classes.numpy() if len(instances) > 0 else [],
                "scores": instances.scores.numpy() if len(instances) > 0 else [],
                "class_names": ["person"] * len(instances) if len(instances) > 0 else []
            }
            
            logger.info(f"Segmentation completed: {results['num_detections']} persons detected")
            return results
            
        except Exception as e:
            logger.error(f"Segmentation failed: {str(e)}")
            raise
    
    def segment_array(self, image: np.ndarray) -> Dict:
        """
        Perform person segmentation on a numpy array image.
        This is the same as segment_image but accepts arrays directly.
        
        Args:
            image: Input image as numpy array (BGR format from cv2)
            
        Returns:
            Dict containing segmentation results
        """
        try:
            if image is None:
                raise ValueError("Input image is None")
                
            # Run inference directly on the array
            outputs = self.predictor(image)
            
            # Extract results
            instances = outputs["instances"].to("cpu")
            
            # Filter for person class only
            if len(instances) > 0:
                person_mask = instances.pred_classes == self.PERSON_CLASS_ID
                instances = instances[person_mask]
                
                # Select the best person(s) based on size and position
                instances = self._select_best_persons(instances, image.shape)
            
            results = {
                "image_shape": image.shape,
                "num_detections": len(instances),
                "boxes": instances.pred_boxes.tensor.numpy() if len(instances) > 0 else [],
                "masks": instances.pred_masks.numpy() if len(instances) > 0 else [],
                "classes": instances.pred_classes.numpy() if len(instances) > 0 else [],
                "scores": instances.scores.numpy() if len(instances) > 0 else [],
                "class_names": ["person"] * len(instances) if len(instances) > 0 else []
            }
            
            logger.info(f"Array segmentation completed: {results['num_detections']} persons detected")
            return results
            
        except Exception as e:
            logger.error(f"Array segmentation failed: {str(e)}")
            raise
    
    def _select_best_persons(self, instances, image_shape):
        """
        Select the largest or most central person(s) from detected instances
        
        Args:
            instances: Detectron2 instances object with person detections
            image_shape: Shape of the input image (H, W, C)
            
        Returns:
            Filtered instances object with selected person(s)
        """
        if len(instances) == 0:
            return instances
        
        if len(instances) == 1:
            return instances
            
        # Calculate metrics for each person
        boxes = instances.pred_boxes.tensor.numpy()
        scores = instances.scores.numpy()
        masks = instances.pred_masks.numpy()
        
        person_metrics = []
        image_center_x, image_center_y = image_shape[1] // 2, image_shape[0] // 2
        
        for i, (box, score, mask) in enumerate(zip(boxes, scores, masks)):
            x1, y1, x2, y2 = box
            
            # Calculate area (size metric)
            area = (x2 - x1) * (y2 - y1)
            mask_area = np.sum(mask)  # More accurate area from mask
            
            # Calculate centrality (distance from image center)
            person_center_x = (x1 + x2) / 2
            person_center_y = (y1 + y2) / 2
            distance_from_center = np.sqrt(
                (person_center_x - image_center_x) ** 2 + 
                (person_center_y - image_center_y) ** 2
            )
            
            # Normalize distance by image diagonal
            image_diagonal = np.sqrt(image_shape[0] ** 2 + image_shape[1] ** 2)
            normalized_distance = distance_from_center / image_diagonal
            
            # Calculate composite score
            # Higher area = better, lower distance = better, higher confidence = better
            area_score = mask_area / (image_shape[0] * image_shape[1])  # Normalize by image size
            centrality_score = 1.0 - normalized_distance  # Closer to center = higher score
            confidence_score = score
            
            # Weighted composite score
            composite_score = (
                0.4 * area_score +      # 40% weight on size
                0.3 * centrality_score + # 30% weight on centrality
                0.3 * confidence_score   # 30% weight on confidence
            )
            
            person_metrics.append({
                'index': i,
                'area': mask_area,
                'centrality_score': centrality_score,
                'confidence': score,
                'composite_score': composite_score
            })
        
        # Sort by composite score (highest first)
        person_metrics.sort(key=lambda x: x['composite_score'], reverse=True)
        
        # Selection strategy: Only keep the single best person
        selected_indices = [person_metrics[0]['index']]  # Only the best one
        
        # Filter instances to keep only the best person
        selected_mask = torch.zeros(len(instances), dtype=torch.bool)
        selected_mask[selected_indices[0]] = True
            
        filtered_instances = instances[selected_mask]
        
        print(f"   👥 Selected 1 out of {len(instances)} detected persons (largest/most central)")
        metrics = person_metrics[0]
        print(f"      Best person: area={metrics['area']:.0f}px, centrality={metrics['centrality_score']:.2f}, conf={metrics['confidence']:.2f}, score={metrics['composite_score']:.3f}")
        
        return filtered_instances
    
    def save_segmented_cutouts(self, image_path: str, output_dir: str) -> List[str]:
        """
        Save individual person cutouts from segmentation
        
        Args:
            image_path: Path to the input image
            output_dir: Directory to save cutouts
            
        Returns:
            List of saved cutout file paths
        """
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        
        # Get segmentation results
        results = self.segment_image(image_path)
        
        if results["num_detections"] == 0:
            logger.warning("No persons detected in the image")
            return []
        
        # Load original image
        image = cv2.imread(str(image_path))
        image_name = Path(image_path).stem
        
        saved_paths = []
        
        try:
            for i, (mask, score) in enumerate(zip(results["masks"], results["scores"])):
                # Create cutout
                cutout = image.copy()
                cutout[~mask] = 0  # Set non-mask areas to black
                
                # Find bounding box to crop
                coords = np.where(mask)
                if len(coords[0]) > 0:
                    y_min, y_max = coords[0].min(), coords[0].max()
                    x_min, x_max = coords[1].min(), coords[1].max()
                    cutout = cutout[y_min:y_max+1, x_min:x_max+1]
                
                # Save cutout
                filename = f"{image_name}_person_{i:02d}_conf{score:.2f}.jpg"
                output_path = output_dir / filename
                cv2.imwrite(str(output_path), cutout)
                saved_paths.append(str(output_path))
                
                logger.info(f"Saved cutout: {filename}")
                
        except Exception as e:
            logger.error(f"Failed to save cutouts: {str(e)}")
            raise
            
        return saved_paths
    
    def visualize_segmentation(self, image_path: str, output_path: str = None) -> str:
        """
        Create a visualization of the segmentation results
        
        Args:
            image_path: Path to the input image
            output_path: Path to save visualization (optional)
            
        Returns:
            Path to the saved visualization
        """
        results = self.segment_image(image_path)
        
        # Load image
        image = cv2.imread(str(image_path))
        
        # Create visualizer
        metadata = MetadataCatalog.get("coco_2017_train")
        visualizer = Visualizer(
            image[:, :, ::-1],  # Convert BGR to RGB
            metadata=metadata,
            scale=1.0,
            instance_mode=ColorMode.IMAGE_BW
        )
        
        # Add predictions
        if results["num_detections"] > 0:
            # Create instances object for visualization
            from detectron2.structures import Instances, Boxes
            instances = Instances(image.shape[:2])
            instances.pred_boxes = Boxes(torch.tensor(results["boxes"]))
            instances.pred_classes = torch.tensor(results["classes"])
            instances.scores = torch.tensor(results["scores"])
            instances.pred_masks = torch.tensor(results["masks"])
            
            vis_output = visualizer.draw_instance_predictions(instances)
        else:
            vis_output = visualizer.output
            
        # Save visualization
        if output_path is None:
            image_name = Path(image_path).stem
            output_path = f"{image_name}_segmentation_result.jpg"
            
        vis_image = vis_output.get_image()[:, :, ::-1]  # Convert RGB back to BGR
        cv2.imwrite(output_path, vis_image)
        
        logger.info(f"Visualization saved: {output_path}")
        return output_path

def cleanup_previous_results():
    """Clean up previous segmentation results"""
    cleanup_dirs = [
        BACKEND_DIR / "demo_segmentation_results",
        BACKEND_DIR / "clothing_segmentation_results"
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
    parser = argparse.ArgumentParser(description="Person segmentation using Detectron2")
    parser.add_argument("--input", "-i", 
                       default=None,
                       help="Path to input image")
    parser.add_argument("--confidence", "-c", 
                       type=float, default=0.7,
                       help="Detection confidence threshold (default: 0.7)")
    parser.add_argument("--output", "-o",
                       default=str(BACKEND_DIR / "demo_segmentation_results"),
                       help="Output directory for results")
    
    args = parser.parse_args()
    
    # Use command-line arguments
    input_image = args.input
    output_dir = args.output
    confidence = args.confidence
    
    # Validate input image exists
    if not Path(input_image).exists():
        logger.error(f"Input image not found: {input_image}")
        return
    
    try:
        print("🚀 Starting Person Segmentation")
        print(f"📷 Input: {input_image}")
        print(f"🎯 Confidence: {confidence}")
        print(f"📁 Output: {output_dir}")
        
        # Initialize segmentor
        segmentor = PersonSegmentor(confidence_threshold=confidence)
        
        # Perform segmentation
        results = segmentor.segment_image(input_image)
        print(f"Results:")
        print(f"- Number of persons detected: {results['num_detections']}")
        
        if results['num_detections'] > 0:
            # Save cutouts
            cutout_paths = segmentor.save_segmented_cutouts(
                image_path=input_image,
                output_dir=output_dir
            )
            print(f"Saved {len(cutout_paths)} cutouts to: {output_dir}")
            
            # Create visualization
            vis_path = segmentor.visualize_segmentation(
                image_path=input_image,
                output_path=f"{output_dir}/segmentation_visualization.jpg"
            )
            print(f"Visualization saved: {vis_path}")
        else:
            print("No persons detected")
        
    except Exception as e:
        logger.error(f"Error: {e}")

if __name__ == "__main__":
    main()