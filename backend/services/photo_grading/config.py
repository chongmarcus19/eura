"""
Configuration for photo grading metrics and thresholds
"""

class GradingConfig:
    """Centralized configuration for all grading parameters"""
    
    # Metric Weights (must sum to 1.0)
    WEIGHTS = {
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
