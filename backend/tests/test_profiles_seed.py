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
    def __init__(self, existing_normalized=None):
        self.calls = []
        # rows returned by the dedup preload SELECT (normalized names of existing heard items)
        self._existing = [{"n": n} for n in (existing_normalized or [])]

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchall(self):
        return self._existing

    @property
    def inserts(self):
        return [(s, p) for (s, p) in self.calls if "INSERT INTO closet_items" in s]

    @property
    def updates(self):
        return [(s, p) for (s, p) in self.calls if "UPDATE closet_items" in s]


# _write_owned INSERT param order (convergence rows #28/#32):
#   (user_uuid, name, category, subcategory, layer_position, confidence, semantic_json, text_embedding)
_CATEGORY_IDX = 2
_LAYER_IDX = 4
_CONFIDENCE_IDX = 5


def test_write_owned_supplies_non_null_category():
    cur = _FakeCursor()
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", ["oxford shirt", "chelsea boots"])
    inserts = cur.inserts
    assert len(inserts) == 2
    for sql, params in inserts:
        assert "category" in sql  # column present in the INSERT
        assert params[_CATEGORY_IDX], "category must be non-null (closet_items.category is NOT NULL)"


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
    sql, params = cur.inserts[0]
    assert "text_embedding" in sql and "%s::vector" in sql, "embedding column + cast must be in the INSERT"
    # confidence comes from assign_confidence(source='heard') == 0.6
    assert params[_CONFIDENCE_IDX] == pytest.approx(0.6), "heard confidence must be tier-anchored, not arbitrary"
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
    _sql, params = cur.inserts[0]
    assert params[-1] is None, "NULL embedding when the model is unavailable"


def test_write_owned_stamps_layer_position():
    """#28 convergence: heard rows carry a `layer_position` derived the same way prod's heard +
    seen writers do, so a seeded item occupies the same layer slot a real one would."""
    cur = _FakeCursor()
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", ["navy blazer"])
    sql, params = cur.inserts[0]
    assert "layer_position" in sql, "layer_position column must be in the INSERT"
    assert isinstance(params[_LAYER_IDX], str) and params[_LAYER_IDX], "layer_position must be a non-empty slot"


def test_write_owned_dedups_repeat_mentions_within_a_seed():
    """#32 convergence: a repeated item in one owns[] inserts once and touches recency instead of
    inflating the wardrobe with a duplicate row (mirrors prod _touch_existing_heard)."""
    cur = _FakeCursor()
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", ["navy tee", "navy tee"])
    assert len(cur.inserts) == 1, "duplicate mention must not create a second row"
    assert len(cur.updates) == 1, "the repeat must refresh last_referenced_at"


def test_write_owned_dedups_against_existing_heard_rows():
    """#32 cross-session: an item the persona already has an ACTIVE heard row for is touched, not
    re-inserted, on a re-seed without reset."""
    normalized = profiles._normalize_heard_name("navy tee")
    cur = _FakeCursor(existing_normalized=[normalized])
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", ["navy tee"])
    assert cur.inserts == [], "an already-owned heard item must not be re-inserted"
    assert len(cur.updates) == 1, "it must refresh recency instead"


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


