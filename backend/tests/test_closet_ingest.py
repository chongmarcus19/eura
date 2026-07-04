"""Tests for controller/closet_ingest.py — the fire-and-forget ingest glue.

`ingest_frame` is exercised end-to-end over the REAL extract_seen_items + persist_seen_item with
injected fakes (no models/DB/loop). `spawn_closet_ingest`'s ship-safe gate is verified separately.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.closet_ingest import _row_to_seen_item, ingest_frame, spawn_closet_ingest
from services.closet.seen_item import SeenItem


def test_row_to_seen_item_maps_columns_and_parses_string_embedding():
    row = {
        "item_id": "abc",
        "user_id": "u1",
        "category": "top",
        "subcategory": "hoodie",
        "color": "navy",
        "source": "seen",
        "confidence": 0.85,
        "image_embedding": "[0.1, 0.2, 0.3]",  # pgvector may hand back a string
    }
    item = _row_to_seen_item(row)
    assert isinstance(item, SeenItem)
    assert item.item_id == "abc"
    assert item.category == "top"
    assert item.subcategory == "hoodie"
    assert item.color == "navy"
    assert item.source == "seen"
    assert item.confidence == 0.85
    assert item.image_embedding == [0.1, 0.2, 0.3]  # parsed from the string form


def test_row_to_seen_item_handles_list_embedding_and_missing_fields():
    item = _row_to_seen_item({"item_id": "x", "image_embedding": [1.0, 2.0]})
    assert item.image_embedding == [1.0, 2.0]
    assert item.category is None
    assert item.lifecycle_state == "ACTIVE"  # default when absent


class _FakeExt:
    """Minimal ExtractedItem stand-in (category + cutout sentinel), mirrors test_closet_logic."""

    def __init__(self, category, cutout_png):
        self.category = category
        self.cutout_png = cutout_png
        self.semantics = None
        self.is_jewelry = False


class _FakeSegmenter:
    def __init__(self, exts, meta=None):
        self._exts = exts
        self._meta = meta or {"image_type": "worn"}

    def segment(self, frame):
        return list(self._exts), dict(self._meta)


def _embed_from_sentinel(cutout):
    """cutout is a short list of leading vector components; pad to 512."""
    v = [0.0] * 512
    for i, x in enumerate(cutout):
        v[i] = float(x)
    return v


def _recording_db():
    inserted = []

    def insert_fn(item):
        inserted.append(item)
        return f"id-{len(inserted)}"

    return insert_fn, inserted


def test_ingest_frame_extracts_and_inserts_new_items():
    seg = _FakeSegmenter([_FakeExt("top", [1.0, 0.0]), _FakeExt("bottom", [0.0, 1.0])])
    insert_fn, inserted = _recording_db()
    summary = ingest_frame(
        "frame",
        user_id="u1",
        segmenter=seg,
        embed_fn=_embed_from_sentinel,
        existing_fetch=lambda uid: [],
        insert_fn=insert_fn,
    )
    assert summary["extracted"] == 2
    assert summary["inserted"] == 2
    assert summary["merged"] == 0
    assert len(inserted) == 2


def test_ingest_frame_dedups_against_existing_closet():
    # Existing closet already has the exact item -> Merge -> not inserted.
    existing = [SeenItem(item_id="e1", user_id="u1", category="top", image_embedding=_embed_from_sentinel([1.0, 0.0]))]
    seg = _FakeSegmenter([_FakeExt("top", [1.0, 0.0])])
    insert_fn, inserted = _recording_db()
    summary = ingest_frame(
        "frame",
        user_id="u1",
        segmenter=seg,
        embed_fn=_embed_from_sentinel,
        existing_fetch=lambda uid: existing,
        insert_fn=insert_fn,
    )
    assert summary["inserted"] == 0
    assert summary["merged"] == 1
    assert inserted == []


def test_ingest_frame_in_frame_dedup_two_identical_crops():
    # Two identical crops in ONE frame: the second must see the first -> one insert, one merge.
    seg = _FakeSegmenter([_FakeExt("top", [1.0, 0.0]), _FakeExt("top", [1.0, 0.0])])
    insert_fn, inserted = _recording_db()
    summary = ingest_frame(
        "frame",
        user_id="u1",
        segmenter=seg,
        embed_fn=_embed_from_sentinel,
        existing_fetch=lambda uid: [],
        insert_fn=insert_fn,
    )
    assert summary["extracted"] == 2
    assert summary["inserted"] == 1
    assert summary["merged"] == 1
    assert len(inserted) == 1


def test_spawn_closet_ingest_is_noop_when_flag_unset(monkeypatch):
    monkeypatch.delenv("CLOSET_INGEST_ENABLED", raising=False)

    class _Sess:
        user_id = "u1"

    # Must not raise and must not require an event loop (returns before create_task).
    assert spawn_closet_ingest(_Sess(), b"frame") is None


def test_spawn_closet_ingest_noop_without_user_id(monkeypatch):
    monkeypatch.setenv("CLOSET_INGEST_ENABLED", "1")

    class _Sess:
        user_id = None

    assert spawn_closet_ingest(_Sess(), b"frame") is None
