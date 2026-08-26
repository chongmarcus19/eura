"""
CLIPSeg-based Clothing Item Segmentation
Segments clothing items using text prompts (e.g., "shirt held up", "jacket being worn")
Designed for modular integration with FashionCLIP and other downstream models
"""

import argparse
import logging
from pathlib import Path

import cv2
import numpy as np
import torch
from PIL import Image
from transformers import CLIPSegForImageSegmentation, CLIPSegProcessor

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class CLIPSegClothingSegmentor:
    """
    CLIPSeg-based segmentation for clothing items
    Uses text prompts to identify and segment clothing in images
    """

    def __init__(self, model_name: str = "CIDAS/clipseg-rd64-refined"):
        """
        Initialize CLIPSeg model

        Args:
            model_name: HuggingFace model identifier for CLIPSeg
        """
        logger.info(f"Loading CLIPSeg model: {model_name}")
        self.processor = CLIPSegProcessor.from_pretrained(model_name)
        self.model = CLIPSegForImageSegmentation.from_pretrained(model_name)
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model.to(self.device)
        logger.info(f"✅ CLIPSeg model loaded on device: {self.device}")

    def segment_with_prompt(
        self,
        image_path: str | None = None,
        text_prompt: str = "",
        threshold: float = 0.4,
        *,
        image_rgb: np.ndarray | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """
        Segment clothing item using text prompt

        Takes the image either as a path or as an already-decoded RGB array.
        The array form exists so callers that already hold the frame in memory
        do not have to round-trip it through the filesystem — see audit S4,
        where a caller wrote every frame to a fixed shared path.

        Args:
            image_path: Path to input image. Mutually exclusive with image_rgb.
            text_prompt: Text description of clothing item (e.g., "a shirt held up")
            threshold: Segmentation confidence threshold (0.0-1.0)
            image_rgb: Decoded frame as an (H, W, 3) array in **RGB** order.
                Callers holding an OpenCV frame must convert first — cv2 decodes
                to BGR, and passing that straight through silently swaps the red
                and blue channels.

        Returns:
            Tuple of (original_image_array, binary_mask)
        """
        if (image_path is None) == (image_rgb is None):
            raise ValueError("segment_with_prompt requires exactly one of image_path or image_rgb")
        if not text_prompt:
            raise ValueError("segment_with_prompt requires a non-empty text_prompt")

        logger.info(f"Segmenting image: {image_path if image_path is not None else '<in-memory frame>'}")
        logger.info(f"Text prompt: '{text_prompt}'")

        # Load image
        if image_rgb is not None:
            original_array = np.asarray(image_rgb)
            image = Image.fromarray(original_array)
        else:
            image = Image.open(image_path).convert("RGB")
            original_array = np.array(image)

        # Prepare inputs for CLIPSeg
        inputs = self.processor(text=[text_prompt], images=[image], padding=True, return_tensors="pt")

        # Move to device
        inputs = {k: v.to(self.device) for k, v in inputs.items()}

        # Run segmentation
        with torch.no_grad():
            outputs = self.model(**inputs)

        # Get segmentation mask
        # CLIPSeg outputs logits, higher values = more likely to be the target
        logits = outputs.logits.cpu()
        mask = torch.sigmoid(logits)  # Convert to probabilities
        mask = mask.squeeze().numpy()

        # Resize mask to original image size
        mask_resized = cv2.resize(
            mask, (original_array.shape[1], original_array.shape[0]), interpolation=cv2.INTER_LINEAR
        )

        # Apply threshold to create binary mask
        binary_mask = (mask_resized > threshold).astype(np.uint8) * 255

        # Apply morphological operations to clean up the mask
        # Remove small noise
        kernel_small = np.ones((5, 5), np.uint8)  # Increased from 3x3
        binary_mask = cv2.morphologyEx(binary_mask, cv2.MORPH_OPEN, kernel_small, iterations=1)

        # Fill holes and connect nearby regions (important for shoe pairs)
        kernel_large = np.ones((15, 15), np.uint8)  # Increased from 5x5
        binary_mask = cv2.morphologyEx(binary_mask, cv2.MORPH_CLOSE, kernel_large, iterations=3)

        # Keep only the largest connected component (removes scattered noise)
        num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(binary_mask, connectivity=8)
        if num_labels > 1:  # Background is label 0
            # Find largest component (excluding background)
            largest_component = 1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])
            binary_mask = np.where(labels == largest_component, 255, 0).astype(np.uint8)

        logger.info(f"✅ Segmentation complete. Mask coverage: {(binary_mask > 0).sum() / binary_mask.size * 100:.1f}%")

        return original_array, binary_mask

    def crop_clothing_item(
        self, image_array: np.ndarray, mask: np.ndarray, padding: int = 10, min_area: int = 1000
    ) -> np.ndarray | None:
        """
        Crop clothing item from image using segmentation mask

        Args:
            image_array: Original image as numpy array
            mask: Binary segmentation mask
            padding: Pixels to add around bounding box
            min_area: Minimum mask area (pixels) to be considered valid

        Returns:
            Cropped clothing item image, or None if no valid segment found
        """
        # Check if mask has sufficient area
        mask_area = (mask > 0).sum()
        if mask_area < min_area:
            logger.warning(f"Mask area too small ({mask_area} pixels). Skipping.")
            return None

        # Find bounding box of masked region
        coords = np.where(mask > 0)
        if len(coords[0]) == 0:
            logger.warning("Empty mask. No clothing item found.")
            return None

        y_min, y_max = coords[0].min(), coords[0].max()
        x_min, x_max = coords[1].min(), coords[1].max()

        # Add padding
        h, w = image_array.shape[:2]
        y_min = max(0, y_min - padding)
        y_max = min(h, y_max + padding)
        x_min = max(0, x_min - padding)
        x_max = min(w, x_max + padding)

        # Create RGBA cutout with alpha from mask (consistent with FASHN pipeline)
        cropped_rgb = image_array[y_min:y_max, x_min:x_max]
        cropped_mask = mask[y_min:y_max, x_min:x_max]
        cutout_rgba = np.zeros((*cropped_rgb.shape[:2], 4), dtype=np.uint8)
        cutout_rgba[:, :, :3] = cropped_rgb
        cutout_rgba[:, :, 3] = (cropped_mask > 0).astype(np.uint8) * 255
        cropped = cutout_rgba

        logger.info(f"✂️  Cropped clothing item: {cropped.shape[1]}x{cropped.shape[0]} pixels")

        return cropped

    def process_clothing_image(
        self, image_path: str, text_prompt: str, output_dir: str, threshold: float = 0.4, save_mask: bool = False
    ) -> dict:
        """
        Complete pipeline: segment and crop clothing item

        Args:
            image_path: Path to input image
            text_prompt: Text description of clothing item
            output_dir: Directory to save output
            threshold: Segmentation threshold
            save_mask: Whether to save the segmentation mask

        Returns:
            Dictionary with paths to saved files and metadata
        """
        # Ensure output directory exists
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        # Generate output filename
        input_name = Path(image_path).stem
        output_filename = f"{input_name}_clipseg_cutout.jpg"
        output_filepath = output_path / output_filename

        # Segment image
        image_array, mask = self.segment_with_prompt(image_path, text_prompt, threshold)

        # Crop clothing item
        cropped = self.crop_clothing_item(image_array, mask)

        if cropped is None:
            logger.error("Failed to extract clothing item")
            return {"success": False, "error": "No valid clothing item found in image"}

        # Save cropped item
        cropped_image = Image.fromarray(cropped)
        cropped_image.save(output_filepath, quality=99, optimize=True, subsampling=0)
        logger.info(f"💾 Saved clothing cutout: {output_filepath}")

        result = {
            "success": True,
            "cutout_path": str(output_filepath),
            "cutout_size": cropped.shape[:2],
            "text_prompt": text_prompt,
        }

        # Optionally save mask for debugging
        if save_mask:
            mask_filepath = output_path / f"{input_name}_clipseg_mask.png"
            Image.fromarray(mask).save(mask_filepath)
            result["mask_path"] = str(mask_filepath)
            logger.info(f"💾 Saved segmentation mask: {mask_filepath}")

        return result