def test_seed_closet_from_photos_aggregates_and_isolates_per_photo(tmp_path):
    """With injected ingest seams (no CV stack): totals sum across photos, and a photo whose
    ingest RAISES is captured as a per-photo error without aborting the rest of the run."""
    (tmp_path / "a.jpg").write_bytes(b"fake-a")
    (tmp_path / "b.jpg").write_bytes(b"fake-b")
    (tmp_path / "c.png").write_bytes(b"fake-c")

    def fake_build_deps(uid):
        return {"marker": uid}  # deps are opaque to the loop; just handed to ingest_frame

    calls = {"n": 0}

    def fake_ingest(frame, *, user_id, max_items, **deps):
        calls["n"] += 1
        if calls["n"] == 2:  # the middle photo fails — must not abort the run
            raise RuntimeError("simulated bad frame")
        return {"extracted": 2, "inserted": 2, "merged": 1}

    out = seed_closet_from_photos(
        _FakeDb(), _FakePool(), "test_photos_02", str(tmp_path), _build_deps=fake_build_deps, _ingest_frame=fake_ingest
    )
    assert out["photos_found"] == 3
    assert calls["n"] == 3, "every photo is attempted despite one failing"
    # two successes contribute 2+2 inserted / 1+1 merged; the failure contributes nothing
    assert out["inserted"] == 4 and out["merged"] == 2
    errors = [p for p in out["per_photo"] if "error" in p]
    assert len(errors) == 1 and "simulated bad frame" in errors[0]["error"]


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
                "SELECT source, confidence, layer_position, (text_embedding IS NOT NULL) AS has_emb, "
                "vector_dims(text_embedding::vector) AS dims FROM closet_items WHERE user_id = %s",
                (uid,),
            )
            row = cur.fetchone()
        assert row is not None, "seeded heard item must persist to closet_items"
        assert row["source"] == "heard"
        assert row["has_emb"] is True, "text_embedding must round-trip through the ::vector cast"
        assert row["dims"] == 512, "must persist as a full 512-d FashionCLIP vector"
        assert float(row["confidence"]) == pytest.approx(0.6), "heard confidence must be tier-anchored"
        assert row["layer_position"], "#28: heard rows must carry a derived layer_position"
    finally:
        reset_profile(db, pool, slug)  # always clean up the test_ user


# --------------------------------------------------------------------------- #
# Color-axis seeder (board #27 hole A / PR B color slice)                      #
# --------------------------------------------------------------------------- #
# Coaching renders TWO distinct color lines and must never collapse one into the
# other: analysis (what flatters, users.color_palette) vs preference (what he
# likes, user_style_dna.color_preferences.gravitates_toward). Before this, the
# seeder could write NEITHER, so both lines rendered blank in the sim.
from eura_mcp.profiles import _write_color_analysis, _write_color_preferences  # noqa: E402


def _json_arg(params, idx):
    """Extract the dict wrapped by psycopg2 Json in a captured param tuple."""
    val = params[idx]
    return getattr(val, "adapted", val)


def test_write_color_analysis_writes_users_color_palette():
    cur = _FakeCursor()
    analysis = {"season": "cool summer", "undertone": "cool", "best_colors": ["navy", "charcoal"]}
    _write_color_analysis(cur, "uuid-1", analysis)
    updates = [(s, p) for (s, p) in cur.calls if "UPDATE users" in s and "color_palette" in s]
    assert len(updates) == 1, "axis A must clean-write users.color_palette"
    _sql, params = updates[0]
    assert _json_arg(params, 0) == analysis
    assert params[1] == "uuid-1"


def test_write_color_preferences_writes_style_dna_gravitates():
    cur = _FakeCursor()
    _write_color_preferences(cur, "uuid-2", ["rust", "olive", "camel"])
    ins = [(s, p) for (s, p) in cur.calls if "user_style_dna" in s and "color_preferences" in s]
    assert len(ins) == 1, "axis B must upsert user_style_dna.color_preferences"
    sql, params = ins[0]
    # column-scoped upsert so it composes with _write_rejections on the same row
    assert "ON CONFLICT (user_id) DO UPDATE SET" in sql
    assert "color_preferences = EXCLUDED.color_preferences" in sql
    assert _json_arg(params, 1) == {"gravitates_toward": ["rust", "olive", "camel"]}


def test_write_color_helpers_noop_on_empty():
    cur = _FakeCursor()
    _write_color_analysis(cur, "u", None)
    _write_color_analysis(cur, "u", {})
    _write_color_preferences(cur, "u", None)
    _write_color_preferences(cur, "u", [])
    assert cur.calls == [], "no signal -> no write (mirrors _write_rejections/_write_taste_identity)"


