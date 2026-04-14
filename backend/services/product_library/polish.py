"""
Background removal for Mart product images — "polish" for collage compositing.

Mart product photos come with backgrounds (white studio, lifestyle on-model,
etc.) which makes flat-lay collages look cluttered. This module runs `rembg`
on product images at Mart cache time and persists the transparent-PNG result
to `product_library.display_image_data` (BYTEA).

Why not per-collage Gemini edit:
  - rembg is LOCAL (no API cost, no latency, deterministic)
  - Per-product once vs per-collage every time: amortizes to free
  - rembg is already a first-class pattern in this codebase
    (closet_handlers uses it for non-worn items via CV_NONWORN_MODEL env)

Model: u2net by default (general-purpose). isnet-general-use is an alt
that sometimes handles transparent/translucent items better — set
REMBG_MODEL env var to switch. Matches the CV_NONWORN_MODEL options
from utils/config.py.

Current scope: rembg only. FASHN routing for on-model shots is a future
enhancement — most Mart product feeds (Nordstrom, J.Crew, Uniqlo, etc.)
default to isolated product photos. If on-model shots prove common
enough to hurt collage quality, add person_detector + FASHN branch.
"""

from __future__ import annotations

import logging
import os
import threading

logger = logging.getLogger(__name__)

# Singleton rembg session — loading the model is slow (~2s, ~170MB).
# Share across all polish calls in the process.
_session: object = None
_session_lock = threading.Lock()

REMBG_MODEL = os.getenv("REMBG_MODEL", "u2net")


def _get_session():
    global _session
    if _session is not None:
        return _session
    with _session_lock:
        if _session is not None:
            return _session
        try:
            from rembg import new_session
        except ImportError:
            logger.error("rembg not installed — product image polish disabled")
            return None
        logger.info(f"Loading rembg session (model={REMBG_MODEL})...")
        _session = new_session(REMBG_MODEL)
        logger.info("rembg session ready")
        return _session


def polish_image_bytes(image_bytes: bytes) -> bytes | None:
    """
    Run rembg on input image bytes. Returns transparent-PNG bytes, or None
    on any failure (missing lib, model load error, input decode error).

    Synchronous and CPU-bound — callers should wrap in asyncio executor
    when invoking from async code paths.
    """
    if not image_bytes:
        return None
    session = _get_session()
    if session is None:
        return None
    try:
        from rembg import remove

        return remove(image_bytes, session=session)
    except Exception as e:
        logger.warning(f"rembg polish failed: {type(e).__name__}: {e}")
        return None


def warmup() -> bool:
    """
    Trigger model load on demand (e.g., from app lifespan). Returns True
    if the session is ready. Safe to call multiple times.
    """
    return _get_session() is not None
