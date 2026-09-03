"""Tests for controller/closet_ingest.py — the fire-and-forget ingest glue.

`ingest_frame` is exercised end-to-end over the REAL extract_seen_items + persist_seen_item with
injected fakes (no models/DB/loop). `spawn_closet_ingest`'s ship-safe gate is verified separately.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import controller.closet_ingest as ingest_mod
from controller.closet_ingest import (
    _build_ingest_deps,
    _get_segmenter,
    _ingest_enabled,
    _row_to_seen_item,
    _run_invocation_cv,
    ingest_frame,
    spawn_closet_ingest,
    spawn_invocation_frame,
)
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


# ---------------------------------------------------------------------------
# Camera-into-voice Phase 2: ingest_frame surfaces cv_context (the SAME extract that persists to
# the closet also tells the coaching turn what's on the body), and spawn_invocation_frame fans an
# invocation frame to the rate-me photo slot.
# ---------------------------------------------------------------------------
def _ext(category, cutout, description):
    e = _FakeExt(category, cutout)
    e.semantics = {"description": description}  # extract maps semantics.description -> SeenItem.name
    return e


def test_ingest_frame_builds_cv_context_items_and_cold():
    seg = _FakeSegmenter([_ext("top", [1.0, 0.0], "navy blazer"), _ext("bottom", [0.0, 1.0], "grey trousers")])
    insert_fn, _ = _recording_db()
    summary = ingest_frame(
        "frame",
        user_id="u1",
        segmenter=seg,
        embed_fn=_embed_from_sentinel,
        existing_fetch=lambda uid: [],
        insert_fn=insert_fn,
    )
    cv = summary["cv_context"]
    assert set(cv["items"]) == {"navy blazer", "grey trousers"}  # what's worn, from the extract
    assert cv["closet_matches"] == []  # nothing in the closet yet
    assert cv["cold_identified"] is True  # both are new


def test_ingest_frame_cv_context_names_closet_matches():
    # A garment already owned -> merges -> rides cv_context.closet_matches (Eura can name it).
    existing = [
        SeenItem(
            item_id="e1",
            user_id="u1",
            category="top",
            name="navy blazer",
            image_embedding=_embed_from_sentinel([1.0, 0.0]),
        )
    ]
    seg = _FakeSegmenter([_ext("top", [1.0, 0.0], "navy blazer")])
    insert_fn, _ = _recording_db()
    summary = ingest_frame(
        "frame",
        user_id="u1",
        segmenter=seg,
        embed_fn=_embed_from_sentinel,
        existing_fetch=lambda uid: existing,
        insert_fn=insert_fn,
    )
    cv = summary["cv_context"]
    assert cv["closet_matches"] == ["navy blazer"]
    assert cv["cold_identified"] is False  # matched an owned item, nothing new


def test_spawn_invocation_frame_sets_rate_me_photo_even_when_ingest_disabled(monkeypatch):
    # The rate-me half is cheap + always runs (the FSM owns camera_active; the frame was the gap).
    # The CV half is skipped when the flag is off -> ship-safe, no event loop needed.
    monkeypatch.delenv("CLOSET_INGEST_ENABLED", raising=False)
    frames = []

    class _State:
        latest_cv_context = None

    class _Ctrl:
        state = _State()

        def set_frame(self, b, **_):
            frames.append(b)

    class _Sess:
        user_id = "u1"

    assert spawn_invocation_frame(_Sess(), _Ctrl(), b"jpegbytes") is None
    assert frames == [b"jpegbytes"], "rate-me frame must be set even with ingest disabled"


def test_spawn_invocation_frame_handles_missing_controller(monkeypatch):
    # No cached controller yet -> the rate-me set is skipped, and with the flag off it's a total no-op.
    monkeypatch.delenv("CLOSET_INGEST_ENABLED", raising=False)

    class _Sess:
        user_id = "u1"

    assert spawn_invocation_frame(_Sess(), None, b"jpegbytes") is None


def test_spawn_closet_ingest_noop_without_user_id(monkeypatch):
    monkeypatch.setenv("CLOSET_INGEST_ENABLED", "1")

    class _Sess:
        user_id = None

    assert spawn_closet_ingest(_Sess(), b"frame") is None


# ---------------------------------------------------------------------------
# #10 — CLOSET_INGEST_ENABLED is a real on/off switch, not a presence check.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", "enabled", " 1 "])
def test_ingest_enabled_true_values(monkeypatch, value):
    monkeypatch.setenv("CLOSET_INGEST_ENABLED", value)
    assert _ingest_enabled() is True


@pytest.mark.parametrize("value", ["0", "false", "FALSE", "no", "off", "", "  "])
def test_ingest_enabled_false_values(monkeypatch, value):
    # The whole point: CLOSET_INGEST_ENABLED=0 / =false must DISABLE, not enable.
    monkeypatch.setenv("CLOSET_INGEST_ENABLED", value)
    assert _ingest_enabled() is False


def test_ingest_enabled_unset_is_false(monkeypatch):
    monkeypatch.delenv("CLOSET_INGEST_ENABLED", raising=False)
    assert _ingest_enabled() is False


def test_spawn_closet_ingest_noop_when_flag_is_zero(monkeypatch):
    # Even with a valid user_id, "0" must be a no-op (regression guard for the truthy-string bug).
    monkeypatch.setenv("CLOSET_INGEST_ENABLED", "0")

    class _Sess:
        user_id = "u1"

    assert spawn_closet_ingest(_Sess(), b"frame") is None


# ---------------------------------------------------------------------------
# #6 — recency: new items are stamped last_referenced_at; merges call touch_fn.
# ---------------------------------------------------------------------------
def test_ingest_frame_stamps_last_referenced_at_on_new_items():
    seg = _FakeSegmenter([_FakeExt("top", [1.0, 0.0])])
    insert_fn, inserted = _recording_db()
    now = datetime(2026, 7, 5, tzinfo=timezone.utc)
    ingest_frame(
        "frame",
        user_id="u1",
        segmenter=seg,
        embed_fn=_embed_from_sentinel,
        existing_fetch=lambda uid: [],
        insert_fn=insert_fn,
        now=now,
    )
    assert inserted[0].last_referenced_at == now  # not NULL — decay/ordering have a basis


def test_ingest_frame_merge_calls_touch_fn_with_now():
    existing = [SeenItem(item_id="e1", user_id="u1", category="top", image_embedding=_embed_from_sentinel([1.0, 0.0]))]
    seg = _FakeSegmenter([_FakeExt("top", [1.0, 0.0])])
    insert_fn, inserted = _recording_db()
    touched = []
    now = datetime(2026, 7, 5, tzinfo=timezone.utc)
    summary = ingest_frame(
        "frame",
        user_id="u1",
        segmenter=seg,
        embed_fn=_embed_from_sentinel,
        existing_fetch=lambda uid: existing,
        insert_fn=insert_fn,
        touch_fn=lambda target, when: touched.append((target, when)),
        now=now,
    )
    assert summary["merged"] == 1
    assert inserted == []
    assert touched == [(existing[0], now)]  # recency bump on the matched row, with our clock


# ---------------------------------------------------------------------------
# #11 — dedup scope (ACTIVE+ARCHIVED) + resurrect-on-re-sight, in _build_ingest_deps.
# ---------------------------------------------------------------------------
class _FakeDB:
    def __init__(self):
        self.get_calls = []
        self.lifecycle_calls = []
        self.update_calls = []

    def get_user_items(self, uid, **kwargs):
        self.get_calls.append((uid, kwargs))
        return []

    def update_lifecycle_state(self, item_id, new_state):
        self.lifecycle_calls.append((item_id, new_state))
        return {"success": True}

    def update_item(self, item_id, user_id=None, **kwargs):
        self.update_calls.append((item_id, user_id, kwargs))
        return True


@pytest.fixture
def fake_deps(monkeypatch):
    fake_db = _FakeDB()
    monkeypatch.setattr("services.storage.closet_db.ClosetDatabase", lambda: fake_db)
    # Avoid importing/constructing the real segmenter (would pull CV deps).
    monkeypatch.setattr(ingest_mod, "_get_segmenter", lambda: object())
    deps = _build_ingest_deps("u1")
    return fake_db, deps


def test_existing_fetch_scopes_to_active_and_archived(fake_deps):
    fake_db, deps = fake_deps
    deps["existing_fetch"]("u1")
    _uid, kwargs = fake_db.get_calls[0]
    assert kwargs["lifecycle_states"] == ["ACTIVE", "ARCHIVED"]  # excludes OFFBOARDING/REMOVED
    assert kwargs["include_embeddings"] is True


def test_touch_fn_resurrects_archived_then_bumps_recency(fake_deps):
    fake_db, deps = fake_deps
    now = datetime(2026, 7, 5, tzinfo=timezone.utc)
    target = SeenItem(item_id="e1", user_id="u1", lifecycle_state="ARCHIVED")
    deps["touch_fn"](target, now)
    assert fake_db.lifecycle_calls == [("e1", "ACTIVE")]  # camera evidence brings it back
    assert fake_db.update_calls == [("e1", "u1", {"last_referenced_at": now})]


def test_touch_fn_active_bumps_recency_without_resurrecting(fake_deps):
    fake_db, deps = fake_deps
    now = datetime(2026, 7, 5, tzinfo=timezone.utc)
    target = SeenItem(item_id="e1", user_id="u1", lifecycle_state="ACTIVE")
    deps["touch_fn"](target, now)
    assert fake_db.lifecycle_calls == []  # already active — no transition
    assert fake_db.update_calls == [("e1", "u1", {"last_referenced_at": now})]


def test_touch_fn_noop_without_item_id(fake_deps):
    fake_db, deps = fake_deps
    deps["touch_fn"](SeenItem(item_id=None, user_id="u1", lifecycle_state="ARCHIVED"), datetime.now(timezone.utc))
    assert fake_db.lifecycle_calls == []
    assert fake_db.update_calls == []


# ---------------------------------------------------------------------------
# #4 — the GPT-4V classify builds a FRESH async client inside each asyncio.run
#      loop (a client cached across loops fails on frame 2+).
# ---------------------------------------------------------------------------
def test_classify_fn_builds_fresh_client_per_call(monkeypatch):
    monkeypatch.setattr(ingest_mod, "_segmenter", None)

    created = []
    closed = []

    class _FakeClient:
        def __init__(self):
            created.append(self)

        async def analyze_frame_comprehensive_async(self, image_data, include_clipseg_prompt=False):
            return {"image_type": "worn", "items_detected": []}

        async def close(self):
            closed.append(self)

    monkeypatch.setattr("services.llm.openai_client.OpenAIClient", _FakeClient)

    captured = {}

    class _FakeSeg:
        def __init__(self, classify_fn=None):
            captured["classify_fn"] = classify_fn

    monkeypatch.setattr("controller.local_segmenter.LocalSegmenter", _FakeSeg)

    _get_segmenter()
    classify_fn = captured["classify_fn"]

    # Two frames = two asyncio.run loops = two distinct clients, each closed (no reuse).
    classify_fn(b"frame1")
    classify_fn(b"frame2")
    assert len(created) == 2
    assert created[0] is not created[1]
    assert len(closed) == 2


class _LoopBoundClient:
    """Models AsyncOpenAI's httpx-pool loop affinity: the first event loop it runs on becomes its
    owner; a call from any LATER loop raises, exactly like a pool bound to a now-closed loop. This
    is the real shape of the #4 bug — a process-cached client reused across asyncio.run() loops."""

    instances: list = []

    def __init__(self):
        self._owner_loop = None
        _LoopBoundClient.instances.append(self)

    async def analyze_frame_comprehensive_async(self, image_data, include_clipseg_prompt=False):
        loop = asyncio.get_running_loop()
        if self._owner_loop is None:
            self._owner_loop = loop
        elif self._owner_loop is not loop:
            raise RuntimeError("Event loop is closed")  # httpx pool bound to the first loop
        return {"image_type": "worn", "items_detected": [], "ok": True}

    async def close(self):
        pass


