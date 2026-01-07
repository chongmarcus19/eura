"""
Visualization methods for Mira closet system.
Provides outfit visualization on mannequins using AI image generation.
"""

import logging
import base64
from typing import List, Dict, Optional, Tuple
from pathlib import Path
import sys

# Add backend to path for imports
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from services.visualization.visualize import (
    visualize_outfit as _visualize_outfit_service,
    GEMINI_AVAILABLE,
    get_mannequin_path,
    OUTPUTS_DIR
)

logger = logging.getLogger(__name__)


def visualize_outfit(
    garment_images: List[Dict[str, str]],
    mannequin_gender: str = "male",
    mannequin_body_type: str = None,
    save_to_file: bool = False
) -> Dict[str, any]:
    """
    Generate a visualization of an outfit on a mannequin.
    
    This method takes garment images and composites them onto a mannequin
    figure using AI image generation (Gemini).
    
    Args:
        garment_images: List of dicts with 'image' (base64) and 'category' keys
                       e.g., [{"image": "base64...", "category": "top"}, 
                              {"image": "base64...", "category": "pants"}]
        mannequin_gender: "male" or "female" (default: "male")
        mannequin_body_type: Optional body type like "athletic", "average", "slim"
        save_to_file: If True, also saves the result to the outputs folder
    
    Returns:
        Dict with keys:
            - success: bool
            - image: base64 string of generated image (if success)
            - image_bytes: raw bytes of generated image (if success)
            - file_path: path to saved file (if save_to_file=True and success)
            - error: error message (if not success)
    
    Example:
        >>> result = visualize_outfit([
        ...     {"image": "base64_top_image...", "category": "top"},
        ...     {"image": "base64_pants_image...", "category": "pants"}
        ... ])
        >>> if result["success"]:
        ...     display_image(result["image"])
    """
    if not GEMINI_AVAILABLE:
        logger.error("Gemini library not available for visualization")
        return {
            "success": False,
            "image": None,
            "image_bytes": None,
            "file_path": None,
            "error": "Visualization service not available (Gemini library missing)"
        }
    
    if not garment_images:
        return {
            "success": False,
            "image": None,
            "image_bytes": None,
            "file_path": None,
            "error": "No garment images provided"
        }
    
    # Validate garment data
    for i, garment in enumerate(garment_images):
        if "image" not in garment:
            logger.error(f"Garment {i} missing 'image' field")
            return {
                "success": False,
                "image": None,
                "image_bytes": None,
                "file_path": None,
                "error": f"Garment {i} missing 'image' field"
            }
        # Log garment info (truncate base64 for readability)
        img_preview = garment["image"][:50] + "..." if len(garment["image"]) > 50 else garment["image"]
        logger.debug(f"Garment {i}: category={garment.get('category', 'unknown')}, image_length={len(garment['image'])}")
    
    logger.info(f"Visualizing outfit with {len(garment_images)} garments, mannequin: {mannequin_gender}/{mannequin_body_type or 'default'}")
    
    # Call the visualization service
    logger.info("Calling visualization service...")
    image_bytes, error = _visualize_outfit_service(
        garment_images=garment_images,
        mannequin_gender=mannequin_gender,
        mannequin_body_type=mannequin_body_type
    )
    
    if error:
        logger.error(f"Visualization failed: {error}")
        return {
            "success": False,
            "image": None,
            "image_bytes": None,
            "file_path": None,
            "error": error
        }
    
    # Convert to base64
    image_base64 = base64.b64encode(image_bytes).decode("utf-8")
    
    result = {
        "success": True,
        "image": image_base64,
        "image_bytes": image_bytes,
        "file_path": None,
        "error": None
    }
    
    # Optionally save to file
    if save_to_file:
        import uuid
        filename = f"visualization_{uuid.uuid4().hex[:8]}.png"
        file_path = OUTPUTS_DIR / filename
        with open(file_path, "wb") as f:
            f.write(image_bytes)
        result["file_path"] = str(file_path)
        logger.info(f"Saved visualization to {file_path}")
    
    logger.info(f"Visualization successful: {len(image_bytes)} bytes")
    return result


def get_available_mannequins() -> Dict[str, List[str]]:
    """
    Get list of available mannequin options.
    
    Returns:
        Dict with gender keys and lists of available body types
        e.g., {"male": ["athletic", "average"], "female": ["athletic", "slim"]}
    """
    from services.visualization.visualize import MANNEQUINS_DIR
    
    result = {}
    
    for gender_dir in MANNEQUINS_DIR.iterdir():
        if gender_dir.is_dir():
            gender = gender_dir.name
            body_types = []
            for f in gender_dir.iterdir():
                if f.suffix.lower() in ['.png', '.jpg', '.jpeg']:
                    body_types.append(f.stem)
            if body_types:
                result[gender] = body_types
    
    return result


def check_visualization_available() -> Dict[str, any]:
    """
    Check if visualization service is available and configured.
    
    Returns:
        Dict with status information
    """
    import os
    
    gemini_key = os.getenv("GEMINI_API_KEY")
    
    return {
        "available": GEMINI_AVAILABLE and bool(gemini_key),
        "gemini_library": GEMINI_AVAILABLE,
        "gemini_api_key": bool(gemini_key),
        "mannequins": get_available_mannequins()
    }
