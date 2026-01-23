"""
Real-world test of segmentation improvements.
Tests actual images to see if shorts/small items are now detected.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from services.computer_vision.clothing_segmentor import ClothingSegmentor
from services.photo_grading.config import GradingConfig
from PIL import Image
import numpy as np

def test_image(image_path: str, expected_items: list):
    """Test segmentation on a real image."""
    print(f"\n{'='*80}")
    print(f"Testing: {Path(image_path).name}")
    print(f"Expected to detect: {', '.join(expected_items)}")
    print(f"{'='*80}")
    
    # Load image
    img = Image.open(image_path)
    
    # Create segmentor
    segmentor = ClothingSegmentor()
    
    # Run segmentation
    original_img, seg_map, colored_seg = segmentor.segment_clothing(image_path)
    
    # Extract items (NEW: with confidence weighting and structured rejections)
    output_dir = Path(__file__).parent / "test_segmentation_output"
    result = segmentor.extract_clothing_items(
        original_image=original_img,
        segmentation_map=seg_map,
        output_dir=str(output_dir)
    )
    
    extracted = result.get('extracted_items', [])
    rejected = result.get('rejected_items', [])
    
    print(f"\n📊 RESULTS:")
    print(f"   ✅ Extracted: {len(extracted)} items")
    print(f"   ❌ Rejected: {len(rejected)} items")
    
    print(f"\n✅ EXTRACTED ITEMS:")
    for i, item in enumerate(extracted, 1):
        print(f"   {i}. {item['label']} (class {item['class_id']})")
        print(f"      - Category: {item['category']}/{item.get('subcategory', 'default')}")
        print(f"      - Coverage: {item['coverage']:.2%}")
        print(f"      - Weighted score: {item['weighted_score']:.2%}")
    
    if rejected:
        print(f"\n❌ REJECTED ITEMS (with structured metadata):")
        for i, rej in enumerate(rejected, 1):
            print(f"   {i}. {rej['segformer_label']} (class {rej['segformer_class_id']})")
            print(f"      - Reason: {rej['rejection_reason']}")
            metrics = rej['metrics']
            print(f"      - Raw coverage: {metrics['raw_coverage']:.2%}")
            print(f"      - Confidence: {metrics['detection_confidence']:.1%}")
            print(f"      - Weighted score: {metrics['weighted_score']:.2%}")
            print(f"      - Threshold used: {metrics['threshold_used']:.2%}")
            print(f"      - Threshold difference: {metrics['threshold_difference']:.2%}")
            if rej['recommendations']:
                print(f"      - Recommendations: {rej['recommendations'][0]}")
    
    # Verify expectations
    extracted_labels = [item['label'] for item in extracted]
    print(f"\n🎯 EXPECTATION CHECK:")
    for expected in expected_items:
        found = any(expected.lower() in label.lower() for label in extracted_labels)
        status = "✅" if found else "❌"
        print(f"   {status} {expected}: {'DETECTED' if found else 'NOT DETECTED'}")
    
    return extracted, rejected


if __name__ == "__main__":
    print("="*80)
    print("SEGMENTATION IMPROVEMENTS TEST - REAL IMAGES")
    print("="*80)
    print("\nTesting 3 phases:")
    print("  Phase 1: 3% segmentation threshold (vs old 6%)")
    print("  Phase 2: Confidence-weighted visibility scoring")
    print("  Phase 3: Item-type-specific thresholds")
    print("\nKey thresholds from config:")
    print(f"  - General segmentation min: {GradingConfig.VISIBILITY_MIN_SEGMENTATION:.1%}")
    print(f"  - Shorts threshold: {GradingConfig.VISIBILITY_THRESHOLDS['pants']['shorts']:.1%}")
    print(f"  - Shoes threshold: {GradingConfig.VISIBILITY_THRESHOLDS['shoes']['athletic']:.1%}")
    
    # Find image directories
    testing_dir = Path(__file__).parent.parent / "testing_images"
    clothing_images_dir = Path(__file__).parent / "data" / "clothing_images"
    
    # Test 1: green_runner.jpg - Has shorts that were rejected at 3.59%
    print("\n" + "="*80)
    print("TEST 1: green_runner.jpg (THE ORIGINAL PROBLEM)")
    print("Expected: Shorts at ~3.59% coverage should NOW be detected")
    print("="*80)
    green_runner_path = clothing_images_dir / "green_runner.jpg"
    if not green_runner_path.exists():
        print(f"⚠️  green_runner.jpg not found at {green_runner_path}, skipping...")
        extracted1, rejected1 = [], []
    else:
        extracted1, rejected1 = test_image(
            str(green_runner_path),
            expected_items=["Upper-clothes", "Pants"]  # Pants = shorts in SegFormer
        )
    
    # Test 2: An athletic outfit with small items
    print("\n" + "="*80)
    print("TEST 2: green_fit.jpg (Athletic wear)")
    print("Expected: Athletic clothing with potentially small coverage")
    print("="*80)
    extracted2, rejected2 = test_image(
        str(testing_dir / "green_fit.jpg"),
        expected_items=["Upper-clothes", "Pants"]
    )
    
    # Test 3: Another fit check
    print("\n" + "="*80)
    print("TEST 3: brown_fit.jpg")
    print("="*80)
    extracted3, rejected3 = test_image(
        str(testing_dir / "brown_fit.jpg"),
        expected_items=["Upper-clothes", "Pants"]
    )
    
    # Summary
    print("\n" + "="*80)
    print("SUMMARY")
    print("="*80)
    total_extracted = len(extracted1) + len(extracted2) + len(extracted3)
    total_rejected = len(rejected1) + len(rejected2) + len(rejected3)
    
    print(f"Total extracted: {total_extracted} items")
    print(f"Total rejected: {total_rejected} items")
    print(f"\n✅ Key improvement: Items are now evaluated with:")
    print(f"   - Confidence weighting (high confidence = pass with lower coverage)")
    print(f"   - Item-specific thresholds (shorts 3%, pants 6%, shoes 2%)")
    print(f"   - Structured rejection data (know WHY items were rejected)")
    
    if total_rejected > 0:
        print(f"\n📊 Rejection analytics available for all {total_rejected} rejected items")
        print(f"   (Can be used for A/B testing, threshold tuning, user feedback)")
