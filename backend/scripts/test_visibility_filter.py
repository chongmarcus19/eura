#!/usr/bin/env python3
"""
Test Visibility Filtering

Tests that items with low visibility (barely visible in frame) are rejected.
"""

import sys
import asyncio
from pathlib import Path
import cv2
import logging

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from controller.mira_controller import MiraController

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


async def test_images():
    """Test a few images to see visibility filtering in action"""
    
    # Use the test user
    test_user_id = "e3434a00-7195-4a88-b7d0-4ca6874431c9"
    controller = MiraController(user_id=test_user_id)
    
    images_dir = backend_path / "data" / "clothing_images"
    
    # Test with first 3 images
    test_images = list(images_dir.glob("*.jpg"))[:3] + list(images_dir.glob("*.jpeg"))[:3] + list(images_dir.glob("*.png"))[:3]
    test_images = test_images[:5]  # Just test 5 images
    
    logger.info("=" * 60)
    logger.info("TESTING VISIBILITY FILTERING")
    logger.info("=" * 60)
    logger.info(f"Testing {len(test_images)} images")
    
    results = {
        'processed': 0,
        'accepted': 0,
        'rejected': 0,
        'failed': 0
    }
    
    for img_path in test_images:
        try:
            logger.info(f"\n{'='*60}")
            logger.info(f"📸 Testing: {img_path.name}")
            logger.info(f"{'='*60}")
            
            # Load image
            frame_bgr = cv2.imread(str(img_path))
            if frame_bgr is None:
                logger.error(f"   ❌ Failed to load image")
                results['failed'] += 1
                continue
            
            # Convert BGR to RGB
            frame = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            logger.info(f"   Image shape: {frame.shape}")
            
            # Try to add to closet
            with open(img_path, 'rb') as f:
                image_bytes = f.read()
            
            result = await controller.add_item_from_upload(image_bytes)
            
            if result:
                logger.info(f"   ✅ ACCEPTED: {result.get('display_name', 'item')}")
                results['accepted'] += 1
            else:
                logger.info(f"   ⚠️  REJECTED: Visibility threshold not met")
                results['rejected'] += 1
            
            results['processed'] += 1
            
        except ValueError as e:
            if "visibility" in str(e).lower() or "barely" in str(e).lower():
                logger.info(f"   ⚠️  REJECTED: {e}")
                results['rejected'] += 1
            else:
                logger.error(f"   ❌ ERROR: {e}")
                results['failed'] += 1
        except Exception as e:
            logger.error(f"   ❌ ERROR: {e}")
            results['failed'] += 1
    
    # Print summary
    logger.info("\n" + "=" * 60)
    logger.info("TEST SUMMARY")
    logger.info("=" * 60)
    logger.info(f"Processed: {results['processed']}")
    logger.info(f"✅ Accepted: {results['accepted']}")
    logger.info(f"⚠️  Rejected: {results['rejected']}")
    logger.info(f"❌ Failed: {results['failed']}")
    logger.info(f"")
    logger.info(f"Rejection rate: {results['rejected'] / results['processed'] * 100:.1f}%")
    logger.info("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_images())
