"""Capture — the instrumented, importable seen-capture stage (plan §2.4 Stage 3).

This is the ingest half of `update_profile_from_images` (services/closet/profile.py) with a
harness instrumentation wrapper bolted on the OUTSIDE. The pipeline call stays byte-identical to
prod: `controller.closet_ingest.ingest_frame(frame, user_id=…, segmenter=…, embed_fn=…,
existing_fetch=…, insert_fn=…)`. We do NOT reimplement the loop — we wrap the injected seams so
the timing / token / null-attribute / crop-delta measurements live in the HARNESS, never inside
the product primitive (plan §2.4.2).

What the wrappers record per frame:
  - segment wall-clock, `crops` (FASHN cutouts emitted) vs `items_detected` (gpt-4o enumeration)
    — the crop↔semantics delta that sizes parked bug (ii);
  - per-crop embed wall-clock + count (FashionCLIP cost scales with crops);
  - DB round-trip per insert;
  - every persisted SeenItem (for the capture grader's null-attr / category / tier axes);
  - classify tokens when the segmenter surfaces them in `meta` (real CV) — None offline.

Model-load time is reported SEPARATELY (built once per batch, not per frame) so the Modal-spike
$/frame numbers stay honest.

NOTE on the pipeline call: we drive `extract_seen_items` + `persist_seen_item` DIRECTLY (the pure
core `controller.closet_ingest.ingest_frame` wraps), re-expressing its ~8-line body inline with the
in-frame dedup. We do NOT import `ingest_frame` because `controller/__init__` eagerly imports
`MiraController` (torch/CV), which would make these keyless offline tests pull the whole CV stack.
`_ingest_frame_body` below is kept byte-for-byte faithful to that wrapper (same seams, same
in-frame dedup append) so the sim exercises the identical extraction/persist path prod runs.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from services.closet.extract import extract_seen_items
from services.closet.persist import persist_seen_item
from services.closet.seen_item import SeenItem


@dataclass
class CaptureRecord:
    """One frame's capture outcome + instrumentation, carrying the sourcer's ground-truth tags."""

    sha: str
    persona_id: str | None
    expected_garments: list[str]
    route_hint: str
    origin: str
    # pipeline outcome
    extracted: int = 0
    inserted: int = 0
    merged: int = 0
    image_type: str | None = None
    route: str | None = None
    items_detected: int | None = None
    crops: int | None = None
    extract_item_failures: int = 0
    photo_failed: bool = False
    error: str | None = None
    items: list[SeenItem] = field(default_factory=list)  # the persisted (inserted) rows
    # instrumentation (ms)
    segment_ms: float | None = None
    embed_ms_total: float | None = None
    embed_count: int = 0
    db_ms_total: float | None = None
    total_ms: float | None = None
    classify_tokens: int | None = None

    @property
    def crop_detected_delta(self) -> int | None:
        """crops emitted minus gpt-4o items enumerated. >0 => orphan crops -> null-attr risk
        (parked bug ii). None when the segmenter didn't surface `items_detected`."""
        if self.crops is None or self.items_detected is None:
            return None
        return self.crops - self.items_detected


class _TimedSegmenter:
    """Wrap a Segmenter to time `.segment` and record crop / detected / route metadata."""

    def __init__(self, inner: Any, record: CaptureRecord):
        self._inner = inner
        self._rec = record

    def segment(self, frame: Any) -> tuple[list[Any], dict]:
        t0 = time.perf_counter()
        items, meta = self._inner.segment(frame)
        self._rec.segment_ms = (time.perf_counter() - t0) * 1000.0
        self._rec.crops = len(items)
        meta = meta or {}
        # `items_detected` is the gpt-4o enumeration count when the segmenter surfaces it (real CV
        # can add it to meta; the sim's fakes do). Absent -> the crop-delta axis reads N/A.
        det = meta.get("items_detected")
        self._rec.items_detected = len(det) if isinstance(det, list) else det
        self._rec.image_type = meta.get("image_type")
        self._rec.route = meta.get("route")
        self._rec.classify_tokens = meta.get("classify_tokens")
        return items, meta


def _timed_embed(inner, record: CaptureRecord):
    def _embed(cutout):
        t0 = time.perf_counter()
        out = inner(cutout)
        record.embed_ms_total = (record.embed_ms_total or 0.0) + (time.perf_counter() - t0) * 1000.0
        record.embed_count += 1
        return out

    return _embed


def _timed_insert(inner, record: CaptureRecord):
    def _insert(item: SeenItem):
        t0 = time.perf_counter()
        out = inner(item)
        record.db_ms_total = (record.db_ms_total or 0.0) + (time.perf_counter() - t0) * 1000.0
        return out

    return _insert


