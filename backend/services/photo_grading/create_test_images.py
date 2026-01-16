#!/usr/bin/env python3
"""
Create realistic test images for photo grading
"""

import cv2
import numpy as np
from pathlib import Path


def create_realistic_test_images():
    """Create test images that better simulate real-world photos"""
    test_dir = Path("test_images")
    test_dir.mkdir(exist_ok=True)
    
    print("Creating realistic test images...\n")
    
    # 1. Good quality - add texture
    good_img = np.random.randint(80, 180, (1080, 1920, 3), dtype=np.uint8)
    # Add some structure
    for i in range(0, 1920, 100):
        cv2.rectangle(good_img, (i, 0), (i+50, 1080), (100+i//20, 120, 140), -1)
    cv2.putText(good_img, "GOOD QUALITY", (600, 540), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 4)
    cv2.imwrite(str(test_dir / "1_good.jpg"), good_img)
    print("  ✓ Created 1_good.jpg (should PASS)")
    
    # 2. Blurry - start with texture then blur heavily
    blurry_base = np.random.randint(60, 200, (1080, 1920, 3), dtype=np.uint8)
    for i in range(0, 1920, 80):
        cv2.line(blurry_base, (i, 0), (i, 1080), (100, 100, 100), 2)
    cv2.putText(blurry_base, "BLURRY", (650, 540), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 4)
    blurry_img = cv2.GaussianBlur(blurry_base, (51, 51), 30)
    cv2.imwrite(str(test_dir / "2_blurry.jpg"), blurry_img)
    print("  ✓ Created 2_blurry.jpg (should FAIL - blur)")
    
    # 3. Dark - varied but low brightness
    dark_img = np.random.randint(5, 40, (1080, 1920, 3), dtype=np.uint8)
    cv2.circle(dark_img, (960, 540), 300, (30, 30, 30), -1)
    cv2.putText(dark_img, "DARK", (700, 540), cv2.FONT_HERSHEY_SIMPLEX, 2, (50, 50, 50), 3)
    cv2.imwrite(str(test_dir / "3_dark.jpg"), dark_img)
    print("  ✓ Created 3_dark.jpg (should FAIL - too dark)")
    
    # 4. Bright - varied but high brightness
    bright_img = np.random.randint(210, 250, (1080, 1920, 3), dtype=np.uint8)
    cv2.circle(bright_img, (960, 540), 300, (235, 235, 235), -1)
    cv2.putText(bright_img, "BRIGHT", (650, 540), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 3)
    cv2.imwrite(str(test_dir / "4_bright.jpg"), bright_img)
    print("  ✓ Created 4_bright.jpg (should FAIL - too bright)")
    
    # 5. Low resolution
    low_res_base = np.random.randint(70, 190, (480, 640, 3), dtype=np.uint8)
    cv2.rectangle(low_res_base, (50, 50), (590, 430), (120, 120, 120), -1)
    cv2.putText(low_res_base, "LOW RES", (120, 260), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 3)
    cv2.imwrite(str(test_dir / "5_low_res.jpg"), low_res_base)
    print("  ✓ Created 5_low_res.jpg (should FAIL - resolution)")
    
    # 6. Low contrast - narrow brightness range
    base_brightness = 128
    low_contrast = np.random.randint(base_brightness-10, base_brightness+10, (1080, 1920, 3), dtype=np.uint8)
    cv2.putText(low_contrast, "LOW CONTRAST", (500, 540), cv2.FONT_HERSHEY_SIMPLEX, 2, (135, 135, 135), 3)
    cv2.imwrite(str(test_dir / "6_low_contrast.jpg"), low_contrast)
    print("  ✓ Created 6_low_contrast.jpg (should FAIL - low contrast)")
    
    # 7. Perfect quality image
    perfect = np.random.randint(60, 200, (1080, 1920, 3), dtype=np.uint8)
    # Add lots of detail and structure
    for i in range(0, 1920, 50):
        for j in range(0, 1080, 50):
            color = (60 + (i+j)%140, 80 + (i*2+j)%130, 100 + (i+j*2)%120)
            cv2.rectangle(perfect, (i, j), (i+40, j+40), color, -1)
    cv2.putText(perfect, "PERFECT", (650, 540), cv2.FONT_HERSHEY_SIMPLEX, 3, (255, 255, 255), 5)
    cv2.imwrite(str(test_dir / "7_perfect.jpg"), perfect)
    print("  ✓ Created 7_perfect.jpg (should PASS with high score)")
    
    print(f"\n✓ All test images created in {test_dir}/")
    print("\nYou can now test with: python3 test_grader.py test_images/*.jpg")


if __name__ == "__main__":
    create_realistic_test_images()
