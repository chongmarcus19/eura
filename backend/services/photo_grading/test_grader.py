#!/usr/bin/env python3
"""
Test script for photo grading system

Usage:
    python test_grader.py <image_path>
    python test_grader.py test_images/*.jpg
"""

import sys
import cv2
import numpy as np
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from config import GradingConfig
from grader import PhotoGrader


def create_test_images():
    """
    Create synthetic test images for testing different conditions.
    """
    test_dir = Path("test_images")
    test_dir.mkdir(exist_ok=True)
    
    print("Creating test images...")
    
    # 1. Good quality image
    good_img = np.ones((1080, 1920, 3), dtype=np.uint8) * 128
    cv2.putText(good_img, "GOOD QUALITY", (700, 540), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 3)
    cv2.imwrite(str(test_dir / "good.jpg"), good_img)
    print("  ✓ Created good.jpg")
    
    # 2. Blurry image (simulated)
    blurry_img = np.ones((1080, 1920, 3), dtype=np.uint8) * 128
    blurry_img = cv2.GaussianBlur(blurry_img, (51, 51), 30)  # Heavy blur
    cv2.putText(blurry_img, "BLURRY", (700, 540), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 3)
    cv2.imwrite(str(test_dir / "blurry.jpg"), blurry_img)
    print("  ✓ Created blurry.jpg")
    
    # 3. Dark image
    dark_img = np.ones((1080, 1920, 3), dtype=np.uint8) * 20  # Very dark
    cv2.putText(dark_img, "DARK", (700, 540), cv2.FONT_HERSHEY_SIMPLEX, 2, (100, 100, 100), 3)
    cv2.imwrite(str(test_dir / "dark.jpg"), dark_img)
    print("  ✓ Created dark.jpg")
    
    # 4. Bright image
    bright_img = np.ones((1080, 1920, 3), dtype=np.uint8) * 240  # Very bright
    cv2.putText(bright_img, "BRIGHT", (700, 540), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 3)
    cv2.imwrite(str(test_dir / "bright.jpg"), bright_img)
    print("  ✓ Created bright.jpg")
    
    # 5. Low resolution image
    low_res_img = np.ones((480, 640, 3), dtype=np.uint8) * 128  # Below 800x600
    cv2.putText(low_res_img, "LOW RES", (150, 240), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
    cv2.imwrite(str(test_dir / "low_res.jpg"), low_res_img)
    print("  ✓ Created low_res.jpg")
    
    # 6. Low contrast image
    low_contrast_img = np.ones((1080, 1920, 3), dtype=np.uint8) * 128
    # Add very slight noise (low std dev = low contrast)
    noise = np.random.normal(0, 5, low_contrast_img.shape).astype(np.uint8)
    low_contrast_img = cv2.add(low_contrast_img, noise)
    cv2.putText(low_contrast_img, "LOW CONTRAST", (600, 540), cv2.FONT_HERSHEY_SIMPLEX, 2, (135, 135, 135), 3)
    cv2.imwrite(str(test_dir / "low_contrast.jpg"), low_contrast_img)
    print("  ✓ Created low_contrast.jpg")
    
    print(f"\nTest images created in {test_dir}/")
    return test_dir


def test_image(grader: PhotoGrader, image_path: str):
    """Test a single image and print detailed results"""
    print(f"\n{'='*70}")
    print(f"Testing: {image_path}")
    print('='*70)
    
    try:
        result = grader.grade_image(image_path)
        
        # Print overall result
        print(f"\n{result}")
        
        # Print detailed metrics
        print(f"\n{'Metric':<20} {'Score':<10} {'Status':<10} {'Raw Value'}")
        print('-'*70)
        
        for metric_name, metric_data in result.details.items():
            score = metric_data['score']
            status = "✅ PASS" if metric_data['pass'] else "❌ FAIL"
            raw = metric_data.get('raw_value', 'N/A')
            
            if metric_data.get('skipped'):
                status = "⏭️  SKIP"
            
            print(f"{metric_name:<20} {score:>6.1f}/100  {status:<10} {str(raw)[:40]}")
        
    except Exception as e:
        print(f"❌ Error: {e}")
        import traceback
        traceback.print_exc()


def main():
    print("🎯 Mira Photo Grading System - Test Suite\n")
    
    # Initialize grader
    grader = PhotoGrader()
    print("✓ PhotoGrader initialized")
    print(f"✓ Configuration validated (weights sum to {sum(grader.config.WEIGHTS.values())})\n")
    
    # Check if image paths provided
    if len(sys.argv) > 1:
        # Test provided images
        for img_path in sys.argv[1:]:
            if Path(img_path).exists():
                test_image(grader, img_path)
            else:
                print(f"❌ Image not found: {img_path}")
    else:
        # Create and test synthetic images
        print("No images provided. Creating test images...\n")
        test_dir = create_test_images()
        
        print("\n" + "="*70)
        print("TESTING SYNTHETIC IMAGES")
        print("="*70)
        
        # Test all created images
        test_images = sorted(test_dir.glob("*.jpg"))
        for img_path in test_images:
            test_image(grader, str(img_path))
        
        print("\n" + "="*70)
        print("SUMMARY")
        print("="*70)
        print(f"Tested {len(test_images)} images")
        print("\nExpected results:")
        print("  ✅ good.jpg - Should PASS with high score")
        print("  ❌ blurry.jpg - Should FAIL (blur)")
        print("  ❌ dark.jpg - Should FAIL (lighting)")
        print("  ❌ bright.jpg - Should FAIL (lighting)")
        print("  ❌ low_res.jpg - Should FAIL (resolution)")
        print("  ❌ low_contrast.jpg - Should FAIL (lighting/contrast)")


if __name__ == "__main__":
    main()