def test_loop_bound_client_fixture_actually_models_the_bug():
    # Guard: prove the fixture has teeth. A SINGLE client reused across two asyncio.run() loops
    # (the pre-fix pattern) must fail on the second call — otherwise the fix-test below is vacuous.
    _LoopBoundClient.instances = []
    client = _LoopBoundClient()
    assert asyncio.run(client.analyze_frame_comprehensive_async(b"f1"))["ok"] is True
    with pytest.raises(RuntimeError):
        asyncio.run(client.analyze_frame_comprehensive_async(b"f2"))


def test_classify_fn_survives_across_loops(monkeypatch):
    # #4 regression: with the fix (client built INSIDE each asyncio.run loop), a second frame
    # classifies successfully instead of silently degrading to the generic fallback.
    monkeypatch.setattr(ingest_mod, "_segmenter", None)
    _LoopBoundClient.instances = []
    monkeypatch.setattr("services.llm.openai_client.OpenAIClient", _LoopBoundClient)

    captured = {}

    class _FakeSeg:
        def __init__(self, classify_fn=None):
            captured["classify_fn"] = classify_fn

    monkeypatch.setattr("controller.local_segmenter.LocalSegmenter", _FakeSeg)

    _get_segmenter()
    classify_fn = captured["classify_fn"]

    assert classify_fn(b"frame1")["ok"] is True
    assert classify_fn(b"frame2")["ok"] is True  # would raise (pre-fix) if the client were reused
    assert len(_LoopBoundClient.instances) == 2  # a fresh client per loop


