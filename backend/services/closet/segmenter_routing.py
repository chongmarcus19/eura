"""Pure segmentation-routing decision, lifted from image_processing.py's router.

This is the *decision* half of the "lift the router into LocalSegmenter" step (#266): given a
GPT-4V capture-type classification, decide WHICH segmentation pipeline handles the frame. It
holds no models and does no I/O, so it is unit-testable in isolation and can't drift silently
from the live router — LocalSegmenter consumes it, the tests pin it.

Mirrors controller/image_processing.py:186-209 exactly:
    - jewelry-only photo (worn or not)      -> CLIPSeg (FASHN can't segment small accessories)
    - non-worn clothing (handheld/laid_flat) -> rembg when CV_NONWORN_MODEL is set, else FASHN
    - worn clothing                          -> FASHN (extracts clothing + hats)
"""

from __future__ import annotations

from collections.abc import Iterable

# Route targets — which segmentation pipeline handles the frame.
ROUTE_CLIPSEG = "clipseg"
ROUTE_REMBG = "rembg"
ROUTE_FASHN_HANDHELD = "fashn_handheld"
ROUTE_FASHN_WORN = "fashn_worn"

_NONWORN_IMAGE_TYPES = ("handheld", "laid_flat")


def is_jewelry_only(detected_base_types: Iterable[str], jewelry_types: Iterable[str]) -> bool:
    """True when EVERY detected garment is jewelry (so FASHN would find nothing to segment).

    Mirrors the live `detected_types.issubset(JEWELRY_TYPES)` check: empty detection is not
    jewelry-only (nothing detected != all-jewelry)."""
    types = {t.lower() for t in detected_base_types if t}
    jewelry = {t.lower() for t in jewelry_types}
    return bool(types) and types.issubset(jewelry)


def route_segmentation(image_type: str, *, jewelry_only: bool, nonworn_model: str | None = None) -> str:
    """Pick the segmentation pipeline for a classified frame.

    Args:
        image_type: GPT-4V capture type — "worn" | "handheld" | "laid_flat" (unknown -> worn).
        jewelry_only: from is_jewelry_only(...) — the frame shows only small accessories.
        nonworn_model: the CV_NONWORN_MODEL setting; when truthy, non-worn frames use rembg.

    Returns:
        One of ROUTE_CLIPSEG / ROUTE_REMBG / ROUTE_FASHN_HANDHELD / ROUTE_FASHN_WORN.
    """
    if jewelry_only:
        # Jewelry always routes to CLIPSeg, worn or not — FASHN can't segment small accessories.
        return ROUTE_CLIPSEG
    if image_type in _NONWORN_IMAGE_TYPES:
        return ROUTE_REMBG if nonworn_model else ROUTE_FASHN_HANDHELD
    # "worn" and any unknown/default type -> FASHN worn pipeline.
    return ROUTE_FASHN_WORN
