"""
Background removal for Mart product images — "polish" for collage compositing.

Mart product photos come with varied context (white studio, on-model,
hanger, flat-lay, etc.) which makes flat-lay collages look cluttered.
This module runs `rembg` with the clothing-specific model to extract
JUST THE GARMENT, stripping away hands, hangers, models, and backgrounds
in one pass. Result is persisted to `product_library.display_image_data`
(BYTEA).

Why not per-collage Gemini edit:
  - rembg is LOCAL (no API cost, no latency, deterministic)
  - Per-product once vs per-collage every time: amortizes to free
  - rembg is already a first-class pattern in this codebase

Model choice: `u2net_cloth_seg` by default. This is a rembg model
trained specifically for clothing segmentation — it extracts the
garment from ANY surrounding context (person wearing it, hanger,
flat-lay surface, etc.), not just the background. The general-purpose
`u2net` model only removes background, so on-model shots leave the
PERSON in the cutout (bad for flat-lay). Test comparison:
  - u2net on a hanger-shot shirt → shirt + hand + hanger (wrong)
  - u2net_cloth_seg on same image → just the shirt (right)

Override via REMBG_MODEL env var to use u2net, isnet-general-use, etc.
"""

from __future__ import annotations

import logging
import os
import threading

logger = logging.getLogger(__name__)

# Category-aware model routing. u2net_cloth_seg is trained specifically
# for upper-body clothing (shirts, jackets, dresses) — it cleanly extracts
# those items from on-model or hanger shots. But it returns near-empty
# masks for pants/shoes/accessories (not in its training set). For those,
# plain u2net background removal handles isolated product photos fine.
CLOTH_SEG_CATEGORIES = frozenset({"top", "outerwear", "dress"})
DEFAULT_BG_REMOVAL_MODEL = "u2net"
DEFAULT_CLOTH_SEG_MODEL = "u2net_cloth_seg"

# Singleton sessions per model — loading each takes ~2s + ~170MB.
_sessions: dict[str, object] = {}
_session_lock = threading.Lock()

# Allow env override of either model via REMBG_BG_MODEL / REMBG_CLOTH_MODEL.
BG_REMOVAL_MODEL = os.getenv("REMBG_BG_MODEL", DEFAULT_BG_REMOVAL_MODEL)
CLOTH_SEG_MODEL = os.getenv("REMBG_CLOTH_MODEL", DEFAULT_CLOTH_SEG_MODEL)


def _get_session(model_name: str):
    if model_name in _sessions:
        return _sessions[model_name]
    with _session_lock:
        if model_name in _sessions:
            return _sessions[model_name]
        try:
            from rembg import new_session
        except ImportError:
            logger.error("rembg not installed — product image polish disabled")
            return None
        logger.info(f"Loading rembg session (model={model_name})...")
        _sessions[model_name] = new_session(model_name)
        logger.info(f"rembg session ready: {model_name}")
        return _sessions[model_name]


def _model_for_category(category: str | None) -> str:
    """Pick the right segmentation model for a given item category."""
    if category and category.lower() in CLOTH_SEG_CATEGORIES:
        return CLOTH_SEG_MODEL
    return BG_REMOVAL_MODEL


def polish_image_bytes(image_bytes: bytes, category: str | None = None) -> bytes | None:
    """
    Run rembg on input image bytes. Routes to the right model based on
    category (u2net_cloth_seg for tops/outerwear/dresses, u2net otherwise).
    Returns transparent-PNG bytes, or None on any failure.

    Synchronous and CPU-bound — callers should wrap in asyncio executor.
    """
    if not image_bytes:
        return None
    model = _model_for_category(category)
    session = _get_session(model)
    if session is None:
        return None
    try:
        from rembg import remove

        return remove(image_bytes, session=session)
    except Exception as e:
        logger.warning(f"rembg polish failed ({model}): {type(e).__name__}: {e}")
        return None


def warmup() -> bool:
    """
    Trigger model load for BOTH rembg models on demand (app lifespan). Returns
    True if at least the default BG removal session loaded.
    """
    bg_ok = _get_session(BG_REMOVAL_MODEL) is not None
    _get_session(CLOTH_SEG_MODEL)  # also warm, but don't require
    return bg_ok


