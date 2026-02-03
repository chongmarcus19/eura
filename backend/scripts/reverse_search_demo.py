#!/usr/bin/env python3
"""
Reverse Search Demo Server

Standalone test server for reverse visual search.
Segments shoes from uploaded images and finds canonical product matches.

Usage:
    python backend/scripts/reverse_search_demo.py
    
    Then open: http://localhost:8080
"""

import os
import sys
import logging
from pathlib import Path
from typing import Tuple
import base64
import json
from io import BytesIO
import tempfile
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Add backend to path
BACKEND_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from fastapi import FastAPI, File, UploadFile, HTTPException, Form
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import uvicorn

from PIL import Image
import numpy as np
import cv2

# Import Mira services
from services.computer_vision.clothing_segmentor_fashn import (
    FashnSegmentor,
    SegFormerB2Segmentor,
    segment_with_fallback
)
from services.computer_vision.clipseg_segmentor import CLIPSegClothingSegmentor
from methods.reverse_search import ReverseSearchService

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Initialize FastAPI
app = FastAPI(title="Reverse Search Demo", version="1.0.0")

# Enable CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global services (lazy loaded)
primary_segmentor = None
fallback_segmentor = None
clipseg_segmentor = None
reverse_search = None


def get_segmentors():
    """Lazy load FASHN segmentation models."""
    global primary_segmentor, fallback_segmentor
    if primary_segmentor is None:
        logger.info("Loading FASHN segmentation models...")
        primary_segmentor = FashnSegmentor()
        fallback_segmentor = SegFormerB2Segmentor()
        logger.info("Segmentation models ready")
    return primary_segmentor, fallback_segmentor


def get_clipseg():
    """Lazy load CLIPSeg segmentation model."""
    global clipseg_segmentor
    if clipseg_segmentor is None:
        logger.info("Loading CLIPSeg model...")
        clipseg_segmentor = CLIPSegClothingSegmentor()
        logger.info("CLIPSeg model ready")
    return clipseg_segmentor


def get_reverse_search():
    """Lazy load reverse search service."""
    global reverse_search
    if reverse_search is None:
        logger.info("Initializing reverse search service...")
        reverse_search = ReverseSearchService()
        logger.info("Reverse search ready")
    return reverse_search


@app.get("/", response_class=HTMLResponse)
async def index():
    """Serve the demo HTML interface."""
    html_path = Path(__file__).parent.parent.parent / "reverse_search_demo.html"
    
    if html_path.exists():
        return html_path.read_text()
    else:
        return """
        <html>
            <body>
                <h1>Reverse Search Demo</h1>
                <p>HTML file not found. Looking for: reverse_search_demo.html</p>
                <p>Use POST /search with an image file to test the API directly.</p>
            </body>
        </html>
        """


