#!/usr/bin/env python3
"""
Detailed Visibility Filtering Test

Tests visibility filtering with detailed per-item visibility reporting.
"""

import sys
import asyncio
from pathlib import Path
import cv2
import logging
import base64

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from controller.mira_controller import MiraController

# Setup logging - capture WARNING level to see rejections
logging.basicConfig(
    level=logging.INFO,
    format='%(message)s'
)
logger = logging.getLogger(__name__)


async def test_image_visibility(image_path: Path, controller: MiraController):
    """
    Test a single image and return detailed visibility results.
    
    Returns:
        dict with item_name, visibility percentages, and acceptance status
    """
    try:
        logger.info(f"\n{'='*70}")
        logger.info(f"📸 {image_path.name}")
        logger.info(f"{'='*70}")
        
        # Load image
        with open(image_path, 'rb') as f:
            image_bytes = f.read()
        
        # Test with add_item_from_upload
        result = await controller.add_item_from_upload(image_bytes)
        
        if result:
            return {
                'image': image_path.name,
                'status': 'accepted',
                'items_added': 1,
                'message': f"✅ Accepted: {result.get('display_name', 'item')}"
            }
        else:
            return {
                'image': image_path.name,
                'status': 'rejected',
                'items_added': 0,
                'message': '⚠️  All items rejected (visibility too low)'
            }
            
    except ValueError as e:
        error_msg = str(e)
        if "Could not extract clothing item" in error_msg:
            # This means all items were rejected by visibility filter
            return {
                'image': image_path.name,
                'status': 'rejected',
                'items_added': 0,
                'message': '⚠️  All items rejected (visibility too low)'
            }
        else:
            return {
                'image': image_path.name,
                'status': 'failed',
                'items_added': 0,
                'message': f'❌ Error: {error_msg}'
            }
    except Exception as e:
        return {
            'image': image_path.name,
            'status': 'failed',
            'items_added': 0,
            'message': f'❌ Unexpected error: {str(e)}'
        }


async def main():
    """Run visibility tests on sample images"""
    
    # Use test user
    test_user_id = "e3434a00-7195-4a88-b7d0-4ca6874431c9"
    
    # Test specific images provided by user
    test_dir = backend_path / "data" / "clothing_images"
    
    if not test_dir.exists():
        logger.error(f"Test directory not found: {test_dir}")
        return
    
    # Test these 4 specific images
    test_filenames = [
        "03380_SHOT33_WELLNESS_MW_DEC24_017.jpg",
        "CriticalDropArmTankGSBlackA1A2R-BB2J-0638.jpg",
        "usgoods_01_482747_3x4.jpg",
        "usgoods_03_483975_3x4.jpg"
    ]
    
    test_images = [test_dir / filename for filename in test_filenames if (test_dir / filename).exists()]
    
    if not test_images:
        logger.error(f"No images found in {test_dir}")
        return
    
    logger.info("\n" + "="*70)
    logger.info("VISIBILITY FILTERING TEST")
    logger.info("="*70)
    logger.info(f"Testing {len(test_images)} images")
    logger.info(f"Visibility thresholds: Min=15%, Max=60%, Optimal=30%")
    logger.info("="*70)
    
    results = []
    
    for img_path in test_images:
        controller = MiraController(user_id=test_user_id)
        result = await test_image_visibility(img_path, controller)
        results.append(result)
        logger.info(result['message'])
    
    # Summary
    logger.info("\n" + "="*70)
    logger.info("SUMMARY")
    logger.info("="*70)
    
    accepted = sum(1 for r in results if r['status'] == 'accepted')
    rejected = sum(1 for r in results if r['status'] == 'rejected')
    failed = sum(1 for r in results if r['status'] == 'failed')
    total_items = sum(r['items_added'] for r in results)
    
    logger.info(f"Total images: {len(results)}")
    logger.info(f"✅ Accepted: {accepted} ({accepted/len(results)*100:.1f}%)")
    logger.info(f"⚠️  Rejected: {rejected} ({rejected/len(results)*100:.1f}%) - visibility too low")
    logger.info(f"❌ Failed: {failed} ({failed/len(results)*100:.1f}%) - processing errors")
    logger.info(f"📦 Items added to closet: {total_items}")
    logger.info("="*70)
    
    # Show which images were rejected
    if rejected > 0:
        logger.info("\nRejected images (items too small/far away):")
        for r in results:
            if r['status'] == 'rejected':
                logger.info(f"  • {r['image']}")
    
    if failed > 0:
        logger.info("\nFailed images (processing errors):")
        for r in results:
            if r['status'] == 'failed':
                logger.info(f"  • {r['image']}: {r['message']}")


if __name__ == "__main__":
    asyncio.run(main())
