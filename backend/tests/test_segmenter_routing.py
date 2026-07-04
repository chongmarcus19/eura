"""Tests for services/computer_vision/segmenter_routing.py — the pure routing decision.

Pins the routing table to image_processing.py:186-209 so LocalSegmenter can't drift from the
live router. No models, no I/O.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.closet.segmenter_routing import (
    ROUTE_CLIPSEG,
    ROUTE_FASHN_HANDHELD,
    ROUTE_FASHN_WORN,
    ROUTE_REMBG,
    is_jewelry_only,
    route_segmentation,
)

JEWELRY = frozenset({"ring", "necklace", "watch", "bracelet", "earring"})


# --- is_jewelry_only -------------------------------------------------------


def test_all_jewelry_is_jewelry_only():
    assert is_jewelry_only(["ring", "watch"], JEWELRY) is True


def test_case_insensitive():
    assert is_jewelry_only(["Ring", "WATCH"], JEWELRY) is True


def test_mixed_is_not_jewelry_only():
    assert is_jewelry_only(["ring", "hoodie"], JEWELRY) is False


def test_empty_detection_is_not_jewelry_only():
    # Nothing detected != all-jewelry — mirrors the live `bool(types) and ...` guard.
    assert is_jewelry_only([], JEWELRY) is False
    assert is_jewelry_only(["", None], JEWELRY) is False


# --- route_segmentation ----------------------------------------------------


def test_jewelry_routes_to_clipseg_regardless_of_image_type():
    for image_type in ("worn", "handheld", "laid_flat"):
        assert route_segmentation(image_type, jewelry_only=True) == ROUTE_CLIPSEG
        # even with a nonworn model configured, jewelry still goes to CLIPSeg
        assert route_segmentation(image_type, jewelry_only=True, nonworn_model="isnet") == ROUTE_CLIPSEG


def test_worn_routes_to_fashn_worn():
    assert route_segmentation("worn", jewelry_only=False) == ROUTE_FASHN_WORN


def test_unknown_image_type_defaults_to_worn_pipeline():
    assert route_segmentation("something_else", jewelry_only=False) == ROUTE_FASHN_WORN


def test_nonworn_uses_rembg_when_model_set():
    for image_type in ("handheld", "laid_flat"):
        assert route_segmentation(image_type, jewelry_only=False, nonworn_model="isnet") == ROUTE_REMBG


def test_nonworn_falls_back_to_fashn_without_model():
    for image_type in ("handheld", "laid_flat"):
        assert route_segmentation(image_type, jewelry_only=False, nonworn_model=None) == ROUTE_FASHN_HANDHELD
        assert route_segmentation(image_type, jewelry_only=False, nonworn_model="") == ROUTE_FASHN_HANDHELD
