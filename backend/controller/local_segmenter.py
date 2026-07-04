"""LocalSegmenter — the concrete in-process Segmenter for the internal-closet pipeline.

Implements the `Segmenter` Protocol (services/closet/extract.py): owns the GPT-4V capture-type
classify + routing + `segment_with_fallback` dispatch that controller/image_processing.py:178-209
does inline, and returns `(items, meta)` where each item is an ExtractedItem carrying
`.category` + `.cutout_png`, so `extract_seen_items` never re-derives crops.

WHAT'S TESTED vs FOUNDER-LANE
  - `segment()` orchestration (classify -> route -> meta assembly) and the routing decision
    (services/computer_vision/segmenter_routing) are unit-tested.
  - The MODEL-BOUND methods below (`_classify`, `_run_segmentation`) load weights / call OpenAI
    and MUST be validated against live CV before recording D6 fixtures. The FASHN worn/handheld
    branch is structured; the CLIPSeg (jewelry) and rembg (non-worn) branches are marked TODO
    with the exact image_processing methods to port. This is the pure-move step (#266) — behavior
    should match the live router; verify worn/handheld/jewelry routing on real frames first.
"""

from __future__ import annotations

from typing import Any

from controller.constants import JEWELRY_TYPES
from services.closet.segmenter_routing import (
    ROUTE_FASHN_HANDHELD,
    ROUTE_FASHN_WORN,
    is_jewelry_only,
    route_segmentation,
)
from utils.config import CV_NONWORN_MODEL


class LocalSegmenter:
    def __init__(self, *, classify_fn=None, nonworn_model: str | None = "__default__", jewelry_types=None):
        """
        Args:
            classify_fn: optional override for the GPT-4V classify — `classify_fn(frame) -> dict`
                returning at least `{"image_type": ..., "items_detected": [{"base_type": ...}]}`.
                When None, `_classify` is used (founder-wired). Injected in tests.
            nonworn_model: the rembg model gate; defaults to the CV_NONWORN_MODEL setting.
            jewelry_types: override the jewelry base-type set (defaults to controller constants).
        """
        self._classify_fn = classify_fn
        self._nonworn_model = CV_NONWORN_MODEL if nonworn_model == "__default__" else nonworn_model
        self._jewelry_types = jewelry_types or JEWELRY_TYPES
        # Lazily-loaded model handles (one set per process). Founder-validated.
        self._fashn = None
        self._segformer = None
        self._clipseg = None

    def segment(self, frame: Any) -> tuple[list[Any], dict]:
        """Classify -> route -> segment. Returns (items, meta) per the Segmenter Protocol."""
        analysis = (self._classify_fn or self._classify)(frame) or {}
        image_type = analysis.get("image_type") or "worn"
        detected = [i.get("base_type", "") for i in analysis.get("items_detected", [])]
        jewelry_only = is_jewelry_only(detected, self._jewelry_types)
        route = route_segmentation(image_type, jewelry_only=jewelry_only, nonworn_model=self._nonworn_model)

        items, seg_meta = self._run_segmentation(frame, route, analysis)
        self._attach_semantics(items, analysis.get("items_detected") or [])
        meta = dict(seg_meta or {})
        meta.update({"image_type": image_type, "route": route, "is_jewelry_only": jewelry_only})
        return items, meta

    @staticmethod
    def _attach_semantics(items, detected: list) -> None:
        """Thread the GPT-4V classify's per-item semantics (color / base_type / description) onto
        the segmented items so extract_seen_items can populate color / subcategory / name. The
        classify already computed these — reuse them instead of re-calling vision.

        Index-aligned and best-effort: classify and segmentation can disagree on item count, so
        `zip` pairs what it can and unmatched items keep whatever semantics they had. The segmenter
        owns `.category`; classify owns descriptive attributes, so they compose rather than clash.
        """
        for item, det in zip(items, detected):
            if not isinstance(det, dict):
                continue
            merged = dict(getattr(item, "semantics", None) or {})
            merged.update(det)
            # extract_seen_items reads `subcategory`; classify names it `base_type`.
            if det.get("base_type") and not merged.get("subcategory"):
                merged["subcategory"] = det["base_type"]
            item.semantics = merged

    # -- MODEL-BOUND (FOUNDER-VALIDATE against live CV) -----------------------

    def _classify(self, frame: Any) -> dict:
        """GPT-4V capture-type classify. FOUNDER-WIRE: port controller/image_processing.py's
        `_analyze_frame_batched` (a single batched call → image_type + items_detected +
        clipseg_prompt). Must return `{"image_type": "worn"|"handheld"|"laid_flat",
        "items_detected": [{"base_type": <str>}, ...]}`. Or pass classify_fn= to __init__."""
        raise NotImplementedError(
            "LocalSegmenter._classify not wired — port image_processing._analyze_frame_batched, "
            "or construct LocalSegmenter(classify_fn=...)."
        )

    @staticmethod
    def _ensure_rgb(frame: Any):
        """Decode a raw image (bytes) to the RGB array segment_with_fallback expects. Idempotent:
        an already-decoded array / PIL image passes straight through, so a caller that decoded
        upstream isn't double-decoded. Validated on real photos via the dry-run sim."""
        if isinstance(frame, (bytes, bytearray)):
            import io

            import numpy as np
            from PIL import Image

            return np.array(Image.open(io.BytesIO(frame)).convert("RGB"))
        return frame

    def _run_segmentation(self, frame: Any, route: str, analysis: dict) -> tuple[list[Any], dict]:
        """Decode the frame, instantiate the segmentor(s) for `route`, run segment_with_fallback.

        The FASHN branch mirrors _process_worn_items_batched's setup (FASHN primary + SegFormerB2
        fallback); CLIPSeg/rembg are not yet ported (see the NotImplementedError below).
        """
        if route in (ROUTE_FASHN_WORN, ROUTE_FASHN_HANDHELD):
            from services.computer_vision import (
                FashnSegmentor,
                SegFormerB2Segmentor,
                segment_with_fallback,
            )

            if self._fashn is None:
                self._fashn = FashnSegmentor()
                self._segformer = SegFormerB2Segmentor()
            return segment_with_fallback(
                self._ensure_rgb(frame),
                primary_segmentor=self._fashn,
                fallback_segmentor=self._segformer,
                validation_config=None,
            )

        raise NotImplementedError(
            f"LocalSegmenter._run_segmentation: route={route!r} not wired. Port CLIPSeg jewelry "
            "from image_processing._process_handheld_item_batched and rembg from "
            "_process_nonworn_item_bg_removal, then FOUNDER-VALIDATE against live weights."
        )