def main():
    """
    Command-line interface for CLIPSeg clothing segmentation
    """
    parser = argparse.ArgumentParser(description="CLIPSeg-based clothing item segmentation using text prompts")
    parser.add_argument("--input", "-i", required=True, help="Path to input image")
    parser.add_argument(
        "--prompt",
        "-p",
        required=True,
        help="Text prompt describing the clothing item (e.g., 'a shirt held up in front of the camera')",
    )
    parser.add_argument(
        "--output",
        "-o",
        default="./my_closet/items",
        help="Output directory for cropped clothing items (default: ./my_closet/items)",
    )
    parser.add_argument(
        "--threshold", "-t", type=float, default=0.4, help="Segmentation confidence threshold (0.0-1.0, default: 0.4)"
    )
    parser.add_argument("--save-mask", action="store_true", help="Save the segmentation mask for debugging")
    parser.add_argument(
        "--model",
        default="CIDAS/clipseg-rd64-refined",
        help="CLIPSeg model to use (default: CIDAS/clipseg-rd64-refined)",
    )

    args = parser.parse_args()

    print("🚀 CLIPSeg Clothing Item Segmentation")
    print("=" * 60)
    print(f"📷 Input: {args.input}")
    print(f"💬 Prompt: '{args.prompt}'")
    print(f"📁 Output: {args.output}")
    print(f"🎯 Threshold: {args.threshold}")
    print()

    # Validate input
    if not Path(args.input).exists():
        logger.error(f"Input image not found: {args.input}")
        return 1

    try:
        # Initialize segmentor
        segmentor = CLIPSegClothingSegmentor(model_name=args.model)

        # Process image
        result = segmentor.process_clothing_image(
            image_path=args.input,
            text_prompt=args.prompt,
            output_dir=args.output,
            threshold=args.threshold,
            save_mask=args.save_mask,
        )

        if result["success"]:
            print("\n🎉 Segmentation successful!")
            print(f"✅ Cutout saved: {result['cutout_path']}")
            print(f"📐 Size: {result['cutout_size'][1]}x{result['cutout_size'][0]} pixels")

            if "mask_path" in result:
                print(f"🎭 Mask saved: {result['mask_path']}")

            print("\n💡 Next steps:")
            print("   - Use this cutout with FashionCLIP for embeddings")
            print("   - Feed to downstream models for analysis")

            return 0
        else:
            print("\n❌ Segmentation failed!")
            print(f"Error: {result.get('error', 'Unknown error')}")
            return 1

    except Exception as e:
        logger.error(f"Pipeline failed: {e}", exc_info=True)
        return 1


if __name__ == "__main__":
    exit(main())
