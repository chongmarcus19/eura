"""Guard for eura_mcp.profiles._write_owned + the Wave-3 seeding-fidelity additions.

Regression guard for audit #1: the buildloop persona seeder INSERTed owned items into
closet_items WITHOUT `category`, which is NOT NULL — crashing the whole seed transaction. This
was never caught because the selftest that exercises it isn't pytest-collected (needs a DB). This
test fakes the cursor and proves `category` is now supplied and non-null.

Wave 3 item ① (seeding fidelity) adds: a real FashionCLIP `text_embedding` + tier-anchored
`confidence` on heard rows, and a `seed_closet_from_photos` seen-track builder. These stay
offline/hermetic here — the FashionCLIP loader is monkeypatched so no model is fetched.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import eura_mcp.profiles as profiles
from eura_mcp.profiles import ProfileError, _vector_literal, _write_owned, seed_closet_from_photos


@pytest.fixture(autouse=True)
def _no_model_load(monkeypatch):
    """Keep these unit tests hermetic: never load/fetch FashionCLIP. Default to a deterministic
    fake 512-d vector so the embedding path is exercised without the heavy model."""
    monkeypatch.setattr(profiles, "_text_embed", lambda text: [0.01] * 512)


class _FakeCursor:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params):
        self.calls.append((sql, params))


def test_write_owned_supplies_non_null_category():
    cur = _FakeCursor()
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", ["oxford shirt", "chelsea boots"])
    assert len(cur.calls) == 2
    for sql, params in cur.calls:
        assert "category" in sql  # column present in the INSERT
        # params: (user_uuid, name, category, subcategory, confidence, semantic_data_json, text_embedding)
        assert params[2], "category must be non-null (closet_items.category is NOT NULL)"


def test_write_owned_skips_empty_and_none_owns():
    cur = _FakeCursor()
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", None)
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", ["", None])
    assert cur.calls == []


def test_write_owned_writes_real_text_embedding_and_tiered_confidence():
    """Wave 3 ①: heard rows carry a REAL text_embedding (as a pgvector `::vector` literal) and a
    tier-anchored confidence (heard = 0.6 via assign_confidence), not a flat hardcoded value."""
    cur = _FakeCursor()
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", ["navy field jacket"])
    sql, params = cur.calls[0]
    assert "text_embedding" in sql and "%s::vector" in sql, "embedding column + cast must be in the INSERT"
    # confidence at index 4 comes from assign_confidence(source='heard') == 0.6
    assert params[4] == pytest.approx(0.6), "heard confidence must be tier-anchored, not arbitrary"
    # text_embedding at index -1 is a pgvector literal string of a 512-d vector
    emb = params[-1]
    assert isinstance(emb, str) and emb.startswith("[") and emb.endswith("]")
    assert emb.count(",") == 511, "must be a 512-d vector literal"


def test_write_owned_null_embedding_when_model_unavailable(monkeypatch):
    """If CV weights are absent, _text_embed returns None and the row is written with NULL
    text_embedding (mig 042 permits NULL on heard rows) — seeding must not fail."""
    monkeypatch.setattr(profiles, "_text_embed", lambda text: None)
    cur = _FakeCursor()
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", ["oxford shirt"])
    _sql, params = cur.calls[0]
    assert params[-1] is None, "NULL embedding when the model is unavailable"


def test_vector_literal_formatting():
    assert _vector_literal(None) is None
    assert _vector_literal([]) is None
    assert _vector_literal([1.0, 2.5, -0.5]) == "[1.0,2.5,-0.5]"


# --------------------------------------------------------------------------- #
# seed_closet_from_photos — input-guard paths (CV-free; the real ingest path is
# exercised live, not in unit tests).
# --------------------------------------------------------------------------- #
class _FakeConn:
    def __init__(self):
        self.cursor_obj = _FakeCursor()

    def cursor(self):
        return self.cursor_obj

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeDb:
    def __init__(self):
        self.conn = _FakeConn()

    def get_connection(self):
        return self.conn


class _FakePool:
    def __init__(self):
        self.invalidated = []

    def invalidate(self, uid):
        self.invalidated.append(uid)
        return 0


def test_seed_closet_from_photos_rejects_non_test_slug():
    with pytest.raises(ProfileError):
        seed_closet_from_photos(_FakeDb(), _FakePool(), "real_user_123", "/tmp/whatever")


def test_seed_closet_from_photos_raises_on_missing_folder(tmp_path):
    missing = tmp_path / "does_not_exist"
    with pytest.raises(ProfileError):
        seed_closet_from_photos(_FakeDb(), _FakePool(), "test_photos_01", str(missing))


def test_seed_closet_from_photos_empty_folder_is_a_noop(tmp_path):
    """An empty (but valid) folder creates the user row, invalidates the pool, and never touches
    the heavy CV stack (deps are only built when there's a photo to ingest)."""
    (tmp_path / "notes.txt").write_text("not an image")  # non-image ignored by the extension filter
    pool = _FakePool()
    out = seed_closet_from_photos(_FakeDb(), pool, "test_photos_01", str(tmp_path))
    assert out["photos_found"] == 0
    assert out["inserted"] == 0 and out["merged"] == 0
    assert out["status"] == "closet_seeded_from_photos"
    assert pool.invalidated, "pool must be invalidated so the next send_message reloads the closet"


# --------------------------------------------------------------------------- #
# End-to-end pgvector write path (real DB, deterministic vector — no model).
# The fake-cursor tests above prove the SQL SHAPE; this proves the `%s::vector`
# cast + column actually round-trip a 512-d vector through Postgres/pgvector.
# The autouse fixture supplies a fixed [0.01]*512 so no FashionCLIP is loaded.
# Uses the real DB (project convention) under a test_ slug and cleans up via reset.
# --------------------------------------------------------------------------- #
def test_seed_profile_writes_pgvector_text_embedding_end_to_end():
    try:
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()
    except Exception as e:  # no DB reachable in this environment
        pytest.skip(f"DB unavailable: {e}")

    from eura_mcp.profiles import reset_profile, seed_profile, slug_to_uuid

    slug = "test_w3_pgvector_e2e_guard"
    pool = _FakePool()
    reset_profile(db, pool, slug)  # start clean
    try:
        seed_profile(db, pool, slug, taste_identity=None, known_facts=None, owns=["navy field jacket"])
        uid = slug_to_uuid(slug)
        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT source, confidence, (text_embedding IS NOT NULL) AS has_emb, "
                "vector_dims(text_embedding::vector) AS dims FROM closet_items WHERE user_id = %s",
                (uid,),
            )
            row = cur.fetchone()
        assert row is not None, "seeded heard item must persist to closet_items"
        assert row["source"] == "heard"
        assert row["has_emb"] is True, "text_embedding must round-trip through the ::vector cast"
        assert row["dims"] == 512, "must persist as a full 512-d FashionCLIP vector"
        assert float(row["confidence"]) == pytest.approx(0.6), "heard confidence must be tier-anchored"
    finally:
        reset_profile(db, pool, slug)  # always clean up the test_ user