# ---------------------------------------------------------------------------
# Camera-into-voice Phase 3: the invocation ack. The frame arrives on the sidecar socket but the
# turn that makes Eura speak arrives on the Hume socket — the phone holds her turn until this ack
# says the read has landed, so an ack that never fires (or raises) costs the user the interaction.
# ---------------------------------------------------------------------------
class _RecordingSession:
    def __init__(self, user_id="u1"):
        self.user_id = user_id
        self.sent = []

    async def send(self, message):
        self.sent.append(message)
        return True


def test_invocation_cv_read_reports_what_it_saw(monkeypatch):
    monkeypatch.setattr(ingest_mod, "_build_ingest_deps", lambda uid: {})
    monkeypatch.setattr(
        ingest_mod,
        "ingest_frame",
        lambda frame, user_id, **deps: {"cv_context": {"items": ["navy blazer", "grey trousers"]}},
    )
    session = _RecordingSession()

    class _State:
        current_frame = b"jpegbytes"

        def set_cv_context(self, cv):
            self.cv = cv

    class _Ctrl:
        state = _State()

    asyncio.run(_run_invocation_cv(session, "u1", _Ctrl(), b"jpegbytes"))

    # NOT invocation_frame_ready — nothing is holding Eura's turn on the slow read.
    assert session.sent == [{"type": "invocation_cv_ready", "cv_items": 2}]


