"""Tests for LocalSegmenter.segment() orchestration (classify -> route -> meta).

Only the model-free orchestration is exercised: classify_fn is injected and the model-bound
_run_segmentation is stubbed. The real _classify/_run_segmentation are founder-validated against
live CV (they load weights / call OpenAI).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.local_segmenter import LocalSegmenter
from services.closet.segmenter_routing import (
    ROUTE_CLIPSEG,
    ROUTE_FASHN_HANDHELD,
    ROUTE_FASHN_WORN,
    ROUTE_REMBG,
)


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


# ---------------------------------------------------------------------------
# Pure helpers for the ported CLIPSeg / rembg branches (no model weights).
# The model-bound _run_clipseg/_run_rembg orchestration is founder-validated on real frames;
# here we cover the deterministic mask/cutout/category logic they depend on.
# ---------------------------------------------------------------------------


def _mask(h, w, fill_slice=None):
    import numpy as np

    m = np.zeros((h, w), dtype=np.uint8)
    if fill_slice is not None:
        (y0, y1), (x0, x1) = fill_slice
        m[y0:y1, x0:x1] = 1
    return m


def test_mask_quality_accepts_a_solid_central_blob():
    # ~25% area, single component -> passes both gates.
    ok, reason = LocalSegmenter._mask_quality(_mask(100, 100, ((25, 75), (25, 75))))
    assert ok is True
    assert reason is None


def test_mask_quality_rejects_too_small_and_too_large():
    import numpy as np

    ok_small, r_small = LocalSegmenter._mask_quality(_mask(100, 100, ((0, 4), (0, 100))))  # 4% area
    assert ok_small is False and "area_ratio" in r_small

    big = np.ones((100, 100), dtype=np.uint8)  # 100% area
    ok_big, r_big = LocalSegmenter._mask_quality(big)
    assert ok_big is False and "area_ratio" in r_big


def test_mask_quality_rejects_fragmented_mask():
    import numpy as np

    # 5 disjoint blobs in a row with 5px gaps (no diagonal touching -> 8-conn keeps them
    # separate). Each 15x15 = 225px > 2% of 10000, so all 5 are "significant" -> fragmented.
    m = np.zeros((100, 100), dtype=np.uint8)
    for i in range(5):
        x = i * 20
        m[10:25, x : x + 15] = 1
    ok, reason = LocalSegmenter._mask_quality(m)
    assert ok is False and "fragmented" in reason


def test_bbox_from_mask_encloses_region_and_handles_empty():
    assert LocalSegmenter._bbox_from_mask(_mask(50, 40, ((10, 20), (5, 15)))) == (5, 10, 15, 20)
    assert LocalSegmenter._bbox_from_mask(_mask(10, 10)) == (0, 0, 0, 0)


def test_detected_category_prefers_base_category_then_base_type():
    assert (
        LocalSegmenter._detected_category({"items_detected": [{"base_category": "footwear", "base_type": "sneakers"}]})
        == "footwear"
    )
    assert LocalSegmenter._detected_category({"items_detected": [{"base_type": "watch"}]}) == "watch"
    assert LocalSegmenter._detected_category({"items_detected": []}) == ""
    assert LocalSegmenter._detected_category({}) == ""


def test_item_from_cutout_builds_extracteditem_readable_by_extract():
    import numpy as np

    cutout = np.zeros((12, 8, 4), dtype=np.uint8)
    mask = _mask(30, 30, ((5, 15), (10, 20)))
    item = LocalSegmenter._item_from_cutout(cutout, mask, "footwear", "u2net")
    # extract_seen_items reads exactly these two attributes.
    assert item.category == "footwear"
    assert item.cutout_png.shape == (12, 8, 4)
    assert item.class_id == -1
    assert item.bbox == (10, 5, 20, 15)
    assert item.item_metadata["model_used"] == "u2net"


# ---------------------------------------------------------------------------
# Route dispatch + rembg failure fallback — the new branching logic, exercised
# without loading any weights (the model-bound run methods are monkeypatched).
# ---------------------------------------------------------------------------


def test_run_segmentation_dispatches_route_to_the_right_method(monkeypatch):
    seg = LocalSegmenter(classify_fn=lambda f: {}, nonworn_model="u2net")
    calls = []

    def _rec(tag, ret):
        calls.append(tag)
        return (ret, {})

    monkeypatch.setattr(seg, "_run_fashn", lambda frame: _rec("fashn", "F"))
    monkeypatch.setattr(seg, "_run_clipseg", lambda frame, a: _rec("clipseg", "C"))
    monkeypatch.setattr(seg, "_run_rembg", lambda frame, a: _rec("rembg", "R"))

    assert seg._run_segmentation("f", ROUTE_FASHN_WORN, {})[0] == "F"
    assert seg._run_segmentation("f", ROUTE_FASHN_HANDHELD, {})[0] == "F"
    assert seg._run_segmentation("f", ROUTE_CLIPSEG, {})[0] == "C"
    assert seg._run_segmentation("f", ROUTE_REMBG, {})[0] == "R"
    assert calls == ["fashn", "fashn", "clipseg", "rembg"]


def test_run_segmentation_raises_on_unknown_route():
    seg = LocalSegmenter(classify_fn=lambda f: {}, nonworn_model="u2net")
    with pytest.raises(NotImplementedError, match="unknown route"):
        seg._run_segmentation("f", "bogus_route", {})


def test_rembg_falls_back_to_fashn_when_both_masks_unusable(monkeypatch):
    import numpy as np

    seg = LocalSegmenter(classify_fn=lambda f: {}, nonworn_model="u2net")
    seg._bg_session = object()  # pre-set so _run_rembg skips rembg.new_session (no weights)
    monkeypatch.setattr(seg, "_rembg_mask", lambda *a: (None, None))  # both bg models fail
    monkeypatch.setattr(seg, "_run_fashn", lambda frame: (["FASHN_FALLBACK"], {"via": "fashn"}))

    frame = np.zeros((16, 16, 3), dtype=np.uint8)  # a decoded RGB frame (no bytes decode needed)
    items, meta = seg._run_rembg(frame, {})
    assert items == ["FASHN_FALLBACK"]
    assert meta == {"via": "fashn"}
