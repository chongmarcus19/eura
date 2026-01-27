"""
Configuration for photo grading metrics and thresholds
"""

class GradingConfig:
    """Centralized configuration for all grading parameters"""
    
    # Metric Weights (must sum to 1.0)
    # PHASE 2: Content-agnostic photo grading (image quality only)
    # Visibility, recognition, and completeness moved to segmentation pipeline
    WEIGHTS = {
        "blur": 0.50,        # Is image sharp? (increased from 0.20)
        "lighting": 0.30,    # Is image well-lit? (increased from 0.15)
        "resolution": 0.20,  # Is image high-res? (increased from 0.10)
        # Removed: visibility (now in segmentation)
        # Removed: recognition (now in segmentation)
        # Removed: completeness (now in segmentation)
    }
    
    # Legacy weights (for backward compatibility if needed)
    WEIGHTS_LEGACY = {
        "blur": 0.20,
        "lighting": 0.15,
        "visibility": 0.25,
        "recognition": 0.20,
        "resolution": 0.10,
        "completeness": 0.10
    }
    
    # Overall Pass/Fail Thresholds
    SCORE_THRESHOLDS = {
        "excellent": 85,
        "good": 70,
        "acceptable": 55,
        "poor": 0
    }
    
    # Blur Detection Thresholds
    BLUR_THRESHOLD = 20  # Laplacian variance minimum (lowered for real photos)
    BLUR_OPTIMAL = 150   # Target variance for scoring
    
    # Lighting Quality Thresholds
    LIGHTING_MIN = 25      # Minimum mean brightness
    LIGHTING_MAX = 245     # Maximum mean brightness (increased for bright backgrounds)
    LIGHTING_OPTIMAL = 120 # Target brightness
    LIGHTING_CONTRAST_MIN = 15  # Minimum std deviation (lowered for even lighting)
    
    # Resolution Thresholds
    RESOLUTION_MIN_WIDTH = 800
    RESOLUTION_MIN_HEIGHT = 600
    RESOLUTION_OPTIMAL_AREA = 1920 * 1080  # Full HD
    
    # Person Visibility Thresholds (for full-body outfit photos)
    VISIBILITY_MIN = 0.06   # 6% minimum (accommodates product photos and lifestyle shots)
    VISIBILITY_MAX = 0.60   # 60% max (allows full-body with context)
    VISIBILITY_OPTIMAL = 0.30  # 30% is ideal for full-body outfit shots
    
    # PHASE 1: Segmentation-Specific Threshold (lower for small items)
    # Used during clothing extraction, separate from photo quality assessment
    VISIBILITY_MIN_SEGMENTATION = 0.03  # 3% minimum for segmentation (allows shorts, shoes)
    
    # PHASE 3: Item-Type-Specific Visibility Thresholds
    # Applied during segmentation based on hierarchical classification
    # Format: category → subcategory → threshold (as fraction of frame)
    VISIBILITY_THRESHOLDS = {
        'upper_clothes': {
            'outerwear': 0.05,   # Jackets are larger
            'shirts': 0.04,      # Dress shirts and button-downs
            'tees': 0.04,        # T-shirts
            'tanks': 0.03,       # Tank tops (smaller coverage)
            'knitwear': 0.05     # Sweaters, hoodies
        },
        'pants': {
            'formal': 0.06,      # Full-length dress pants
            'casual': 0.06,      # Jeans, chinos
            'athletic': 0.05,    # Joggers, sweatpants
            'shorts': 0.03       # ✅ Shorts get lower threshold (fixes green_runner.jpg)
        },
        'dresses': {
            'casual': 0.05,      # Sundresses
            'formal': 0.06,      # Evening dresses
            'work': 0.05         # Work dresses
        },
        'skirts': {
            'casual': 0.04,      # Casual skirts
            'formal': 0.04       # Pencil skirts
        },
        'shoes': {
            'athletic': 0.02,    # Sneakers (small in frame)
            'casual': 0.02,      # Loafers, sandals
            'formal': 0.02,      # Dress shoes
            'boots': 0.03        # Boots (slightly larger)
        },
        'accessories': 0.01,     # Very small items (not subcategorized)
        'bags': 0.03             # Handbags, backpacks (not subcategorized)
    }
    
    # Minimum threshold floor (prevent false positives from noise)
    VISIBILITY_ABSOLUTE_MIN = 0.01  # 1% minimum regardless of item type
    
    # PHASE 2: Confidence Weighting Factor
    # Weighted score = raw_coverage * (detection_confidence ** CONFIDENCE_WEIGHT_POWER)
    # Higher power = more emphasis on confidence
    CONFIDENCE_WEIGHT_POWER = 1.0  # Linear weighting (can tune to 0.5-2.0)
    
    # Recognition Confidence Thresholds
    RECOGNITION_CONFIDENCE_MIN = 0.70  # 70% minimum confidence
    
    # Completeness Thresholds (mask-based edge detection)
    # Edge detection now resolution-aware (0.5% of shorter dimension, min 5px)
    COMPLETENESS_EDGE_THRESHOLD_PERCENT = 0.005  # 0.5% of shorter dimension
    COMPLETENESS_EDGE_THRESHOLD_MIN = 5          # minimum 5 pixels
    
    # Truncation scoring thresholds
    COMPLETENESS_TRUNCATION_ACCEPT = 0.30        # <30% truncation score = accept
    COMPLETENESS_TRUNCATION_REJECT = 0.70        # >70% truncation score = reject
    # Between 30-70% = uncertain (for now, reject; later can add user confirmation)
    
    # Edge coverage calculation (bbox-relative, not full image)
    COMPLETENESS_EDGE_COVERAGE_THRESHOLD = 0.50  # 50% of bbox span at edge
    
    # Perimeter touch threshold (helps distinguish tiny touch vs true cut)
    COMPLETENESS_PERIMETER_TOUCH_MIN = 0.10      # 10% of perimeter touching edge
    
    # Left/right asymmetry threshold (one side vs both sides touching)
    COMPLETENESS_SIDE_ASYMMETRY_MAX = 0.30       # if one side >30% more coverage, suspicious
    
    # Performance Targets
    TARGET_GRADING_TIME_MS = 500
    MAX_CAROUSEL_PHOTOS = 10
    
    # Model Paths (will be used when YOLO is added)
    YOLO_MODEL = "yolov8n-seg"  # nano with segmentation
    FASHIONCLIP_MODEL = "fashion-clip"
    
    @classmethod
    def validate(cls):
        """Validate that weights sum to 1.0"""
        total = sum(cls.WEIGHTS.values())
        assert abs(total - 1.0) < 0.01, f"Weights must sum to 1.0, got {total}"
