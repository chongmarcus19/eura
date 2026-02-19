"""
Selfie quality grader for color palette analysis.

Validates selfie suitability BEFORE sending to the expensive color analysis LLM call.
Uses lightweight deterministic checks (~50ms).

Tiered design:
  RED    — Unanalyzable (too small, no face). Hard reject, no LLM call.
  YELLOW — Analyzable but degraded (color cast, dim/bright). Run LLM with
           confidence penalty, force dual palette, show quality warning +
           "retake for better results" nudge.
  GREEN  — Clean. Normal analysis flow.

Only RED blocks the LLM call. Everything else gets analyzed.
"""

import io
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

import numpy as np
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)


# --- Enums ---

class SelfieTier(str, Enum):
    RED = "red"        # Unanalyzable — hard reject
    YELLOW = "yellow"  # Analyzable with reduced confidence
    GREEN = "green"    # Clean


class SelfieIssue(str, Enum):
    """Specific quality issue detected."""
    TOO_SMALL = "too_small"
    TOO_DARK = "too_dark"
    TOO_BRIGHT = "too_bright"
    VERY_DARK = "very_dark"
    VERY_BRIGHT = "very_bright"
    HEAVY_COLOR_CAST = "heavy_color_cast"
    MODERATE_COLOR_CAST = "moderate_color_cast"
    NO_FACE_DETECTED = "no_face_detected"
    MULTIPLE_FACES = "multiple_faces"
    FACE_TOO_SMALL = "face_too_small"
    FACE_OCCLUDED = "face_occluded"


@dataclass
class SelfieGradeResult:
    """Result of selfie quality assessment."""
    tier: SelfieTier
    confidence_penalty: float = 0.0
    warnings: list[str] = field(default_factory=list)
    issue: Optional[SelfieIssue] = None
    lighting_quality: str = "unknown"  # "good", "warm", "cool", "dark", "bright"
    color_cast_detected: Optional[str] = None  # "warm", "cool", None
    force_dual_palette: bool = False

    @property
    def is_red(self) -> bool:
        return self.tier == SelfieTier.RED

    @property
    def is_analyzable(self) -> bool:
        return self.tier != SelfieTier.RED


# --- Thresholds ---

MIN_IMAGE_SIZE = 400   # Minimum dimension in pixels
MIN_FACE_RATIO = 0.15  # Face must be at least 15% of image area

# Brightness (0-255 average luminance)
# RED thresholds: truly unreadable
BRIGHTNESS_RED_LOW = 30    # Nearly black — nothing to see
BRIGHTNESS_RED_HIGH = 245  # Completely blown out

# YELLOW thresholds: degraded but analyzable
BRIGHTNESS_YELLOW_LOW = 50
BRIGHTNESS_YELLOW_HIGH = 230

# GREEN thresholds: ideal range
BRIGHTNESS_GREEN_LOW = 80
BRIGHTNESS_GREEN_HIGH = 200

# Color cast R/B ratio thresholds (normalized by brightness)
# All color casts are YELLOW (analyzable but degraded), never RED.
# TODO: Fast-follow — check R/B on background pixels only (mask out face bbox)
# to distinguish "warm person in neutral light" from "neutral person in warm light."
HEAVY_CAST_WARM = 1.50   # Heavy warm cast — big penalty
MODERATE_CAST_WARM = 1.15
HEAVY_CAST_COOL = 0.75
MODERATE_CAST_COOL = 0.88


# --- User-facing messages ---

CAPTURE_GUIDANCE = {
    "title": "Tips for best results",
    "tips": [
        {
            "icon": "sun",
            "text": "Face a window with natural daylight",
            "detail": "Avoid overhead lights, lamps, or direct sunlight",
        },
        {
            "icon": "face",
            "text": "Remove heavy makeup if possible",
            "detail": "Foundation and lipstick can shift your natural coloring",
        },
        {
            "icon": "flash",
            "text": "Turn off your flash",
            "detail": "Flash changes your skin's natural color. Use natural light instead",
        },
    ],
}

