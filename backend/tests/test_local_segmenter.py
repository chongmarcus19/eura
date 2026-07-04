"""Tests for LocalSegmenter.segment() orchestration (classify -> route -> meta).

Only the model-free orchestration is exercised: classify_fn is injected and the model-bound
_run_segmentation is stubbed. The real _classify/_run_segmentation are founder-validated against
live CV (they load weights / call OpenAI).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.local_segmenter import LocalSegmenter
from services.closet.segmenter_routing import ROUTE_CLIPSEG, ROUTE_FASHN_HANDHELD, ROUTE_FASHN_WORN


class _Ext:
    def __init__(self, category):
        self.category = category
        self.cutout_png = b"cutout"


def _analysis(image_type, *base_types):
    return {"image_type": image_type, "items_detected": [{"base_type": b} for b in base_types]}


def test_ensure_rgb_decodes_bytes_and_passes_through_arrays():
    import io

    import numpy as np
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 5), (10, 20, 30)).save(buf, format="JPEG")
    decoded = LocalSegmenter._ensure_rgb(buf.getvalue())
    assert isinstance(decoded, np.ndarray)
    assert decoded.shape == (5, 8, 3)  # (H, W, RGB)

    # Idempotent: an already-decoded array is returned untouched (no double-decode).
    assert LocalSegmenter._ensure_rgb(decoded) is decoded


def test_worn_orchestration_sets_route_and_meta(monkeypatch):
    seg = LocalSegmenter(classify_fn=lambda f: _analysis("worn", "hoodie"), nonworn_model=None)
    monkeypatch.setattr(seg, "_run_segmentation", lambda frame, route, analysis: ([_Ext("top")], {"shot": "s"}))
    items, meta = seg.segment("frame")
    assert meta["image_type"] == "worn"
    assert meta["route"] == ROUTE_FASHN_WORN
    assert meta["is_jewelry_only"] is False
    assert meta["shot"] == "s"  # segmenter meta is preserved
    assert items[0].category == "top"


def test_classify_semantics_are_attached_to_items(monkeypatch):
    analysis = {
        "image_type": "worn",
        "items_detected": [{"base_type": "hoodie", "color": "navy", "description": "navy pullover hoodie"}],
    }
    seg = LocalSegmenter(classify_fn=lambda f: analysis, nonworn_model=None)
    monkeypatch.setattr(seg, "_run_segmentation", lambda frame, route, a: ([_Ext("top")], {}))
    items, _meta = seg.segment("frame")
    sem = items[0].semantics
    assert sem["color"] == "navy"
    assert sem["subcategory"] == "hoodie"  # mapped from classify's base_type
    assert sem["description"] == "navy pullover hoodie"


def test_semantics_attach_is_best_effort_on_count_mismatch(monkeypatch):
    # classify sees 2 items, segmentation yields 1 — zip pairs the first, no crash.
    analysis = {
        "image_type": "worn",
        "items_detected": [{"base_type": "hoodie", "color": "navy"}, {"base_type": "jeans", "color": "blue"}],
    }
    seg = LocalSegmenter(classify_fn=lambda f: analysis, nonworn_model=None)
    monkeypatch.setattr(seg, "_run_segmentation", lambda frame, route, a: ([_Ext("top")], {}))
    items, _meta = seg.segment("frame")
    assert len(items) == 1
    assert items[0].semantics["subcategory"] == "hoodie"


def test_jewelry_routes_to_clipseg(monkeypatch):
    seg = LocalSegmenter(classify_fn=lambda f: _analysis("worn", "watch"), jewelry_types={"watch"})
    captured = {}

    def fake_run(frame, route, analysis):
        captured["route"] = route
        return [], {}

    monkeypatch.setattr(seg, "_run_segmentation", fake_run)
    _items, meta = seg.segment("frame")
    assert captured["route"] == ROUTE_CLIPSEG
    assert meta["route"] == ROUTE_CLIPSEG
    assert meta["is_jewelry_only"] is True


def test_nonworn_without_model_routes_fashn_handheld(monkeypatch):
    seg = LocalSegmenter(classify_fn=lambda f: _analysis("handheld", "jacket"), nonworn_model=None)
    monkeypatch.setattr(seg, "_run_segmentation", lambda frame, route, analysis: ([], {}))
    _items, meta = seg.segment("frame")
    assert meta["route"] == ROUTE_FASHN_HANDHELD


def test_missing_image_type_defaults_to_worn(monkeypatch):
    seg = LocalSegmenter(classify_fn=lambda f: {"items_detected": []}, nonworn_model=None)
    monkeypatch.setattr(seg, "_run_segmentation", lambda frame, route, analysis: ([], {}))
    _items, meta = seg.segment("frame")
    assert meta["image_type"] == "worn"
    assert meta["route"] == ROUTE_FASHN_WORN
