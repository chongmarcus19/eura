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
    Trigger model load for BOTH models on demand (app lifespan). Returns
    True if at least the default BG removal session loaded.
    """
    bg_ok = _get_session(BG_REMOVAL_MODEL) is not None
    _get_session(CLOTH_SEG_MODEL)  # also warm, but don't require
    return bg_ok