# RED tier: hard rejection messages (analysis impossible)
REJECTION_MESSAGES = {
    SelfieIssue.TOO_SMALL: {
        "title": "Photo is too small",
        "message": "We need a higher-resolution photo to see your coloring clearly. Try taking a new selfie instead of using a thumbnail.",
        "action": "Retake photo",
    },
    SelfieIssue.NO_FACE_DETECTED: {
        "title": "We couldn't find your face",
        "message": "Make sure your face is clearly visible and facing the camera.",
        "action": "Retake photo",
    },
    SelfieIssue.MULTIPLE_FACES: {
        "title": "Multiple faces detected",
        "message": "We can only analyze one person at a time. Try taking a selfie with just you in the frame.",
        "action": "Retake solo selfie",
    },
    SelfieIssue.FACE_TOO_SMALL: {
        "title": "You're too far away",
        "message": "Move closer to the camera so we can see your features clearly. Your face should fill most of the frame.",
        "action": "Move closer and retake",
    },
    SelfieIssue.FACE_OCCLUDED: {
        "title": "Something is blocking your face",
        "message": "We need to see your forehead, cheeks, and neck clearly. Remove sunglasses and pull hair back if possible.",
        "action": "Remove obstructions and retake",
    },
    SelfieIssue.TOO_DARK: {
        "title": "Photo is too dark",
        "message": "We can't make out any features in this lighting. Try moving closer to a window or turning on more lights.",
        "action": "Retake with better lighting",
    },
    SelfieIssue.TOO_BRIGHT: {
        "title": "Photo is completely washed out",
        "message": "The lighting is so bright we can't see your features at all. Move away from direct sunlight.",
        "action": "Retake with softer lighting",
    },
}

# YELLOW tier: quality warning messages (analysis proceeds with caveats)
QUALITY_WARNINGS = {
    SelfieIssue.VERY_DARK: {
        "warning": "Your photo is quite dark - results may be less accurate",
        "retake_nudge": "Retake near a window for better results",
    },
    SelfieIssue.VERY_BRIGHT: {
        "warning": "Your photo is quite bright - results may be less accurate",
        "retake_nudge": "Retake with softer lighting for better results",
    },
    SelfieIssue.HEAVY_COLOR_CAST: {
        "warning": "We detected unusual lighting that may affect accuracy",
        "retake_nudge": "Retake in natural daylight for better results",
    },
    SelfieIssue.MODERATE_COLOR_CAST: {
        "warning": "Slight lighting tint detected - we'll account for this",
        "retake_nudge": "Retake in natural daylight for better results",
    },
}


# --- Core grading logic ---

