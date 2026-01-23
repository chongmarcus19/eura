"""
Main Photo Grader - Orchestrates all quality metrics
"""

import cv2
import numpy as np
import time
from typing import Dict, Optional, Union
from dataclasses import dataclass, field

try:
    from .config import GradingConfig
    from .metrics import (
        check_blur,
        check_lighting,
        check_resolution,
        check_visibility,
        check_recognition,
        check_completeness
    )
except ImportError:
    from services.photo_grading.config import GradingConfig
    from services.photo_grading.metrics import (
        check_blur,
        check_lighting,
        check_resolution,
        check_visibility,
        check_recognition,
        check_completeness
    )


@dataclass
class GradingResult:
    """Result from grading a photo"""
    pass_grade: bool
    overall_score: float
    feedback: Optional[str]
    processing_time_ms: float
    details: Dict[str, Dict] = field(default_factory=dict)
    
    def __str__(self):
        status = "✅ PASS" if self.pass_grade else "❌ FAIL"
        score_display = f"{self.overall_score:.1f}/100"
        time_display = f"{self.processing_time_ms:.0f}ms"
        
        result = f"{status} | Score: {score_display} | Time: {time_display}"
        if self.feedback:
            result += f"\nFeedback: {self.feedback}"
        
        return result


class PhotoGrader:
    """
    Main grading system for photo quality assessment.
    
    Implements fail-fast pipeline:
    1. Check cheap metrics first (blur, lighting, resolution)
    2. Only run expensive AI if basics pass
    3. Calculate weighted final score
    """
    
    def __init__(self, config: Optional[GradingConfig] = None):
        """
        Initialize grader with configuration.
        
        Args:
            config: Optional custom config, defaults to GradingConfig
        """
        self.config = config or GradingConfig()
        self.config.validate()
        
    def grade_image(
        self, 
        image: Union[str, np.ndarray],
        detection_data: Optional[Dict] = None
    ) -> GradingResult:
        """
        Grade a single image for quality.
        
        Args:
            image: Path to image file OR numpy array (BGR format)
            detection_data: Optional dict with YOLO results:
                - mask: segmentation mask
                - confidence: detection confidence
                - bbox: bounding box (x1, y1, x2, y2)
        
        Returns:
            GradingResult with pass/fail, score, and feedback
        """
        start_time = time.time()
        
        # Load image if path provided
        if isinstance(image, str):
            img = cv2.imread(image)
            if img is None:
                raise ValueError(f"Could not load image from {image}")
        else:
            img = image
        
        details = {}
        
        # PHASE 1: Cheap metrics (fail-fast)
        # If any of these fail, exit early without running expensive AI
        
        # 1. Blur check (~10ms)
        blur_result = check_blur(img)
        details['blur'] = blur_result
        if not blur_result["pass"]:
            elapsed = (time.time() - start_time) * 1000
            return GradingResult(
                pass_grade=False,
                overall_score=blur_result["score"],
                feedback=blur_result["feedback"],
                processing_time_ms=elapsed,
                details=details
            )
        
        # 2. Lighting check (~15ms)
        lighting_result = check_lighting(img)
        details['lighting'] = lighting_result
        if not lighting_result["pass"]:
            elapsed = (time.time() - start_time) * 1000
            return GradingResult(
                pass_grade=False,
                overall_score=lighting_result["score"],
                feedback=lighting_result["feedback"],
                processing_time_ms=elapsed,
                details=details
            )
        
        # 3. Resolution check (~1ms)
        resolution_result = check_resolution(img)
        details['resolution'] = resolution_result
        if not resolution_result["pass"]:
            elapsed = (time.time() - start_time) * 1000
            return GradingResult(
                pass_grade=False,
                overall_score=resolution_result["score"],
                feedback=resolution_result["feedback"],
                processing_time_ms=elapsed,
                details=details
            )
        
        # PHASE 2: AI-based metrics (only if basics passed)
        # These require YOLO detection data
        
        detection_data = detection_data or {}
        
        # 4. Visibility check (requires YOLO mask)
        visibility_result = check_visibility(
            detection_data.get('mask'),
            img.shape[:2]
        )
        details['visibility'] = visibility_result
        if not visibility_result.get("skipped") and not visibility_result["pass"]:
            elapsed = (time.time() - start_time) * 1000
            return GradingResult(
                pass_grade=False,
                overall_score=visibility_result["score"],
                feedback=visibility_result["feedback"],
                processing_time_ms=elapsed,
                details=details
            )
        
        # 5. Recognition confidence (requires YOLO confidence)
        recognition_result = check_recognition(
            detection_data.get('confidence')
        )
        details['recognition'] = recognition_result
        if not recognition_result.get("skipped") and not recognition_result["pass"]:
            elapsed = (time.time() - start_time) * 1000
            return GradingResult(
                pass_grade=False,
                overall_score=recognition_result["score"],
                feedback=recognition_result["feedback"],
                processing_time_ms=elapsed,
                details=details
            )
        
        # 6. Completeness check (requires YOLO mask)
        completeness_result = check_completeness(
            detection_data.get('mask'),
            img.shape[:2]
        )
        details['completeness'] = completeness_result
        if not completeness_result.get("skipped") and not completeness_result["pass"]:
            elapsed = (time.time() - start_time) * 1000
            return GradingResult(
                pass_grade=False,
                overall_score=completeness_result["score"],
                feedback=completeness_result["feedback"],
                processing_time_ms=elapsed,
                details=details
            )
        
        # PHASE 3: Calculate weighted final score
        final_score = self._calculate_final_score(details)
        
        # Determine pass/fail based on threshold
        pass_grade = final_score >= self.config.SCORE_THRESHOLDS["acceptable"]
        
        # Generate feedback if failed
        feedback = None
        if not pass_grade:
            feedback = "Photo quality below acceptable threshold"
        
        elapsed = (time.time() - start_time) * 1000
        
        return GradingResult(
            pass_grade=pass_grade,
            overall_score=final_score,
            feedback=feedback,
            processing_time_ms=elapsed,
            details=details
        )
    
    def _calculate_final_score(self, details: Dict) -> float:
        """
        Calculate weighted final score from individual metrics.
        
        If a metric was skipped (YOLO not available), redistribute its weight.
        """
        total_score = 0.0
        active_weight = 0.0
        
        for metric_name, weight in self.config.WEIGHTS.items():
            if metric_name in details:
                metric_result = details[metric_name]
                
                # Skip metrics that weren't evaluated (YOLO not available)
                if metric_result.get("skipped"):
                    continue
                
                total_score += metric_result["score"] * weight
                active_weight += weight
        
        # Normalize score by active weights
        if active_weight > 0:
            final_score = total_score / active_weight
        else:
            final_score = 0.0
        
        return final_score
    
    def grade_batch(self, images: list) -> list[GradingResult]:
        """
        Grade multiple images.
        
        Args:
            images: List of image paths or numpy arrays
            
        Returns:
            List of GradingResult objects
        """
        results = []
        for img in images:
            result = self.grade_image(img)
            results.append(result)
        return results
