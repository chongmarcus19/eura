"""extract_seen_items — the pure orchestrator of the seen-items pipeline.

This is the single canonical extractor the founder-lane wires prod against (#266): the
voice fire-and-forget hook and a de-scoped `image_processing` both call it, so there is one
extraction core, not a third parallel pipeline. It does zero I/O and has zero controller
coupling — segmentation and embedding are INJECTED:

    items, meta = extract_seen_items(frame, segmenter=seg, embed_fn=embed)

  - `segmenter` is a `Segmenter` (the interface that OWNS the GPT-4V capture-type classify +
    dispatch + `segment_with_fallback`). Prod injects `LocalSegmenter`/`ModalSegmenter`
    (founder-lane, lifted from `image_processing.py`'s router); the harness injects a fake or
    a frozen replay. `.segment(frame)` returns `(items, meta)` where each item is an
    `ExtractedItem`-shaped struct that ALREADY carries its `cutout_png` (Stage-2 of
    `segment_with_fallback`), so we never re-derive crops (Fable #3).
  - `embed_fn(cutout) -> sequence[float]` is the FashionCLIP image embedder (prod injects a
    wrapper that PIL-converts the cutout; the harness injects a fake/frozen). We keep the
    result as a plain `list[float]` on the SeenItem — no numpy leaks into the DB-shaped struct.
  - `vision_fn(cutout) -> dict | None` is OPTIONAL (kept per the rev-3 reconciliation): a
    text side-description (mirrors `vision_color.py` / `_extract_item_semantics`) that can
    refine description/color/brand and, if it returns one, supply a text_embedding. No-op when
    None.
"""

from __future__ import annotations

from typing import Any, Protocol

from services.closet.confidence import assign_confidence
from services.closet.mapping import seg_class_to_role
from services.closet.seen_item import SeenItem

# Placeholders the vision classify returns when it could NOT read a brand. They must never reach
# closet_items.brand: the column drives the phrasing tiers (root CLAUDE.md — bought/seen items get
# named, "your Taylor Stitch blazer"), so a literal "unknown" on the row would be spoken back at the
# user as a brand. NULL is the correct and expected value for an unbranded/unreadable garment.
_NON_BRANDS = frozenset(
    {
        "",
        "none",
        "null",
        "n/a",
        "na",
        "unknown",
        "unbranded",
        "no brand",
        "not visible",
        "unclear",
        "generic",
        "unidentified",
    }
)


def _clean_brand(value) -> str | None:
    """Normalize a vision-reported brand to a real name or None. Never invents."""
    if not isinstance(value, str):
        return None
    brand = " ".join(value.split())
    return brand if brand and brand.lower() not in _NON_BRANDS else None


class Segmenter(Protocol):
    """The injected segmentation interface (owns classify + route + segment_with_fallback).

    Implementations: `LocalSegmenter`/`ModalSegmenter` in prod (founder-lane), a fake/frozen
    one in the harness. `segment` returns `(items, meta)` where each item exposes at least
    `.category` (str), `.cutout_png` (the extracted crop, or None), and optionally
    `.semantics` (dict) and `.item_metadata` (dict). `meta` carries frame-level provenance
    (e.g. `image_type`, fallback counts).
    """

    def segment(self, frame: Any) -> tuple[list[Any], dict]: ...


def extract_seen_items(
    frame: Any,
    *,
    segmenter: Segmenter,
    embed_fn,
    vision_fn=None,
    user_id: str | None = None,
    max_items: int = 5,
) -> tuple[list[SeenItem], dict]:
    """Segment a frame → embed each crop → map → confidence → list[SeenItem], plus meta.

    Per-item failures (a missing cutout, or an embed error) are counted into `meta` and the
    item is skipped, yielding a partial list — this is the fire-and-forget loss surface the
    harness measures. A segmenter that raises is NOT caught here; the caller (the harness's
    `ingest_photo`, or the prod hook) owns photo-level failure counting.
    """
    items, seg_meta = segmenter.segment(frame)
    meta: dict = dict(seg_meta or {})
    image_type = meta.get("image_type")

    seen: list[SeenItem] = []
    item_failures = 0

    for ext in items[:max_items]:
        cutout = getattr(ext, "cutout_png", None)
        if cutout is None:
            # The segmenter owns crop extraction (segment_with_fallback fills cutout_png);
            # a missing crop means this item failed segmentation Stage-2 — skip + count.
            item_failures += 1
            continue

        # Any per-item hiccup (embed error, bad category, missing field) is isolated to ONE
        # item failure, never lost as the whole photo — that isolation is what the harness's
        # ingest_failure axis measures for the fire-and-forget path.
        try:
            embedding = embed_fn(cutout)
            image_embedding = embedding.tolist() if hasattr(embedding, "tolist") else list(embedding)

            semantics: dict = dict(getattr(ext, "semantics", None) or {})
            subcategory = semantics.get("subcategory") or semantics.get("base_category")
            description = semantics.get("description")
            color = semantics.get("color")
            # The classify already read the garment; if it could make out a logo/wordmark, that's
            # the only brand evidence a photo ever carries. Anything unreadable stays None (see
            # _clean_brand) — a guessed brand poisons the phrasing tiers.
            brand = _clean_brand(semantics.get("brand"))
            text_embedding = None

            if vision_fn is not None:
                vinfo = vision_fn(cutout) or {}
                description = vinfo.get("description", description)
                color = vinfo.get("color", color)
                brand = _clean_brand(vinfo.get("brand")) or brand
                text_embedding = vinfo.get("text_embedding")
                if vinfo:
                    semantics["vision"] = vinfo

            category, layer_position, _look_role = seg_class_to_role(ext.category, subcategory)

            semantics["image_type"] = image_type
            semantics.setdefault("is_jewelry", bool(getattr(ext, "is_jewelry", False)))

            seen.append(
                SeenItem(
                    user_id=user_id,
                    name=description,
                    category=category,
                    subcategory=subcategory,
                    color=color,
                    brand=brand,
                    layer_position=layer_position,
                    source="seen",
                    confidence=assign_confidence(source="seen"),
                    image_embedding=image_embedding,
                    text_embedding=text_embedding,
                    semantic_data=semantics,
                )
            )
        except Exception:
            item_failures += 1
            continue

    meta["extract_item_failures"] = item_failures
    meta["extract_items_out"] = len(seen)
    return seen, meta