def test_superseded_invocation_cv_cannot_overwrite_the_new_photo(monkeypatch):
    monkeypatch.setattr(ingest_mod, "_build_ingest_deps", lambda uid: {})
    monkeypatch.setattr(
        ingest_mod,
        "ingest_frame",
        lambda frame, user_id, **deps: {"cv_context": {"items": ["old white blouse"]}},
    )
    session = _RecordingSession()

    class _State:
        current_frame = b"new-photo"
        cv = None

        def set_cv_context(self, cv):
            self.cv = cv

    class _Ctrl:
        state = _State()

    ctrl = _Ctrl()
    asyncio.run(_run_invocation_cv(session, "u1", ctrl, b"old-photo"))

    assert ctrl.state.cv is None
    assert session.sent == [{"type": "invocation_cv_ready", "cv_items": 1}]


def test_cv_read_still_reports_when_it_blows_up(monkeypatch):
    monkeypatch.setattr(ingest_mod, "_build_ingest_deps", lambda uid: {})

    def _boom(frame, user_id, **deps):
        raise RuntimeError("vision died")

    monkeypatch.setattr(ingest_mod, "ingest_frame", _boom)
    session = _RecordingSession()

    asyncio.run(_run_invocation_cv(session, "u1", None, b"jpegbytes"))

    assert session.sent == [{"type": "invocation_cv_ready", "cv_items": 0}]


def test_send_never_raises_into_the_frame_path():
    class _Mute:  # a session with no send at all (torn-down socket)
        user_id = "u1"

    class _Broken:
        user_id = "u1"

        async def send(self, message):
            raise ConnectionResetError("socket went away")

    asyncio.run(ingest_mod._send(_Mute(), {"type": "invocation_frame_ready"}))  # must not raise
    asyncio.run(ingest_mod._send(_Broken(), {"type": "invocation_frame_ready"}))  # must not raise


