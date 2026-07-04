"""LocalSegmenter — the concrete in-process Segmenter for the internal-closet pipeline.

Implements the `Segmenter` Protocol (services/closet/extract.py): owns the GPT-4V capture-type
classify + routing + `segment_with_fallback` dispatch that controller/image_processing.py:178-209
does inline, and returns `(items, meta)` where each item is an ExtractedItem carrying
`.category` + `.cutout_png`, so `extract_seen_items` never re-derives crops.

WHAT'S TESTED vs FOUNDER-LANE
  - `segment()` orchestration (classify -> route -> meta assembly), the routing decision
    (services/computer_vision/segmenter_routing), and the pure mask/cutout helpers
    (`_mask_quality`, `_bbox_from_mask`, `_item_from_cutout`, `_detected_category`) are unit-tested.
  - The MODEL-BOUND methods below (`_classify`, `_run_fashn`, `_run_clipseg`, `_run_rembg`) load
    weights / call OpenAI and MUST be validated against live CV before recording D6 fixtures. All
    three segmentation routes are now ported from image_processing's live pipeline (pure-move step,
    #266 — segmentation only; embedding/semantics/disk-save stay downstream in extract_seen_items):
      - worn / handheld -> FASHN (+ SegFormerB2 fallback) via segment_with_fallback
      - non-worn (rembg gate set) -> rembg u2net (+ isnet-general-use fallback -> FASHN) — ported
        from _process_nonworn_item_bg_removal; the dominant "holding a garment up" case in prod
      - jewelry_only -> CLIPSeg text-prompt — the live jewelry route sends the frame to FASHN
        first, but FASHN (a human parser) whiffs on a watch/ring so CLIPSeg does the real work;
        pure CLIPSeg here is faithful to that outcome for jewelry_only frames
    Behavior should match the live router; verify worn/handheld/jewelry routing on real frames first.
"""

from __future__ import annotations

from typing import Any