def test_write_color_preferences_filters_falsy_terms():
    cur = _FakeCursor()
    _write_color_preferences(cur, "u", ["rust", "", None, "olive"])
    _, params = cur.calls[0]
    assert _json_arg(params, 1) == {"gravitates_toward": ["rust", "olive"]}


def test_coaching_renders_both_color_axes_distinctly():
    """The payoff: a persona with DIVERGENT analysis vs preference colors makes
    coaching render both, labeled, without collapsing them."""
    from prompts.eura_coaching_system import build_coaching_prompt

    ctx = {
        "color_palette": {"season": "cool summer", "undertone": "cool", "best_colors": ["navy", "charcoal", "emerald"]},
        "color_preferences": {"gravitates_toward": ["rust", "mustard", "olive"]},
    }
    prompt = build_coaching_prompt(ctx)
    analysis_line = next(ln for ln in prompt.splitlines() if "flatter him (color analysis)" in ln)
    pref_line = next(ln for ln in prompt.splitlines() if "gravitates toward (stated preference)" in ln)
    # analysis carries the cool/flattering colors...
    assert "cool summer season" in analysis_line and "navy" in analysis_line
    assert "rust" not in analysis_line, "preference colors must NOT leak into the analysis line"
    # ...and preference carries the warm/liked colors, kept separate.
    assert "rust" in pref_line and "olive" in pref_line
    assert "navy" not in pref_line, "analysis colors must NOT leak into the preference line"


def test_seed_colors_e2e_both_axes_persist_and_compose():
    """DB-backed: seed divergent colors + rejections together and confirm both
    color columns persist AND the shared user_style_dna row keeps dislikes_constraints
    (column-scoped upserts must not clobber each other)."""
    try:
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()
    except Exception as e:  # no DB reachable
        pytest.skip(f"DB unavailable: {e}")

    from eura_mcp.profiles import reset_profile, seed_profile, slug_to_uuid

    slug = "test_color_axes_e2e_guard"
    pool = _FakePool()
    reset_profile(db, pool, slug)
    try:
        seed_profile(
            db,
            pool,
            slug,
            taste_identity=None,
            known_facts={"rejections": ["neon", "logos"]},
            colors={
                "analysis": {"season": "cool summer", "undertone": "cool", "best_colors": ["navy", "charcoal"]},
                "gravitates_toward": ["rust", "olive"],
            },
        )
        uid = slug_to_uuid(slug)
        user = db.get_user(uid)
        style = db.get_user_style_preferences(uid) or {}

        # axis A: users.color_palette
        assert (user or {}).get("color_palette", {}).get("season") == "cool summer"
        assert "navy" in (user or {}).get("color_palette", {}).get("best_colors", [])
        # axis B: user_style_dna.color_preferences.gravitates_toward
        assert style.get("color_preferences", {}).get("gravitates_toward") == ["rust", "olive"]
        # composition: rejections on the SAME row survived the color upsert
        assert "neon" in (style.get("dislikes_constraints", {}) or {}).get("attributes", [])
    finally:
        reset_profile(db, pool, slug)


def test_write_color_preferences_coerces_a_bare_string():
    """Author slip: colors={"gravitates_toward": "rust"} must not persist per-character
    entries (['r','u','s','t']) — the silent-garbage failure mode."""
    cur = _FakeCursor()
    _write_color_preferences(cur, "u", "rust")
    _, params = cur.calls[0]
    assert _json_arg(params, 1) == {"gravitates_toward": ["rust"]}


def test_inspect_profile_reads_the_user_row_once():
    """Guard the redundant-read regression: inspect_profile_async needs the users row for
    BOTH `exists` and the analysis color axis — it must not query it twice."""
    src = (Path(__file__).parent.parent / "eura_mcp" / "profiles.py").read_text()
    body = src.split("async def inspect_profile_async")[1].split("def inspect_profile(")[0]
    assert body.count("db.get_user(user_uuid)") == 1, "users row must be fetched once, not per-field"
