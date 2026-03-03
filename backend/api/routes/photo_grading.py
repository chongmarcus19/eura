"""
Photo Grading API Routes

Provides endpoints for grading photos using computer vision metrics.
Used primarily for testing and tuning grading thresholds before mobile deployment.
"""

import base64
import io
import logging
from typing import Optional, Dict, Any

import numpy as np
from PIL import Image
from fastapi import APIRouter, HTTPException, File, UploadFile, Form, Depends
from pydantic import BaseModel, Field

from services.photo_grading import PhotoGrader, GradingConfig
from api.auth import get_current_user

logger = logging.getLogger(__name__)

# Try to import person detector for YOLO-based metrics
try:
    from services.computer_vision.person_detector import PersonSegmentor
    DETECTOR_AVAILABLE = True
    logger.info("✅ Person detector available - will run full grading with detection metrics")
except Exception as e:
    DETECTOR_AVAILABLE = False
    logger.warning(f"⚠️ Person detector not available - will skip detection-based metrics: {e}")

router = APIRouter(
    prefix="/api/v1/photo-grading",
    tags=["photo-grading"]
)


# Request/Response Models
class GradePhotoRequest(BaseModel):
    """Request model for grading a photo"""
    image: str = Field(..., description="Base64 encoded image")
    is_reference: bool = Field(default=False, description="Whether this is a reference photo (not added to closet)")
    custom_weights: Optional[Dict[str, float]] = Field(
        default=None,
        description="Custom metric weights (must sum to 1.0)"
    )
    config_overrides: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Optional configuration overrides for thresholds"
    )


class MetricResult(BaseModel):
    """Individual metric result"""
    name: str
    value: Optional[float]
    score: Optional[float]  # Individual metric score (0-100)
    passed: bool
    threshold: Optional[float]
    message: str


class GradePhotoResponse(BaseModel):
    """Response model for photo grading"""
    score: float
    passed: bool
    metrics: Dict[str, MetricResult]
    thumbnail: str  # Base64 encoded thumbnail
    timestamp: str
    is_reference: bool
    config_used: Dict[str, Any]


def decode_base64_image(base64_str: str) -> np.ndarray:
    """
    Decode base64 string to numpy array image.
    
    Args:
        base64_str: Base64 encoded image (with or without data URI prefix)
        
    Returns:
        numpy array in BGR format (OpenCV compatible)
        
    Raises:
        ValueError: If image cannot be decoded
    """
    try:
        # Remove data URI prefix if present
        if ',' in base64_str:
            base64_str = base64_str.split(',', 1)[1]
        
        # Decode base64
        image_bytes = base64.b64decode(base64_str)
        
        # Convert to PIL Image
        pil_image = Image.open(io.BytesIO(image_bytes))
        
        # Convert to RGB if needed
        if pil_image.mode != 'RGB':
            pil_image = pil_image.convert('RGB')
        
        # Convert to numpy array (RGB)
        image_array = np.array(pil_image)
        
        # Convert RGB to BGR for OpenCV
        image_bgr = image_array[:, :, ::-1].copy()
        
        return image_bgr
    except Exception as e:
        raise ValueError(f"Failed to decode image: {str(e)}")


def encode_image_to_base64(image: np.ndarray, max_size: tuple = (200, 200)) -> str:
    """
    Encode numpy array image to base64 thumbnail.
    
    Args:
        image: Image as numpy array (BGR format)
        max_size: Maximum thumbnail size (width, height)
        
    Returns:
        Base64 encoded JPEG thumbnail with data URI prefix
    """
    try:
        # Convert BGR to RGB
        image_rgb = image[:, :, ::-1].copy()
        
        # Convert to PIL Image
        pil_image = Image.fromarray(image_rgb)
        
        # Create thumbnail
        pil_image.thumbnail(max_size, Image.Resampling.LANCZOS)
        
        # Encode to JPEG
        buffer = io.BytesIO()
        pil_image.save(buffer, format='JPEG', quality=85)
        
        # Encode to base64
        image_base64 = base64.b64encode(buffer.getvalue()).decode('utf-8')
        
        return f"data:image/jpeg;base64,{image_base64}"
    except Exception as e:
        logger.error(f"Failed to encode thumbnail: {e}")
        return ""