@app.post("/search")
async def reverse_search_endpoint(
    file: UploadFile = File(...), 
    use_clipseg: str = Form("false"),
    prompt: str = Form("a pair of shoes")
):
    """
    Reverse search endpoint.
    
    Accepts an image, segments shoes, and performs reverse visual search.
    
    Args:
        file: Uploaded image file
        use_clipseg: "true" to use CLIPSeg, "false" for FASHN (default)
        prompt: Text description for CLIPSeg (e.g., "shoes", "shirt", "pants")
    
    Returns:
        {
            'success': bool,
            'original_image': base64 string,
            'segmented_shoe': {
                'label': str,
                'image': base64 string,
                'coverage': float,
                'weighted_score': float
            },
            'reverse_search_results': {
                'matches': [...],
                'best_match': {...},
                'recommended_display': str,
                'confidence_level': str
            }
        }
    """
    try:
        # Read uploaded image
        logger.info(f"Received upload: {file.filename}")
        use_clipseg_mode = use_clipseg.lower() == "true"
        logger.info(f"Segmentation mode: {'CLIPSeg' if use_clipseg_mode else 'FASHN'}")
        
        image_bytes = await file.read()
        
        # Convert to PIL Image
        original_image = Image.open(BytesIO(image_bytes)).convert('RGB')
        logger.info(f"Image size: {original_image.size}")
        
        try:
            if use_clipseg_mode:
                # Use CLIPSeg for single item segmentation
                logger.info("Running CLIPSeg segmentation for shoes...")
                clipseg = get_clipseg()
                
                # Save temp image for CLIPSeg (it requires file path)
                with tempfile.NamedTemporaryFile(suffix='.jpg', delete=False) as tmp:
                    original_image.save(tmp.name)
                    tmp_path = tmp.name
                
                try:
                    # Segment with text prompt from user input
                    # Lower threshold for CLIPSeg (outputs lower confidence than FASHN)
                    logger.info(f"Using CLIPSeg prompt: '{prompt}'")
                    original_array, binary_mask = clipseg.segment_with_prompt(
                        tmp_path, 
                        prompt,
                        threshold=0.2  # Lower threshold - CLIPSeg needs this
                    )
                    
                    # Check if we got a valid mask
                    if binary_mask.max() == 0:
                        return JSONResponse({
                            'success': False,
                            'error': 'No shoes detected with CLIPSeg. Try FASHN mode or a clearer image.',
                            'original_image': image_to_base64(original_image)
                        })
                    
                    # Get bounding box from binary mask
                    coords = np.where(binary_mask > 0)
                    if len(coords[0]) == 0:
                        return JSONResponse({
                            'success': False,
                            'error': 'No shoes detected. Try a clearer image.',
                            'original_image': image_to_base64(original_image)
                        })
                    
                    y_min, y_max = coords[0].min(), coords[0].max()
                    x_min, x_max = coords[1].min(), coords[1].max()
                    
                    # Add generous padding to bbox to capture full shoe pair + ground
                    img_h, img_w = binary_mask.shape
                    pad_x = int((x_max - x_min) * 0.2)  # 20% padding horizontal
                    pad_y = int((y_max - y_min) * 0.15)  # 15% padding vertical
                    
                    x_min = max(0, x_min - pad_x)
                    x_max = min(img_w, x_max + pad_x)
                    y_min = max(0, y_min - pad_y)
                    y_max = min(img_h, y_max + pad_y)
                    
                    bbox = (x_min, y_min, x_max, y_max)
                    
                    logger.info(f"CLIPSeg bbox (with padding): {bbox}")
                    logger.info(f"Bbox dimensions: {x_max - x_min}x{y_max - y_min}")
                    
                    # Extract shoe - just use the bbox crop directly (no complex masking)
                    shoe_crop = original_image.crop(bbox)
                    shoe_image = shoe_crop  # Use full crop instead of masked version
                    
                    # Derive category from prompt (simple mapping)
                    category_map = {
                        'shoe': 'shoes', 'shoes': 'shoes',
                        'pant': 'pants', 'pants': 'pants',
                        'shirt': 'top', 'top': 'top', 'blouse': 'top',
                        'dress': 'dress', 'skirt': 'skirt',
                        'jacket': 'outerwear', 'coat': 'outerwear',
                        'bag': 'accessories', 'hat': 'accessories'
                    }
                    # Find category from prompt (case-insensitive)
                    detected_category = 'clothing'
                    prompt_lower = prompt.lower()
                    for keyword, cat in category_map.items():
                        if keyword in prompt_lower:
                            detected_category = cat
                            break
                    
                    shoe_info = {
                        'label': f'{prompt.title()} (CLIPSeg)',
                        'image': image_to_base64(shoe_image),
                        'coverage': float((binary_mask > 0).sum()) / (binary_mask.shape[0] * binary_mask.shape[1]),
                        'weighted_score': 1.0,
                        'category': detected_category,
                        'source': 'clipseg',
                    }
                    
                    logger.info(f"CLIPSeg detected shoes with coverage: {shoe_info['coverage']:.2%}")
                    
                finally:
                    # Clean up temp file
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                
            else:
                # Use FASHN segmentation
                logger.info("Running FASHN segmentation with fallback...")
                primary, fallback = get_segmentors()
                
                segmented_items, frame_metadata = segment_with_fallback(
                    image=original_image,
                    primary_segmentor=primary,
                    fallback_segmentor=fallback
                )
                
                logger.info(f"Segmented {len(segmented_items)} items: {[item.category for item in segmented_items]}")
                
                # Get shoes from FASHN (class 15 already has both shoes)
                shoes_detected = [item for item in segmented_items if item.category == 'shoes']
                logger.info(f"🔍 Found {len(shoes_detected)} shoe items")
                
                if not shoes_detected:
                    logger.warning("No shoes found in image")
                    detected_categories = [item.category for item in segmented_items]
                    error_msg = (
                        f'No shoes detected. Found: {", ".join(detected_categories)}. '
                        f'Please upload an image showing shoes clearly.'
                    )
                    return JSONResponse({
                        'success': False,
                        'error': error_msg,
                        'original_image': image_to_base64(original_image),
                        'detected_items': detected_categories
                    })
                
                # Use first shoe detection
                shoe_pair = shoes_detected[0]
                logger.info(f"Using shoes from FASHN class 15, bbox={shoe_pair.bbox}")
                
                # Extract shoe pair crop
                x1, y1, x2, y2 = shoe_pair.bbox
                shoe_crop = original_image.crop((x1, y1, x2, y2))
                
                # Apply mask
                shoe_rgba = extract_cutout_with_mask(
                    np.array(original_image),
                    shoe_pair.mask,
                    shoe_pair.bbox
                )
                shoe_image = Image.fromarray(shoe_rgba)
                
                shoe_info = {
                    'label': 'Shoe Pair (FASHN)',
                    'image': image_to_base64(shoe_image),
                    'coverage': 2,  # FASHN class 15 detects both shoes
                    'weighted_score': 1.0,
                    'category': 'shoes',
                    'source': 'fashn_class_15',
                }
            
            # Step: Reverse search
            logger.info(f"Performing reverse visual search for category: {shoe_info['category']}")
            rs = get_reverse_search()
            
            # Use the cropped item for reverse search with detected category
            search_results = rs.search_from_image(shoe_crop, category=shoe_info['category'])
            
            logger.info(
                f"Search complete. Found {len(search_results['matches'])} matches. "
                f"Confidence: {search_results['confidence_level']}"
            )
            
            # Prepare response
            return JSONResponse({
                'success': True,
                'original_image': image_to_base64(original_image),
                'segmented_shoe': shoe_info,
                'reverse_search_results': search_results
            })
            
        except Exception as e:
            logger.error(f"Error during processing: {e}", exc_info=True)
            raise
            
    except Exception as e:
        logger.error(f"Error processing request: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {
        'status': 'ok',
        'fashn_loaded': primary_segmentor is not None,
        'clipseg_loaded': clipseg_segmentor is not None,
        'reverse_search_loaded': reverse_search is not None
    }


