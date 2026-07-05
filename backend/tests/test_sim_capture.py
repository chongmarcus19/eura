"""CaptureSession: drives the real extract+persist core over fakes; records metrics; loss path."""

from __future__ import annotations

from sim_fakes import FakeCloset, RaisingSegmenter, photo_bytes

from services.sim.harness.capture import CaptureSession, capture_summary
from services.sim.harness.sourcer import SourcedImage


def _sourced(items, route_hint="worn", **kw):
    return SourcedImage(
        sha="s1",
        image_bytes=photo_bytes(items, **kw),
        expected_garments=[i.get("description", i["category"]) for i in items],
        route_hint=route_hint,
        persona_id="marcus",
        origin="test",
    )


def test_ingest_writes_rows_and_records_items_and_timing():
    closet = FakeCloset()
    session = CaptureSession(user_id="u1", **closet.capture_deps())
    img = _sourced(
        [
            {
                "category": "sneakers",
                "color": "white",
                "subcategory": "sneakers",
                "description": "white sneakers",
                "embedding": [1.0, 0.0, 0.0],
            }
        ]
    )
    rec = session.ingest(img)
    assert rec.extracted == 1 and rec.inserted == 1 and rec.merged == 0
    assert not rec.photo_failed
    assert rec.route == "fashn" and rec.image_type == "worn"
    assert rec.crops == 1 and rec.items_detected == 1 and rec.crop_detected_delta == 0
    assert rec.segment_ms is not None and rec.embed_ms_total is not None and rec.total_ms is not None
    assert rec.embed_count == 1
    (item,) = rec.items
    assert item.category == "shoes" and item.subcategory == "sneakers" and item.color == "white"
    assert item.source == "seen" and 0.85 <= item.confidence <= 0.95
    assert closet.rows["u1"][0]["category"] == "shoes"  # persisted


def test_crop_detected_delta_flags_orphan_crops():
    closet = FakeCloset()
    session = CaptureSession(user_id="u1", **closet.capture_deps())
    # 2 crops but classify enumerated only 1 -> delta 1 (the parked bug ii surface)
    img = _sourced(
        [
            {"category": "top", "subcategory": "suit", "description": "suit jacket", "embedding": [1.0, 0.0]},
            {"category": "pants", "subcategory": "trousers", "embedding": [0.0, 1.0]},
        ],
        items_detected=1,
    )
    rec = session.ingest(img)
    assert rec.crops == 2 and rec.items_detected == 1 and rec.crop_detected_delta == 1


def test_photo_failure_is_recorded_not_raised():
    closet = FakeCloset()
    deps = closet.capture_deps()
    deps["segmenter"] = RaisingSegmenter()
    session = CaptureSession(user_id="u1", **deps)
    rec = session.ingest(_sourced([{"category": "top", "embedding": [1.0]}]))
    assert rec.photo_failed and rec.error and "boom" in rec.error
    assert rec.extracted == 0 and rec.items == []


def test_in_frame_dedup_merges_identical_crop():
    closet = FakeCloset()
    session = CaptureSession(user_id="u1", **closet.capture_deps())
    # two identical embeddings in ONE frame -> the second sees the first (merge)
    img = _sourced(
        [
            {"category": "top", "subcategory": "tee", "description": "white tee", "embedding": [1.0, 0.0, 0.0]},
            {"category": "top", "subcategory": "tee", "description": "white tee", "embedding": [1.0, 0.0, 0.0]},
        ]
    )
    rec = session.ingest(img)
    assert rec.extracted == 2 and rec.inserted == 1 and rec.merged == 1
    assert len(closet.rows["u1"]) == 1  # only one row persisted


def test_crop_delta_is_none_when_segmenter_omits_items_detected():
    # Real LocalSegmenter meta has image_type but no items_detected -> the crop-delta axis reads N/A.
    import types

    class _NoDetected:
        def segment(self, frame):
            item = types.SimpleNamespace(category="top", cutout_png=[1.0, 0.0], semantics={}, is_jewelry=False)
            return [item], {"image_type": "worn"}

    closet = FakeCloset()
    deps = closet.capture_deps()
    deps["segmenter"] = _NoDetected()
    rec = CaptureSession(user_id="u1", **deps).ingest(_sourced([{"category": "top", "embedding": [1.0, 0.0]}]))
    assert rec.crops == 1 and rec.items_detected is None and rec.crop_detected_delta is None


def test_capture_summary_rolls_up_batch():
    closet = FakeCloset()
    session = CaptureSession(user_id="u1", **closet.capture_deps())
    recs = session.ingest_all(
        [
            _sourced(
                [
                    {
                        "category": "top",
                        "subcategory": "tee",
                        "description": "tee",
                        "embedding": [1.0, 0.0],
                        "color": "white",
                    }
                ],
                classify_tokens=100,
            ),
            _sourced(
                [
                    {
                        "category": "pants",
                        "subcategory": "jeans",
                        "description": "jeans",
                        "embedding": [0.0, 1.0],
                        "color": "blue",
                    }
                ],
                route_hint="nonworn",
                classify_tokens=120,
            ),
        ]
    )
    summary = capture_summary(recs)
    assert summary["frames"] == 2 and summary["inserted"] == 2
    assert summary["classify_tokens_total"] == 220
    assert summary["mean_total_ms"] is not None