def grade_selfie(
    image_bytes: bytes,
    face_detection_fn: Optional[Callable] = None,
) -> SelfieGradeResult:
    """
    Grade a selfie for color analysis suitability.

    Returns a tiered result:
      RED    — unanalyzable, blocks LLM call
      YELLOW — analyzable with degraded confidence, forces dual palette
      GREEN  — clean, normal analysis

    Args:
        image_bytes: Raw image bytes (JPEG/PNG/WebP/AVIF)
        face_detection_fn: Optional callable(PIL.Image) -> list[dict]
                          Each dict: {"bbox": [x1,y1,x2,y2], "confidence": float}
                          If None, face checks are skipped.
    """
    # Load image and apply EXIF orientation
    try:
        img = Image.open(io.BytesIO(image_bytes))
        img = ImageOps.exif_transpose(img)
        if img.mode != "RGB":
            img = img.convert("RGB")
    except Exception:
        return SelfieGradeResult(
            tier=SelfieTier.RED,
            issue=SelfieIssue.TOO_SMALL,
        )

    width, height = img.size

    # --- RED: Resolution too small (nothing to analyze) ---
    if min(width, height) < MIN_IMAGE_SIZE:
        logger.info(f"Selfie RED: too small ({width}x{height})")
        return SelfieGradeResult(
            tier=SelfieTier.RED,
            issue=SelfieIssue.TOO_SMALL,
        )

    # Compute brightness
    img_array = np.array(img, dtype=np.float32)
    luminance = (
        0.299 * img_array[:, :, 0]
        + 0.587 * img_array[:, :, 1]
        + 0.114 * img_array[:, :, 2]
    )
    avg_brightness = float(np.mean(luminance))

    # --- RED: Truly unreadable brightness ---
    if avg_brightness < BRIGHTNESS_RED_LOW:
        logger.info(f"Selfie RED: too dark (brightness={avg_brightness:.1f})")
        return SelfieGradeResult(
            tier=SelfieTier.RED,
            issue=SelfieIssue.TOO_DARK,
        )
    if avg_brightness > BRIGHTNESS_RED_HIGH:
        logger.info(f"Selfie RED: too bright (brightness={avg_brightness:.1f})")
        return SelfieGradeResult(
            tier=SelfieTier.RED,
            issue=SelfieIssue.TOO_BRIGHT,
        )

    # --- RED: Face detection issues (if detector provided) ---
    if face_detection_fn is not None:
        try:
            faces = face_detection_fn(img)

            if len(faces) == 0:
                return SelfieGradeResult(
                    tier=SelfieTier.RED,
                    issue=SelfieIssue.NO_FACE_DETECTED,
                )

            if len(faces) > 1:
                return SelfieGradeResult(
                    tier=SelfieTier.RED,
                    issue=SelfieIssue.MULTIPLE_FACES,
                )

            face = faces[0]
            bbox = face["bbox"]  # [x1, y1, x2, y2]
            face_area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
            image_area = width * height
            face_ratio = face_area / image_area

            if face_ratio < MIN_FACE_RATIO:
                return SelfieGradeResult(
                    tier=SelfieTier.RED,
                    issue=SelfieIssue.FACE_TOO_SMALL,
                )
        except Exception as e:
            logger.warning(f"Face detection failed, skipping: {e}")

    # --- At this point, the image is analyzable. Determine GREEN vs YELLOW. ---

    warnings: list[str] = []
    confidence_penalty = 0.0
    lighting_quality = "good"
    color_cast_detected: Optional[str] = None
    issue: Optional[SelfieIssue] = None
    force_dual = False

    # Brightness: yellow range
    if avg_brightness < BRIGHTNESS_YELLOW_LOW:
        # Very dark (30-50) — heavy penalty
        warnings.append("Your photo is quite dark - results may be less accurate")
        confidence_penalty += 0.15
        lighting_quality = "dark"
        issue = SelfieIssue.VERY_DARK
        force_dual = True
    elif avg_brightness < BRIGHTNESS_GREEN_LOW:
        # Slightly dark (50-80) — moderate penalty
        warnings.append("Photo is slightly dark - results may be less accurate")
        confidence_penalty += 0.05
        lighting_quality = "dark"
    elif avg_brightness > BRIGHTNESS_YELLOW_HIGH:
        # Very bright (230-245) — heavy penalty
        warnings.append("Your photo is quite bright - results may be less accurate")
        confidence_penalty += 0.15
        lighting_quality = "bright"
        issue = SelfieIssue.VERY_BRIGHT
        force_dual = True
    elif avg_brightness > BRIGHTNESS_GREEN_HIGH:
        # Slightly bright (200-230) — moderate penalty
        warnings.append("Photo is slightly bright - results may be less accurate")
        confidence_penalty += 0.05
        lighting_quality = "bright"

    # Color cast detection
    color_cast = _detect_color_cast(img_array)

    if color_cast["severity"] == "severe":
        warnings.append(
            f"Unusual {color_cast['direction']} lighting detected - we'll account for this"
        )
        confidence_penalty += 0.15
        color_cast_detected = color_cast["direction"]
        issue = SelfieIssue.HEAVY_COLOR_CAST
        force_dual = True
    elif color_cast["severity"] == "moderate":
        warnings.append(
            f"Slight {color_cast['direction']} lighting detected - we'll account for this"
        )
        confidence_penalty += 0.10
        color_cast_detected = color_cast["direction"]
        if issue is None:
            issue = SelfieIssue.MODERATE_COLOR_CAST

    # Determine tier
    tier = SelfieTier.YELLOW if (force_dual or confidence_penalty >= 0.10) else SelfieTier.GREEN

    logger.info(
        f"Selfie {tier.value.upper()}: brightness={avg_brightness:.1f}, "
        f"lighting={lighting_quality}, "
        f"cast={color_cast_detected or 'none'}, "
        f"penalty={confidence_penalty:.2f}"
    )

    return SelfieGradeResult(
        tier=tier,
        confidence_penalty=confidence_penalty,
        warnings=warnings,
        issue=issue,
        lighting_quality=lighting_quality,
        color_cast_detected=color_cast_detected,
        force_dual_palette=force_dual,
    )