def _ingest_frame_body(
    frame, *, user_id, segmenter, embed_fn, existing_fetch, insert_fn, touch_fn, vision_fn, now, max_items
) -> tuple[dict, list[SeenItem]]:
    """The body of `controller.closet_ingest.ingest_frame`, inlined (see module docstring), also
    RETURNING the extracted items so the harness can grade them. Kept faithful: same seams, same
    in-frame dedup (a second near-identical crop in the SAME frame sees the first)."""
    items, meta = extract_seen_items(
        frame, segmenter=segmenter, embed_fn=embed_fn, vision_fn=vision_fn, user_id=user_id, max_items=max_items
    )
    existing = list(existing_fetch(user_id) or [])
    inserted = merged = 0
    for item in items:
        result = persist_seen_item(item, existing, insert_fn=insert_fn, touch_fn=touch_fn, now=now)
        if result.inserted:
            inserted += 1
            existing.append(item)
        elif result.action == "merged":
            merged += 1
    summary = {"user_id": user_id, "extracted": len(items), "inserted": inserted, "merged": merged, "meta": meta}
    return summary, items


@dataclass
class CaptureSession:
    """Drive the REAL ingest for one user, instrumented. Seams are injected (fakes offline,
    LocalSegmenter + FashionCLIP + closet_db live) — identical to `closet_ingest._build_ingest_deps`.
    """

    user_id: str
    segmenter: Any
    embed_fn: Any
    existing_fetch: Any
    insert_fn: Any
    touch_fn: Any = None
    vision_fn: Any = None
    now: datetime | None = None
    max_items: int = 5

    def ingest(self, sourced: Any) -> CaptureRecord:
        """Ingest one SourcedImage through the byte-identical `ingest_frame`, wrapped for metrics.

        A segmenter that raises is the PHOTO-failure case (the fire-and-forget crash) — recorded,
        never re-raised, so a batch keeps going (plan §8 reset-safety only matters at teardown).
        """
        rec = CaptureRecord(
            sha=getattr(sourced, "sha", ""),
            persona_id=getattr(sourced, "persona_id", None),
            expected_garments=list(getattr(sourced, "expected_garments", []) or []),
            route_hint=getattr(sourced, "route_hint", "worn"),
            origin=getattr(sourced, "origin", ""),
        )
        frame = getattr(sourced, "frame", sourced)
        t0 = time.perf_counter()
        try:
            summary, items = _ingest_frame_body(
                frame,
                user_id=self.user_id,
                segmenter=_TimedSegmenter(self.segmenter, rec),
                embed_fn=_timed_embed(self.embed_fn, rec),
                existing_fetch=self.existing_fetch,
                insert_fn=_timed_insert(self.insert_fn, rec),
                touch_fn=self.touch_fn,
                vision_fn=self.vision_fn,
                now=self.now,
                max_items=self.max_items,
            )
        except Exception as exc:  # photo failure (segmenter crashed before/at extract)
            rec.photo_failed = True
            rec.error = f"{type(exc).__name__}: {exc}"
            rec.total_ms = (time.perf_counter() - t0) * 1000.0
            return rec
        rec.total_ms = (time.perf_counter() - t0) * 1000.0
        rec.items = list(items)  # the extracted SeenItems, for the capture grader's attribute axes
        rec.extracted = summary["extracted"]
        rec.inserted = summary["inserted"]
        rec.merged = summary["merged"]
        meta = summary.get("meta") or {}
        rec.extract_item_failures = int(meta.get("extract_item_failures", 0))
        # route/image_type may only be in meta (not on the segmenter's return) — backfill.
        rec.route = rec.route or meta.get("route")
        rec.image_type = rec.image_type or meta.get("image_type")
        return rec

    def ingest_all(self, sourced_images: list[Any]) -> list[CaptureRecord]:
        return [self.ingest(s) for s in sourced_images]


def capture_summary(records: list[CaptureRecord]) -> dict:
    """Batch roll-up across a persona's frames (feeds the report's capture + cost sections)."""
    frames = len(records)
    inserted = sum(r.inserted for r in records)
    merged = sum(r.merged for r in records)
    photo_failures = sum(1 for r in records if r.photo_failed)
    item_failures = sum(r.extract_item_failures for r in records)
    seg_ms = [r.segment_ms for r in records if r.segment_ms is not None]
    embed_ms = [r.embed_ms_total for r in records if r.embed_ms_total is not None]
    total_ms = [r.total_ms for r in records if r.total_ms is not None]
    tokens = [r.classify_tokens for r in records if r.classify_tokens is not None]
    return {
        "frames": frames,
        "inserted": inserted,
        "merged": merged,
        "photo_failures": photo_failures,
        "item_failures": item_failures,
        "mean_segment_ms": round(sum(seg_ms) / len(seg_ms), 2) if seg_ms else None,
        "mean_embed_ms": round(sum(embed_ms) / len(embed_ms), 2) if embed_ms else None,
        "mean_total_ms": round(sum(total_ms) / len(total_ms), 2) if total_ms else None,
        "classify_tokens_total": sum(tokens) if tokens else None,
    }