def extract_cutout_with_mask(image: np.ndarray, mask: np.ndarray, bbox: Tuple[int, int, int, int]) -> np.ndarray:
    """
    Extract RGBA cutout from image using mask.
    
    Args:
        image: Original image (H, W, 3) RGB
        mask: Binary mask (H, W) - same size as full image
        bbox: (x1, y1, x2, y2)
        
    Returns:
        RGBA cutout (h, w, 4)
    """
    x1, y1, x2, y2 = bbox
    
    # Extract region from image
    region_rgb = image[y1:y2, x1:x2]
    
    # Extract corresponding mask region from full-size mask
    region_mask = mask[y1:y2, x1:x2]
    
    # Create RGBA cutout
    h, w = region_rgb.shape[:2]
    cutout_rgba = np.zeros((h, w, 4), dtype=np.uint8)
    cutout_rgba[:, :, :3] = region_rgb
    
    # Convert mask to 0-255 range for alpha channel
    if region_mask.max() <= 1:
        cutout_rgba[:, :, 3] = (region_mask * 255).astype(np.uint8)
    else:
        cutout_rgba[:, :, 3] = region_mask.astype(np.uint8)
    
    return cutout_rgba


def image_to_base64(image: Image.Image) -> str:
    """Convert PIL Image to base64 string."""
    buffer = BytesIO()
    
    # Handle RGBA images
    if image.mode == 'RGBA':
        image.save(buffer, format='PNG')
    else:
        image.save(buffer, format='JPEG', quality=95)
    
    image_bytes = buffer.getvalue()
    return base64.b64encode(image_bytes).decode('utf-8')


if __name__ == "__main__":
    # Check for SerpAPI key
    if not os.getenv("SERPAPI_KEY"):
        logger.warning("⚠️  SERPAPI_KEY not set - reverse search will fail!")
        logger.warning("   Set it with: export SERPAPI_KEY=your_key_here")
    
    logger.info("=" * 60)
    logger.info("🔍 Reverse Search Demo Server")
    logger.info("=" * 60)
    logger.info("")
    logger.info("Starting server on http://localhost:8055")
    logger.info("Open your browser to upload images and test reverse search")
    logger.info("")
    logger.info("Press Ctrl+C to stop")
    logger.info("=" * 60)
    
    uvicorn.run(app, host="0.0.0.0", port=8055, log_level="info")
