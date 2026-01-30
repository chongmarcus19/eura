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

from fastapi import FastAPI, File, UploadFile, HTTPException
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
    segment_with_fallback,
    combine_shoe_pair
)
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
async def reverse_search_endpoint(file: UploadFile = File(...)):
    """
    Reverse search endpoint.
    
    Accepts an image, segments shoes, and performs reverse visual search.
    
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
        image_bytes = await file.read()
        
        # Convert to PIL Image
        original_image = Image.open(BytesIO(image_bytes)).convert('RGB')
        logger.info(f"Image size: {original_image.size}")
        
        try:
            # Step 1: Segment clothing with FASHN
            logger.info("Running FASHN segmentation with fallback...")
            primary, fallback = get_segmentors()
            
            segmented_items, frame_metadata = segment_with_fallback(
                image=original_image,
                primary_segmentor=primary,
                fallback_segmentor=fallback
            )
            
            logger.info(f"Segmented {len(segmented_items)} items: {[item.category for item in segmented_items]}")
            
            # DEBUG: Show ALL shoe detections with class_ids
            shoes_detected = [item for item in segmented_items if item.category == 'shoes']
            logger.info(f"🔍 SHOE ANALYSIS: Found {len(shoes_detected)} shoe items")
            for idx, shoe in enumerate(shoes_detected):
                logger.info(f"  Shoe {idx+1}: class_id={shoe.class_id}, bbox={shoe.bbox}, mask_area={shoe.mask.sum()}")
            
            # Step 2: Combine shoe pair
            logger.info("Looking for shoe pair...")
            shoe_pair = combine_shoe_pair(segmented_items, original_image, use_clipseg=True)
            
            if not shoe_pair:
                logger.warning("No shoe pair found in image")
                
                detected_categories = [item.category for item in segmented_items]
                error_msg = (
                    f'No valid shoe pair detected. Found: {", ".join(detected_categories)}. '
                    f'Please upload an image showing both shoes clearly in the lower portion of the frame.'
                )
                
                return JSONResponse({
                    'success': False,
                    'error': error_msg,
                    'original_image': image_to_base64(original_image),
                    'detected_items': detected_categories
                })
            
            # Get metadata dict (works with both ExtractedItem and SegmentedItem)
            metadata = getattr(shoe_pair, 'item_metadata', None) or getattr(shoe_pair, 'metadata', {})
            logger.info(f"Shoe pair found: source={metadata.get('source')}, bbox={shoe_pair.bbox}")
            
            # Step 3: Extract shoe pair crop
            x1, y1, x2, y2 = shoe_pair.bbox
            shoe_pair_crop = original_image.crop((x1, y1, x2, y2))
            
            # Apply mask to create clean cutout
            shoe_pair_rgba = extract_cutout_with_mask(
                np.array(original_image),
                shoe_pair.mask,
                shoe_pair.bbox
            )
            shoe_pair_image = Image.fromarray(shoe_pair_rgba)
            
            # Step 4: Reverse search
            logger.info("Performing reverse visual search...")
            rs = get_reverse_search()
            
            # Use the cropped shoe pair for reverse search
            search_results = rs.search_from_image(shoe_pair_crop, category='shoes')
            
            logger.info(
                f"Search complete. Found {len(search_results['matches'])} matches. "
                f"Confidence: {search_results['confidence_level']}"
            )
            
            # Prepare response
            return JSONResponse({
                'success': True,
                'original_image': image_to_base64(original_image),
                'segmented_shoe': {
                    'label': f'Shoe Pair ({metadata.get("source", "unknown")})',
                    'image': image_to_base64(shoe_pair_crop),
                    'coverage': metadata.get('individual_shoes_detected', 2),
                    'weighted_score': 1.0,
                    'category': 'shoes',
                    'source': metadata.get('source'),
                },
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
        'segmentors_loaded': primary_segmentor is not None,
        'reverse_search_loaded': reverse_search is not None
    }


def extract_cutout_with_mask(image: np.ndarray, mask: np.ndarray, bbox: Tuple[int, int, int, int]) -> np.ndarray:
    """
    Extract RGBA cutout from image using mask.
    
    Args:
        image: Original image (H, W, 3) RGB
        mask: Binary mask (H_mask, W_mask) - might be smaller than full image
        bbox: (x1, y1, x2, y2)
        
    Returns:
        RGBA cutout (h, w, 4)
    """
    x1, y1, x2, y2 = bbox
    
    # Extract region
    region_rgb = image[y1:y2, x1:x2]
    
    # Resize mask if needed
    h, w = region_rgb.shape[:2]
    if mask.shape != (h, w):
        mask_resized = cv2.resize(mask, (w, h), interpolation=cv2.INTER_NEAREST)
    else:
        mask_resized = mask
    
    # Create RGBA cutout
    cutout_rgba = np.zeros((h, w, 4), dtype=np.uint8)
    cutout_rgba[:, :, :3] = region_rgb
    cutout_rgba[:, :, 3] = mask_resized * 255  # Alpha channel
    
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
    logger.info("Starting server on http://localhost:8044")
    logger.info("Open your browser to upload images and test reverse search")
    logger.info("")
    logger.info("Press Ctrl+C to stop")
    logger.info("=" * 60)
    
    uvicorn.run(app, host="0.0.0.0", port=8044, log_level="info")