def test_phone_is_released_as_soon_as_the_photo_is_set_not_after_the_cv_read(monkeypatch):
    """THE LATENCY FIX. The ack must fire off set_frame — synchronous, instant — and NOT wait on the
    ingest read (segment -> classify -> embed -> persist), which runs for tens of seconds. The first
    device test sat through 8s of dead air waiting on it and timed out anyway."""
    monkeypatch.setenv("CLOSET_INGEST_ENABLED", "1")
    monkeypatch.setattr(ingest_mod, "_build_ingest_deps", lambda uid: {})

    cv_started = asyncio.Event()
    release_cv = asyncio.Event()

    async def _never_finishing_cv(session, user_id, controller, frame_bytes):
        cv_started.set()
        await release_cv.wait()  # the slow read, still going

    monkeypatch.setattr(ingest_mod, "_run_invocation_cv", _never_finishing_cv)
    session = _RecordingSession()

    class _Ctrl:
        def set_frame(self, b, **_):
            pass

    async def _drive():
        spawn_invocation_frame(session, _Ctrl(), b"jpegbytes")
        await asyncio.sleep(0)  # let the ack task and the cv task both get scheduled
        await asyncio.sleep(0)
        assert cv_started.is_set(), "the cv read should have started"
        # ...and the phone is ALREADY free, with the read still in flight.
        assert session.sent == [{"type": "invocation_frame_ready", "frame_set": True}]
        release_cv.set()

    asyncio.run(_drive())


def test_invocation_acks_immediately_when_ingest_is_disabled(monkeypatch):
    # No CV read will run, so the phone must be released now rather than burning its ack timeout.
    monkeypatch.delenv("CLOSET_INGEST_ENABLED", raising=False)
    session = _RecordingSession()

    class _Ctrl:
        def set_frame(self, b, **_):
            pass

    async def _drive():
        spawn_invocation_frame(session, _Ctrl(), b"jpegbytes")
        await asyncio.sleep(0)  # let the fire-and-forget ack task run

    asyncio.run(_drive())

    assert session.sent == [{"type": "invocation_frame_ready", "frame_set": True}]


# ---------------------------------------------------------------------------
# Brand on the seen row (board #108 item 3). The GPT-4V classify is the only place a photo
# can yield a brand (a legible logo/wordmark); LocalSegmenter._attach_semantics threads its
# per-item block onto the segmented item, and extract_seen_items must carry it all the way to
# the kwargs closet_db.add_seen_item is called with. Asserted at the DB seam, not on the
# extractor, because the whole defect in #423 was a column nothing wrote.
# ---------------------------------------------------------------------------
def _ingest_one_with_classify(detected: dict):
    """Run ingest_frame over one crop whose classify block is `detected`, returning the kwargs
    the DB insert would receive."""
    from controller.local_segmenter import LocalSegmenter
    from services.closet import to_add_seen_item_kwargs

    exts = [_FakeExt("top", [1.0, 0.0])]
    # Exactly how prod attaches the classify's per-item semantics to a segmented item.
    LocalSegmenter._attach_semantics(exts, [detected])
    insert_fn, inserted = _recording_db()
    ingest_frame(
        "frame",
        user_id="u1",
        segmenter=_FakeSegmenter(exts),
        embed_fn=_embed_from_sentinel,
        existing_fetch=lambda uid: [],
        insert_fn=insert_fn,
    )
    assert len(inserted) == 1
    return to_add_seen_item_kwargs(inserted[0])


def test_seen_row_carries_a_brand_the_classify_read():
    kwargs = _ingest_one_with_classify({"base_type": "hoodie", "color": "navy", "brand": "Uniqlo"})
    assert kwargs["brand"] == "Uniqlo"
    assert kwargs["source"] == "seen"


@pytest.mark.parametrize("reported", [None, "", "   ", "none", "None", "unknown", "N/A", "no brand", "unbranded"])
def test_seen_row_never_writes_a_placeholder_brand(reported):
    # Vision says "unknown" constantly. A literal "unknown" on the row would be spoken back at
    # the user as a brand — NULL is the only correct value for an unreadable garment.
    kwargs = _ingest_one_with_classify({"base_type": "hoodie", "color": "navy", "brand": reported})
    assert kwargs["brand"] is None


def test_seen_row_brand_is_absent_when_classify_reports_no_brand_key():
    kwargs = _ingest_one_with_classify({"base_type": "hoodie", "color": "navy"})
    assert kwargs["brand"] is None
