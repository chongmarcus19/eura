"""Unit tests for the heard-item write path (conversational_entry_service.extract_and_save_entries).

The extractor now writes owned garments the user mentions into closet_items as source='heard'
rows (text-only, heard confidence anchor) rather than the retired conversational_entries store.
Model/LLM and DB are faked so this runs offline.
"""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.closet.confidence import HEARD_DEFAULT
from services.memory import conversational_entry_service as ces


@pytest.fixture(autouse=True)
def _stub_text_embedder(monkeypatch):
    """Keep these offline: never load FashionCLIP. Default to a deterministic fake 512-d vector so
    the heard-embedding path is exercised without the model."""
    monkeypatch.setattr(ces, "safe_text_embedding", lambda text: [0.01] * 512)


class _FakeCursor:
    def __init__(self, existing_row=None):
        self._existing = existing_row
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        return self._existing


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self._cursor


class _FakeDB:
    """Captures add_seen_item calls; get_connection feeds the dedup SELECT/UPDATE."""

    def __init__(self, existing_row=None):
        self.cursor = _FakeCursor(existing_row)
        self.added = []

    def get_connection(self):
        return _FakeConn(self.cursor)

    def add_seen_item(self, **kwargs):
        self.added.append(kwargs)
        return "new-item-id"


class _FakeLLM:
    def __init__(self, items):
        self._items = items
        self.calls = 0

    async def analyze_with_text_async(self, **kwargs):
        self.calls += 1
        return {"items": self._items}


def _run(transcript, items, existing_row=None):
    db = _FakeDB(existing_row)
    llm = _FakeLLM(items)
    asyncio.run(ces.extract_and_save_entries(transcript, "sess-1", "user-1", db, llm))
    return db, llm


def test_prefilter_skips_llm_and_writes_on_no_ownership_signal():
    db, llm = _run("yeah okay what about shoes?", [{"text": "shoes", "confidence": 0.9}])
    assert llm.calls == 0  # regex pre-filter short-circuited before the LLM
    assert db.added == []


def test_owned_mention_writes_heard_closet_row():
    db, _ = _run(
        "I picked up a navy blazer last week",
        [{"text": "navy blazer", "item_type": "blazer", "confidence": 0.9}],
    )
    assert len(db.added) == 1
    row = db.added[0]
    assert row["source"] == "heard"
    assert row["confidence"] == HEARD_DEFAULT  # provenance anchor, not the 0.9 extraction score
    assert row["name"] == "navy blazer"
    assert row["last_referenced_at"] is not None
    assert row["semantic_data"]["heard"] is True
    assert row["semantic_data"]["normalized_text"] == "navy blazer"
    # heard items are now vector-searchable — a real FashionCLIP text_embedding is written
    assert row["text_embedding"] is not None and len(row["text_embedding"]) == 512


def test_heard_embedding_degrades_to_null_without_model(monkeypatch):
    """When CV weights are absent the embedder returns None; the heard row is still written, with
    a NULL text_embedding (mig 042 permits it) — extraction must never fail for lack of a model."""
    monkeypatch.setattr(ces, "safe_text_embedding", lambda text: None)
    db, _ = _run(
        "I picked up a navy blazer last week",
        [{"text": "navy blazer", "item_type": "blazer", "confidence": 0.9}],
    )
    assert len(db.added) == 1
    assert db.added[0]["text_embedding"] is None


def test_missing_item_type_still_writes_non_null_category():
    # The LLM sometimes omits item_type; category must still be derived (from the text) so the
    # NOT-NULL insert doesn't crash and lose the whole turn's items (audit #5).
    db, _ = _run(
        "I basically live in my navy blazer",
        [{"text": "navy blazer", "confidence": 0.9}],  # no item_type
    )
    assert len(db.added) == 1
    assert db.added[0]["category"]  # non-null, classified from the text
    assert db.added[0]["source"] == "heard"


def test_low_extraction_confidence_is_dropped():
    db, llm = _run(
        "I think I have a peacoat somewhere",
        [{"text": "peacoat", "item_type": "coat", "confidence": 0.5}],  # below CONFIDENCE_THRESHOLD 0.75
    )
    assert llm.calls == 1  # prefilter passed ("i have ... coat"), LLM ran
    assert db.added == []  # ...but the low-confidence item was filtered out


def test_duplicate_mention_touches_existing_instead_of_inserting():
    db, _ = _run(
        "yeah my navy blazer is great",
        [{"text": "navy blazer", "item_type": "blazer", "confidence": 0.9}],
        existing_row={"item_id": "existing-123"},
    )
    assert db.added == []  # no duplicate insert
    # An UPDATE ... last_referenced_at ran to refresh recency.
    assert any("UPDATE closet_items" in sql for sql, _ in db.cursor.executed)


# ---------------------------------------------------------------------------
# #11 — heard dedup key is normalized so article/determiner variants don't duplicate.
# ---------------------------------------------------------------------------
def test_normalize_heard_name_strips_articles_and_collapses_space():
    assert ces._normalize_heard_name("A Navy Blazer") == "navy blazer"
    assert ces._normalize_heard_name("the navy blazer") == "navy blazer"
    assert ces._normalize_heard_name("my  navy   blazer") == "navy blazer"
    assert ces._normalize_heard_name("those Jordans") == "jordans"
    assert ces._normalize_heard_name("a pair of loafers") == "loafers"
    assert ces._normalize_heard_name("navy blazer") == "navy blazer"  # already canonical


def test_normalize_heard_name_does_not_over_merge_distinct_items():
    # Different garments must stay distinct after normalization.
    assert ces._normalize_heard_name("a navy blazer") != ces._normalize_heard_name("a grey blazer")


def test_article_variant_dedups_against_stored_canonical_key():
    # Existing row was stored as "navy blazer"; a re-mention "a navy blazer" must produce the same
    # dedup key so it TOUCHES rather than inserting a second row.
    db, _ = _run(
        "I picked up a navy blazer",
        [{"text": "a navy blazer", "item_type": "blazer", "confidence": 0.9}],
        existing_row={"item_id": "existing-123"},
    )
    assert db.added == []  # deduped despite the leading "a"
    select_params = [params for sql, params in db.cursor.executed if "SELECT" in sql]
    assert select_params and select_params[0][-1] == "navy blazer"  # normalized key, article stripped
