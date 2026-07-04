"""Tests for services/closet/persist.py — the dedup-on-add persistence orchestration.

Pure/offline: the DB write is a fake `insert_fn`, so these never touch a database. The last
test is a drift guard tying persist.ROW_FIELDS to BOTH the SeenItem dataclass and the real
closet_db.add_seen_item signature — so the SeenItem->column mapping can't silently rot.
"""

from __future__ import annotations

import dataclasses
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.closet.persist import ROW_FIELDS, persist_seen_item, to_add_seen_item_kwargs
from services.closet.seen_item import SeenItem


def _emb(*vals) -> list[float]:
    """A 512-dim embedding whose direction is set by the first few components (rest zero)."""
    v = [0.0] * 512
    for i, x in enumerate(vals):
        v[i] = float(x)
    return v


def _recording_insert():
    """Fake insert_fn that records the items it was asked to persist and returns a fixed id."""
    seen = []

    def insert_fn(item):
        seen.append(item)
        return f"new-id-{len(seen)}"

    return insert_fn, seen


def test_new_item_is_inserted():
    insert_fn, inserted = _recording_insert()
    item = SeenItem(user_id="u", category="top", image_embedding=_emb(1, 0))
    result = persist_seen_item(item, existing=[], insert_fn=insert_fn)
    assert result.action == "inserted"
    assert result.inserted is True
    assert result.item_id == "new-id-1"
    assert inserted == [item]


def test_duplicate_is_merged_not_inserted():
    insert_fn, inserted = _recording_insert()
    existing = [SeenItem(item_id="e1", user_id="u", category="top", image_embedding=_emb(1, 0))]
    dup = SeenItem(user_id="u", category="top", image_embedding=_emb(1, 0))  # cos 1.0 -> Merge
    result = persist_seen_item(dup, existing, insert_fn=insert_fn)
    assert result.action == "merged"
    assert result.inserted is False
    assert result.target is existing[0]
    assert result.similarity >= 0.94
    assert inserted == []  # crucial: no duplicate row written


def test_merge_bumps_recency_via_touch_fn():
    insert_fn, _ = _recording_insert()
    touched = []
    existing = [SeenItem(item_id="e1", user_id="u", category="top", image_embedding=_emb(1, 0))]
    dup = SeenItem(user_id="u", category="top", image_embedding=_emb(1, 0))
    persist_seen_item(dup, existing, insert_fn=insert_fn, touch_fn=lambda t, now: touched.append((t, now)), now="NOW")
    assert touched == [(existing[0], "NOW")]


def test_ambiguous_is_inserted_but_flagged():
    insert_fn, inserted = _recording_insert()
    # Same cut, different colorway: cosine lands in [0.85, 0.94) -> Ambiguous.
    existing = [SeenItem(item_id="e1", user_id="u", category="top", image_embedding=_emb(1, 0))]
    near = SeenItem(user_id="u", category="top", image_embedding=_emb(0.9, 0.4358))  # cos ~0.9
    result = persist_seen_item(near, existing, insert_fn=insert_fn)
    assert result.action == "inserted_ambiguous"
    assert result.inserted is True
    assert result.item_id == "new-id-1"
    assert len(result.candidates) == 1  # the near-match is surfaced, not dropped
    assert inserted == [near]


def test_heard_item_without_image_vector_is_inserted():
    insert_fn, inserted = _recording_insert()
    # image_embedding None (a heard promotion) -> dedup returns New -> inserted, no crash.
    existing = [SeenItem(item_id="e1", user_id="u", category="top", image_embedding=_emb(1, 0))]
    heard = SeenItem(user_id="u", category="top", source="heard", image_embedding=None)
    result = persist_seen_item(heard, existing, insert_fn=insert_fn)
    assert result.action == "inserted"
    assert inserted == [heard]


def test_to_add_seen_item_kwargs_round_trips_fields():
    item = SeenItem(user_id="u", category="top", source="seen", confidence=0.9, color="navy")
    kwargs = to_add_seen_item_kwargs(item)
    assert set(kwargs) == set(ROW_FIELDS)
    assert kwargs["user_id"] == "u"
    assert kwargs["source"] == "seen"
    assert kwargs["confidence"] == 0.9
    assert kwargs["color"] == "navy"


def test_row_fields_match_seen_item_and_add_seen_item_signature():
    """Drift guard: ROW_FIELDS must equal the SeenItem fields AND be a subset of the real
    closet_db.add_seen_item parameters — so a rename on either side fails loudly here."""
    seen_fields = {f.name for f in dataclasses.fields(SeenItem)}
    assert set(ROW_FIELDS) == seen_fields, "ROW_FIELDS drifted from SeenItem fields"

    from services.storage.closet_db import ClosetDatabase

    params = set(inspect.signature(ClosetDatabase.add_seen_item).parameters) - {"self"}
    missing = set(ROW_FIELDS) - params
    assert not missing, f"add_seen_item is missing params for SeenItem fields: {sorted(missing)}"