def _detect_color_cast(img_array: np.ndarray) -> dict:
    """
    Detect color cast using simplified R/B ratio analysis on center crop.

    Analyzes center 60% of image (avoids background edges).
    Normalizes R/B ratio by brightness to avoid confusing dark/light with cast.

    Returns: {"severity": "none"|"moderate"|"severe", "direction": "warm"|"cool"|None, "ratio": float}
    """
    h, w = img_array.shape[:2]
    y1, y2 = int(h * 0.2), int(h * 0.8)
    x1, x2 = int(w * 0.2), int(w * 0.8)
    center = img_array[y1:y2, x1:x2]

    avg_r = float(np.mean(center[:, :, 0]))
    avg_g = float(np.mean(center[:, :, 1]))
    avg_b = float(np.mean(center[:, :, 2]))

    brightness = (avg_r + avg_g + avg_b) / 3.0
    if brightness < 20:
        return {"severity": "none", "direction": None, "ratio": 1.0}

    r_norm = avg_r / brightness
    b_norm = avg_b / brightness
    rb_ratio = r_norm / b_norm if b_norm > 0 else 1.0

    if rb_ratio > HEAVY_CAST_WARM:
        return {"severity": "severe", "direction": "warm", "ratio": rb_ratio}
    elif rb_ratio > MODERATE_CAST_WARM:
        return {"severity": "moderate", "direction": "warm", "ratio": rb_ratio}
    elif rb_ratio < HEAVY_CAST_COOL:
        return {"severity": "severe", "direction": "cool", "ratio": rb_ratio}
    elif rb_ratio < MODERATE_CAST_COOL:
        return {"severity": "moderate", "direction": "cool", "ratio": rb_ratio}

    return {"severity": "none", "direction": None, "ratio": rb_ratio}


# --- Confidence adjustment ---

def adjust_analysis_confidence(
    raw_confidence: float,
    grade_result: SelfieGradeResult,
) -> float:
    """
    Apply confidence penalty from selfie grading to the LLM analysis result.
    Call AFTER getting the LLM analysis back.
    """
    adjusted = raw_confidence - grade_result.confidence_penalty
    return max(0.3, min(1.0, adjusted))


# --- Dual-palette logic ---

ADJACENT_SEASONS = {
    "Soft Autumn": "Soft Summer",
    "Soft Summer": "Soft Autumn",
    "Light Spring": "Light Summer",
    "Light Summer": "Light Spring",
    "Warm Spring": "Bright Spring",
    "Bright Spring": "Warm Spring",
    "Warm Autumn": "Deep Autumn",
    "Deep Autumn": "Warm Autumn",
    "Cool Winter": "Deep Winter",
    "Deep Winter": "Cool Winter",
    "Bright Winter": "Cool Winter",
    "Cool Summer": "Soft Summer",
}

DUAL_PALETTE_THRESHOLD = 0.75


def should_show_dual_palette(confidence: float, grade_result: SelfieGradeResult) -> bool:
    """
    Return True if dual palette should be shown.
    Triggered by low confidence OR yellow-tier forced dual palette.
    """
    if grade_result.force_dual_palette:
        return True
    return confidence < DUAL_PALETTE_THRESHOLD


def get_alternative_season(predicted_season: str) -> str:
    """Get the adjacent/alternative season for dual-palette display."""
    return ADJACENT_SEASONS.get(predicted_season, predicted_season)