from controller.constants import JEWELRY_TYPES
from services.closet.segmenter_routing import (
    ROUTE_CLIPSEG,
    ROUTE_FASHN_HANDHELD,
    ROUTE_FASHN_WORN,
    ROUTE_REMBG,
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
        self._bg_session = None  # rembg primary (u2net) session
        self._bg_fallback_session = None  # rembg isnet-general-use session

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
        """Decode the frame, instantiate the segmentor(s) for `route`, return (items, meta).

        Each route mirrors its live counterpart in image_processing.py (segmentation only —
        the crop is carried on ExtractedItem.cutout_png; embedding/semantics/persistence happen
        downstream in extract_seen_items).
        """
        if route in (ROUTE_FASHN_WORN, ROUTE_FASHN_HANDHELD):
            return self._run_fashn(frame)
        if route == ROUTE_CLIPSEG:
            return self._run_clipseg(frame, analysis)
        if route == ROUTE_REMBG:
            return self._run_rembg(frame, analysis)
        raise NotImplementedError(f"LocalSegmenter._run_segmentation: unknown route={route!r}")

    def _run_fashn(self, frame: Any) -> tuple[list[Any], dict]:
        """FASHN primary + SegFormerB2 fallback (mirrors _process_worn_items_batched's setup).
        Also the rembg failure fallback (live: _process_nonworn_item_bg_removal -> handheld)."""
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

    def _run_clipseg(self, frame: Any, analysis: dict) -> tuple[list[Any], dict]:
        """Jewelry / small-accessory route — CLIPSeg text-prompt segmentation.

        Ports the CLIPSeg leg of image_processing._process_handheld_item_batched (the live
        jewelry route sends the frame there; FASHN — a human parser — returns nothing on a
        watch/ring, so CLIPSeg with the GPT-4V prompt does the actual extraction). Pure CLIPSeg
        here is faithful to that outcome for jewelry_only frames.
        """
        import contextlib
        import os
        import tempfile

        import numpy as np
        from PIL import Image

        from services.computer_vision import CLIPSegClothingSegmentor

        prompt = analysis.get("clipseg_prompt") or "clothing item being held"
        if self._clipseg is None:
            self._clipseg = CLIPSegClothingSegmentor()

        rgb = np.asarray(self._ensure_rgb(frame))
        fd, temp_path = tempfile.mkstemp(suffix=".jpg")
        os.close(fd)
        try:
            Image.fromarray(rgb).save(temp_path, format="JPEG")
            image_array, mask = self._clipseg.segment_with_prompt(
                image_path=temp_path, text_prompt=prompt, threshold=0.4
            )
        finally:
            with contextlib.suppress(OSError):
                os.unlink(temp_path)

        cutout = self._clipseg.crop_clothing_item(image_array, mask)
        if cutout is None:
            return [], {"segmentation_model_primary": "clipseg", "total_items_segmented": 0}
        item = self._item_from_cutout(cutout, mask, self._detected_category(analysis), "clipseg")
        return [item], {"segmentation_model_primary": "clipseg", "total_items_segmented": 1}

    def _run_rembg(self, frame: Any, analysis: dict) -> tuple[list[Any], dict]:
        """Non-worn (handheld / laid_flat) route — rembg background removal.

        Ports the segmentation core of image_processing._process_nonworn_item_bg_removal:
        u2net primary -> isnet-general-use fallback on a suspicious/fragmented mask -> FASHN
        handheld pipeline if both bg-removal models fail. FASHN needs a body to parse against, so
        a held-up / laid-flat garment segments far better via background removal. Embedding /
        semantics / disk-save stay downstream, so this returns only (items, meta).
        """
        import numpy as np
        import rembg
        from PIL import Image

        image_pil = Image.fromarray(np.asarray(self._ensure_rgb(frame))).convert("RGB")
        orig_size = image_pil.size  # (w, h)

        model_name = self._nonworn_model or "u2net"
        if self._bg_session is None:
            self._bg_session = rembg.new_session(model_name)

        # Downscale to 1024px max side (matches the live benchmark conditions).
        max_side = 1024
        if max(orig_size) > max_side:
            scale = max_side / max(orig_size)
            proc_img = image_pil.resize((int(orig_size[0] * scale), int(orig_size[1] * scale)), Image.LANCZOS)
        else:
            proc_img = image_pil

        mask, used_model = self._rembg_mask(proc_img, orig_size, model_name)
        if mask is None:
            # Both bg-removal models failed -> FASHN handheld pipeline (live parity).
            return self._run_fashn(frame)

        # Binarized mask -> RGBA cutout, cropped to content (transparent padding removed).
        orig_array = np.asarray(image_pil)
        rgba = np.dstack([orig_array, (mask * 255).astype(np.uint8)])
        cutout_pil = Image.fromarray(rgba, mode="RGBA")
        bbox = cutout_pil.getbbox()
        if bbox:
            cutout_pil = cutout_pil.crop(bbox)

        item = self._item_from_cutout(np.asarray(cutout_pil), mask, self._detected_category(analysis), used_model)
        return [item], {"segmentation_model_primary": used_model, "total_items_segmented": 1}

    def _rembg_mask(self, proc_img, orig_size, model_name):
        """Run rembg + quality gate with an isnet-general-use fallback. Returns
        (binary_mask 0/1 at ORIGINAL resolution, used_model), or (None, None) if both models
        produce an unusable mask (caller falls back to FASHN)."""
        import rembg

        mask = self._rembg_once(self._bg_session, proc_img, orig_size)
        if self._mask_quality(mask)[0]:
            return mask, model_name

        if self._bg_fallback_session is None:
            self._bg_fallback_session = rembg.new_session("isnet-general-use")
        mask = self._rembg_once(self._bg_fallback_session, proc_img, orig_size)
        if self._mask_quality(mask)[0]:
            return mask, "isnet-general-use"
        return None, None

    @staticmethod
    def _rembg_once(session, proc_img, orig_size):
        """One rembg pass -> binary (0/1) alpha mask at `orig_size` (w, h). u2net emits a
        gradient alpha; binarize at 128 so downstream expects a FASHN-like binary mask."""
        import numpy as np
        import rembg
        from PIL import Image

        result = rembg.remove(proc_img, session=session).convert("RGBA")
        if result.size != orig_size:
            result = result.resize(orig_size, Image.LANCZOS)
        alpha = np.asarray(result.getchannel("A"))
        return (alpha > 128).astype(np.uint8)

    @staticmethod
    def _mask_quality(mask) -> tuple[bool, str | None]:
        """Live parity with _process_nonworn_item_bg_removal's two gates:
        (1) mask area ratio within [0.05, 0.90]; (2) at most 3 *significant* connected
        components (each > 2% of pixels), catching fragmentation. Returns (ok, reason)."""
        import cv2
        import numpy as np

        total = mask.shape[0] * mask.shape[1]
        area_ratio = mask.sum() / total if total else 0.0
        if area_ratio < 0.05 or area_ratio > 0.90:
            return False, f"area_ratio={area_ratio:.3f}"

        num_labels, labeled = cv2.connectedComponents(mask)
        if num_labels > 1:  # label 0 is background
            significant = sum(1 for lbl in range(1, num_labels) if np.sum(labeled == lbl) > mask.size * 0.02)
            if significant > 3:
                return False, f"fragmented={significant}"
        return True, None

    @staticmethod
    def _detected_category(analysis: dict) -> str:
        """GPT-4V's category for the non-classifying segmentors (rembg/CLIPSeg have no seg class).
        Mirrors the live path, which takes category from batched semantics for these routes.
        (Bonus: sidesteps FASHN's footwear='top' mislabel — GPT-4V's base_category is used.)"""
        detected = analysis.get("items_detected") or []
        if detected and isinstance(detected[0], dict):
            return detected[0].get("base_category") or detected[0].get("base_type") or ""
        return ""

    @staticmethod
    def _bbox_from_mask(mask) -> tuple[int, int, int, int]:
        """(x1, y1, x2, y2) enclosing the non-zero mask region; (0,0,0,0) for an empty mask."""
        import numpy as np

        ys, xs = np.where(np.asarray(mask) > 0)
        if xs.size == 0:
            return (0, 0, 0, 0)
        return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)

    @staticmethod
    def _item_from_cutout(cutout_rgba, mask_full, category: str, model_used: str):
        """Wrap a segmentor cutout (RGBA numpy) into an ExtractedItem so extract_seen_items can
        read `.cutout_png` + `.category`. class_id=-1 marks a non-FASHN (classless) segmentor."""
        from services.computer_vision import ExtractedItem

        return ExtractedItem(
            class_id=-1,
            category=category,
            mask=mask_full,
            bbox=LocalSegmenter._bbox_from_mask(mask_full),
            cutout_png=cutout_rgba,
            item_metadata={"model_used": model_used},
        )