@router.post("/grade", response_model=GradePhotoResponse)
async def grade_photo(request: GradePhotoRequest, current_user: dict = Depends(get_current_user)):
    """
    Grade a photo using computer vision metrics.
    
    Returns scores for blur, lighting, resolution, and (when available) 
    visibility, recognition, and completeness.
    
    Args:
        request: Photo grading request with base64 image and optional config overrides
        
    Returns:
        Grading results with individual metric scores and overall pass/fail
        
    Raises:
        HTTPException: If image cannot be decoded or grading fails
    """
    try:
        # Decode image
        try:
            image = decode_base64_image(request.image)
        except ValueError as e:
            logger.error(f"Image decode failed: {e}")
            raise HTTPException(status_code=400, detail="Failed to decode image")
        
        # Create grading config with overrides if provided
        config = GradingConfig()
        
        # Apply custom weights if provided
        if request.custom_weights:
            # Validate weights sum to approximately 1.0
            weight_sum = sum(request.custom_weights.values())
            if not (0.99 <= weight_sum <= 1.01):  # Allow small floating point error
                raise HTTPException(
                    status_code=400, 
                    detail=f"Custom weights must sum to 1.0 (got {weight_sum})"
                )
            config.WEIGHTS = request.custom_weights.copy()
        
        if request.config_overrides:
            # Apply overrides
            for key, value in request.config_overrides.items():
                if hasattr(config, key):
                    setattr(config, key, value)
            # Re-validate after overrides
            config.validate()
        
        # Try to get detection data if detector is available
        detection_data = None
        if DETECTOR_AVAILABLE:
            try:
                detector = PersonSegmentor(confidence_threshold=0.5)
                detections = detector.segment_array(image)
                
                if detections['num_detections'] > 0:
                    # Use first/best detection
                    bbox = detections['boxes'][0] if len(detections['boxes']) > 0 else None
                    mask = detections['masks'][0] if len(detections['masks']) > 0 else None
                    confidence = detections['scores'][0] if len(detections['scores']) > 0 else 0
                    
                    detection_data = {
                        'bbox': tuple(bbox) if bbox is not None else None,
                        'confidence': float(confidence),
                        'mask': mask
                    }
                    logger.info(f"Person detected with confidence: {confidence:.2f}")
                else:
                    logger.info("No person detected in image")
            except Exception as e:
                logger.warning(f"Person detection failed: {e}")
        
        # Grade the image
        grader = PhotoGrader(config)
        result = grader.grade_image(image, detection_data=detection_data)
        
        # Format metrics for response (from details dict)
        metrics = {}
        for metric_name, metric_data in result.details.items():
            # Extract metric info from details dict
            passed = metric_data.get("passed", metric_data.get("pass", False))
            skipped = metric_data.get("skipped", False)
            raw_value = metric_data.get("raw_value", metric_data.get("value"))
            score = metric_data.get("score")  # Individual metric score
            threshold = metric_data.get("threshold")
            message = metric_data.get("message", metric_data.get("feedback", ""))
            
            # Convert raw_value to float if it's a dict (for metrics like lighting)
            if isinstance(raw_value, dict):
                # For complex metrics, just use the score as the display value
                display_value = score
            elif isinstance(raw_value, (int, float)):
                display_value = float(raw_value)
            else:
                display_value = None
            
            metrics[metric_name] = MetricResult(
                name=metric_name,
                value=display_value,
                score=score,
                passed=passed if not skipped else True,  # Skipped metrics don't fail
                threshold=threshold,
                message=message or ""  # Provide empty string if None
            )
        
        # Generate thumbnail
        thumbnail = encode_image_to_base64(image)
        
        # Get timestamp
        import datetime
        timestamp = datetime.datetime.now().isoformat()
        
        # Get config as dict
        config_dict = {
            "blur_threshold": config.BLUR_THRESHOLD,
            "lighting_min": config.LIGHTING_MIN,
            "lighting_max": config.LIGHTING_MAX,
            "lighting_contrast_min": config.LIGHTING_CONTRAST_MIN,
            "resolution_min_width": config.RESOLUTION_MIN_WIDTH,
            "resolution_min_height": config.RESOLUTION_MIN_HEIGHT,
            "visibility_min": config.VISIBILITY_MIN,
            "visibility_max": config.VISIBILITY_MAX,
            "recognition_confidence_min": config.RECOGNITION_CONFIDENCE_MIN,
            "completeness_edge_buffer": config.COMPLETENESS_EDGE_THRESHOLD_PERCENT,
            "weights": config.WEIGHTS
        }
        
        return GradePhotoResponse(
            score=result.overall_score,
            passed=result.pass_grade,
            metrics=metrics,
            thumbnail=thumbnail,
            timestamp=timestamp,
            is_reference=request.is_reference,
            config_used=config_dict
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Photo grading failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Photo grading failed. Please try again.")


@router.post("/grade-upload", response_model=GradePhotoResponse)
async def grade_uploaded_file(
    file: UploadFile = File(...),
    is_reference: bool = Form(False),
    current_user: dict = Depends(get_current_user),
):
    """
    Grade an uploaded photo file.
    
    Alternative endpoint that accepts file upload instead of base64.
    Useful for testing with file uploads from HTML forms.
    
    Args:
        file: Uploaded image file
        is_reference: Whether this is a reference photo
        
    Returns:
        Grading results with individual metric scores
        
    Raises:
        HTTPException: If file cannot be processed
    """
    try:
        # Read file content
        content = await file.read()
        
        # Convert to base64
        base64_str = base64.b64encode(content).decode('utf-8')
        
        # Create request and use main grading endpoint
        request = GradePhotoRequest(
            image=base64_str,
            is_reference=is_reference
        )
        
        return await grade_photo(request)
        
    except Exception as e:
        logger.error(f"File upload grading failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="File upload grading failed. Please try again.")


@router.get("/config")
async def get_config(current_user: dict = Depends(get_current_user)):
    """
    Get current grading configuration.
    
    Returns default thresholds and weights for all metrics.
    Useful for populating threshold adjustment UI.
    
    Returns:
        Current grading configuration
    """
    config = GradingConfig()
    return {
        "blur_threshold": config.BLUR_THRESHOLD,
        "lighting_min": config.LIGHTING_MIN,
        "lighting_max": config.LIGHTING_MAX,
        "lighting_contrast_min": config.LIGHTING_CONTRAST_MIN,
        "resolution_min_width": config.RESOLUTION_MIN_WIDTH,
        "resolution_min_height": config.RESOLUTION_MIN_HEIGHT,
        "visibility_min": config.VISIBILITY_MIN,
        "visibility_max": config.VISIBILITY_MAX,
        "recognition_confidence_min": config.RECOGNITION_CONFIDENCE_MIN,
        "completeness_edge_buffer": config.COMPLETENESS_EDGE_THRESHOLD,
        "weights": config.WEIGHTS
    }