# ============================================================================
# FASHN-based polish: extracts the garment from on-model product photos.
#
# On-model shots (person wearing the item) are common from Mart/SerpAPI.
# rembg removes the BACKGROUND but keeps the person → collage shows legs,
# hands, torso through the cutout. FASHN does human parsing → we can extract
# just the garment class matching the product's category.
#
# FASHN fails on non-worn items (flat-lay, hanger, studio-on-white) because
# there's no body to parse. This is actually useful: a None return is the
# natural signal to fall back to rembg.
# ============================================================================

# FASHN class IDs (from clothing_segmentor_fashn.py)
_FASHN_CLASS_TOP = 3
_FASHN_CLASS_DRESS = 4
_FASHN_CLASS_SKIRT = 5
_FASHN_CLASS_PANTS = 6
_FASHN_CLASS_LEFT_SHOE = 13
_FASHN_CLASS_RIGHT_SHOE = 14
_FASHN_CLASS_HAT = 9
_FASHN_CLASS_BELT = 7
_FASHN_CLASS_BAG = 8

_FASHN_CATEGORY_TO_CLASSES: dict[str, list[int]] = {
    "top": [_FASHN_CLASS_TOP],
    "outerwear": [_FASHN_CLASS_TOP],
    "dress": [_FASHN_CLASS_DRESS],
    "skirt": [_FASHN_CLASS_SKIRT],
    "pants": [_FASHN_CLASS_PANTS],
    "shorts": [_FASHN_CLASS_PANTS],
    "shoes": [_FASHN_CLASS_LEFT_SHOE, _FASHN_CLASS_RIGHT_SHOE],
}

# If category unknown or not mapped, extract all clothing classes.
_FASHN_ALL_CLOTHING = [
    _FASHN_CLASS_TOP, _FASHN_CLASS_DRESS, _FASHN_CLASS_SKIRT,
    _FASHN_CLASS_PANTS, _FASHN_CLASS_LEFT_SHOE, _FASHN_CLASS_RIGHT_SHOE,
]

_fashn_model = None
_fashn_lock = threading.Lock()


def _get_fashn_model():
    global _fashn_model
    if _fashn_model is not None:
        return _fashn_model
    with _fashn_lock:
        if _fashn_model is not None:
            return _fashn_model
        try:
            from fashn_human_parser import FashnHumanParser

            logger.info("Loading FASHN Human Parser for product polish...")
            _fashn_model = FashnHumanParser()
            logger.info("FASHN Human Parser ready for product polish")
            return _fashn_model
        except ImportError:
            logger.warning("fashn-human-parser not installed — FASHN polish disabled")
            return None
        except Exception as e:
            logger.error(f"FASHN model load failed: {e}")
            return None


def polish_image_bytes_fashn(image_bytes: bytes, category: str | None = None) -> bytes | None:
    """
    Extract the garment from an on-model product photo using FASHN.

    Returns transparent-PNG bytes of JUST the garment (no person, no
    background), or None if FASHN can't find clothing (non-worn photo,
    wrong category, model load failure). Callers should fall back to
    rembg on None.

    Synchronous and CPU-bound — callers should wrap in asyncio executor.
    """
    if not image_bytes:
        return None

    model = _get_fashn_model()
    if model is None:
        return None

    try:
        import io

        import numpy as np
        from PIL import Image

        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        img_np = np.array(img)

        seg_map = model.predict(img_np)

        target_classes = _FASHN_CATEGORY_TO_CLASSES.get(
            (category or "").lower(), _FASHN_ALL_CLOTHING
        )
        mask = np.zeros(seg_map.shape[:2], dtype=np.uint8)
        for cls_id in target_classes:
            mask = np.maximum(mask, (seg_map == cls_id).astype(np.uint8) * 255)

        if mask.sum() == 0:
            return None

        # Require minimum coverage — tiny masks are noise not garments.
        total_pixels = mask.shape[0] * mask.shape[1]
        clothing_pixels = np.count_nonzero(mask)
        if clothing_pixels / total_pixels < 0.02:
            logger.debug(f"FASHN mask too small ({clothing_pixels}/{total_pixels})")
            return None

        rgba = np.dstack([img_np, mask])
        out = Image.fromarray(rgba, mode="RGBA")
        buf = io.BytesIO()
        out.save(buf, format="PNG")
        return buf.getvalue()

    except Exception as e:
        logger.warning(f"FASHN polish failed: {type(e).__name__}: {e}")
        return None
