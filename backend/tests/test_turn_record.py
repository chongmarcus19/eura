"""The per-turn record carrier — the properties the design rests on.

Board #127 holds the FIELD LIST as a draft until three genuinely-bad turns have
been identified. So these tests pin the CARRIER, not the cargo: none of them
assert that a particular field exists, and adding a field should not make any of
them fail. What they do pin is the four things that would quietly make the whole
table worthless:

  1. A producer buried in the call stack can write to the turn, and the write is
     visible to the emission point at the top — across the Task boundary that
     `asyncio.wait_for` creates. This is the entire mechanism; if it breaks, every
     record ships with only the fields hume.py wrote itself, and looks fine.
  2. The prefix hash tracks the CACHED prefix and nothing else. If the volatile
     SESSION CONTEXT leaked into it, the hash would differ on every turn, mid-
     session drift would be undetectable in the noise, and the cache-thrash
     question stays unanswerable.
  3. Nothing on the response path does I/O or raises. A diagnostic that can cost
     a turn is worse than no diagnostic.
  4. The payload survives the trip to JSONB.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.observability import turn_record
from services.observability.turn_record_store import _is_uuid, persist

SESSION = "11111111-1111-4111-8111-111111111111"
USER = "22222222-2222-4222-8222-222222222222"


@pytest.fixture(autouse=True)
def _isolate():
    """Each test starts with no open turn and its own turn numbering."""
    turn_record._TURN_SEQ.clear()
    turn_record._CURRENT.set(None)
    yield
    turn_record._CURRENT.set(None)
    turn_record._TURN_SEQ.clear()


# ---------------------------------------------------------------------------
# 1. The mechanism: producers write from the bottom, the top reads it back
# ---------------------------------------------------------------------------


def test_note_is_a_noop_when_no_turn_is_open():
    """Producers call note() unconditionally; off the CLM path there is no turn.

    Every producer site (intent_classifier, knowledge_selector, persona_client) is
    also reached by the sandbox harness, the eval scripts, and unit tests. If this
    raised, instrumentation would take down paths it was never meant to touch.
    """
    turn_record.note(intent="fashion_question", anything={"nested": [1, 2]})
    turn_record.append("mart_events", {"kind": "drop"})
    turn_record.record_prompt("some prompt")
    turn_record.record_mart_event({"kind": "card"})
    assert turn_record.current() is None


@pytest.mark.asyncio
async def test_a_producer_behind_wait_for_still_reaches_the_record():
    """The load-bearing property, and the one that fails silently if it breaks.

    hume.py calls `asyncio.wait_for(controller.process_user_request(...))`, and
    wait_for wraps the coroutine in a Task — which COPIES the context. A producer
    that did `ContextVar.set()` would write into the copy and vanish. Producers
    therefore MUTATE a shared object, and this test is what proves the shared
    object is genuinely shared across that boundary.
    """
    record = turn_record.begin_turn(session_id=SESSION, user_id=USER)

    async def deep_producer():
        # Two frames down, inside the Task wait_for made.
        await asyncio.sleep(0)
        turn_record.note(intent="shop_for_item", decided_by="regex_fast_path")
        turn_record.append("knowledge_selected", "denim_break_rule")

    await asyncio.wait_for(deep_producer(), timeout=5)

    assert record.intent == "shop_for_item"
    assert record.payload["decided_by"] == "regex_fast_path"
    assert record.payload["knowledge_selected"] == ["denim_break_rule"]


def test_turn_numbers_are_monotonic_per_session_and_independent_across_them():
    """Ordering can't come from conversation_history: it is truncated to 5 entries.

    session_state keeps only the last 5 exchanges, so the existing
    raw_session_logs.turn_number (len(conversation_history)) saturates at 5 and
    cannot order turn 6 against turn 20. This counter is why the table can.
    """
    other = "33333333-3333-4333-8333-333333333333"
    nums = [turn_record.begin_turn(session_id=SESSION, user_id=USER).turn_number for _ in range(7)]
    assert nums == [1, 2, 3, 4, 5, 6, 7]
    assert turn_record.begin_turn(session_id=other, user_id=USER).turn_number == 1
    assert turn_record.begin_turn(session_id=SESSION, user_id=USER).turn_number == 8


def test_session_numbering_is_bounded():
    """A long-lived worker must not accumulate one counter per session forever."""
    for i in range(turn_record._MAX_TRACKED_SESSIONS + 50):
        turn_record.begin_turn(session_id=f"sess-{i}", user_id=USER)
    assert len(turn_record._TURN_SEQ) <= turn_record._MAX_TRACKED_SESSIONS


def test_a_closed_record_refuses_late_writes():
    """Fire-and-forget work outliving its turn must not mutate a row being written.

    Extraction, distillation and card pushes are all dispatched without being
    awaited, and they inherit the turn's context. Without this, a background task
    finishing during the INSERT would mutate the dict psycopg2 is serialising.
    """
    record = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.note(intent="fashion_question")
    turn_record.close(record)

    turn_record.note(intent="shop_for_item", late="arrived after the turn")
    turn_record.append("mart_events", {"kind": "drop"})

    assert record.intent == "fashion_question"
    assert "late" not in record.payload
    assert "mart_events" not in record.payload


# ---------------------------------------------------------------------------
# 2. Prompt capture (board #127 — the settled half)
# ---------------------------------------------------------------------------

_PREFIX = "PERSONALITY CORE\nyou are Eura.\n\n---\n\nVOICE MODE\nkeep it short."
_VOLATILE = "\n\n---\n\nSESSION CONTEXT\nTranscript: what should I wear?\nAvoids: ['skinny jeans']"


def test_the_hash_covers_the_cached_prefix_and_not_the_volatile_block():
    """The whole point. A hash that moved every turn would flag nothing.

    ~15.4k of the ~16.8k-token prompt is the cached prefix; the SESSION CONTEXT
    block below the marker changes on every single turn by construction
    (transcript, items mentioned). If the hash included it, "the prefix changed
    mid-session" — the finding this table exists to surface — would be invisible.
    """
    r1 = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.record_prompt(_PREFIX + _VOLATILE)

    r2 = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.record_prompt(_PREFIX + "\n\n---\n\nSESSION CONTEXT\nTranscript: and with boots?")

    assert r1.prompt_prefix_sha256 == r2.prompt_prefix_sha256
    assert r1.payload["prompt"]["prefix_split"] is True
    # ...and the volatile halves, which differ, are both kept verbatim.
    assert "what should I wear?" in r1.payload["prompt"]["volatile"]
    assert "and with boots?" in r2.payload["prompt"]["volatile"]
    assert "['skinny jeans']" in r1.payload["prompt"]["volatile"]


def test_a_conditional_section_flipping_mid_session_moves_the_hash():
    """The finding, stated as a test.

    Eight of the fourteen conditional sections in eura_coaching_system.py can flip
    mid-session — voice_mode disappears when the camera opens, commerce sections
    appear once products have been shown, escalation follows coaching state. Each
    flip rebuilds the ~15.4k-token cached prefix. Paired with cache_write from
    #433, a hash that differs from the session's first hash is the evidence.
    """
    r1 = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.record_prompt(_PREFIX + _VOLATILE)

    camera_open = "PERSONALITY CORE\nyou are Eura."  # VOICE MODE section dropped
    r2 = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.record_prompt(camera_open + _VOLATILE)

    assert r1.prompt_prefix_sha256 != r2.prompt_prefix_sha256
    # Both prefixes are carried out, so the diff is actually available — which
    # once-per-session storage could not give you for the second one.
    assert r1._prefix_text != r2._prefix_text
    assert r2._prefix_text == camera_open


def test_a_prompt_without_the_marker_says_so_instead_of_pretending():
    """If the marker drifts from PersonaClient's, that must be visible.

    Silently hashing prefix+volatile would look like a prefix that changes every
    turn — indistinguishable from catastrophic cache thrash, and wrong.
    """
    record = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.record_prompt("a system prompt with no session context marker")
    assert record.payload["prompt"]["prefix_split"] is False
    assert record.prompt_prefix_sha256 is not None


def test_the_marker_matches_the_client_that_actually_splits_the_prompt():
    """Two copies of one constant; a drift here is a silent capture failure."""
    from services.llm import persona_client

    assert turn_record.SESSION_CONTEXT_MARKER == persona_client._SESSION_CONTEXT_MARKER


def test_a_second_coaching_call_in_one_turn_is_kept_not_overwritten():
    """A turn that called the model twice must not read as a turn that called once.

    The controller runs one handler per turn, so one call is the norm — but the
    dormant generation handlers use a second PersonaClient task, and last-write-
    wins would silently replace the coaching prompt that produced the answer with
    whatever ran after it. First call stays directly queryable; the extra is kept
    beside it rather than dropped.
    """
    record = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.record_prompt(_PREFIX + _VOLATILE)
    turn_record.record_llm_call({"task": "persona_response", "cache_read": 15400})

    first_hash = record.prompt_prefix_sha256
    turn_record.record_prompt("a totally different prompt with no marker")
    turn_record.record_llm_call({"task": "coaching_read", "cache_read": 0})

    # The promoted column and the queryable keys still describe the FIRST call...
    assert record.prompt_prefix_sha256 == first_hash
    assert record.payload["llm"]["task"] == "persona_response"
    assert record.payload["prompt"]["prefix_split"] is True
    # ...and nothing from the second was thrown away.
    extras = record.payload["extra_coaching_calls"]
    assert len(extras) == 2
    assert extras[0]["prompt"]["prefix_split"] is False
    assert extras[1]["llm"]["task"] == "coaching_read"


def test_the_stored_prefix_always_hashes_to_its_own_key():
    """The content-addressed invariant, checked at the pathological size.

    turn_prompt_prefixes is keyed BY the digest. Hashing the untruncated prompt
    while storing a truncated one would put a row in that table whose text does
    not hash to its own primary key — and every diff taken against it afterwards
    would be quietly wrong, with nothing to indicate it.
    """
    import hashlib

    record = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    giant = "P" * (turn_record.MAX_PREFIX_CHARS + 5_000)
    turn_record.record_prompt(giant + _VOLATILE)

    assert len(record._prefix_text) == turn_record.MAX_PREFIX_CHARS
    assert record.prompt_prefix_sha256 == hashlib.sha256(record._prefix_text.encode("utf-8")).hexdigest()
    assert record.payload["prompt"]["prefix_truncated"] is True
    assert record.payload["prompt"]["prefix_chars"] == len(giant)  # true length still recorded


@pytest.mark.asyncio
async def test_skipping_every_write_is_announced_once(monkeypatch, caplog):
    """Silence here would be found on the day someone sits down to read the table.

    If a deploy produces non-UUID ids, every turn is dropped. That is correct
    behaviour and an invisible catastrophe: the only symptom is an empty table.
    One warning per process is the difference between noticing in Railway and
    noticing on the morning the data was needed.
    """
    monkeypatch.setattr("services.observability.turn_record_store._warned_non_uuid", False)

    with caplog.at_level("WARNING"):
        for _ in range(3):
            await persist(turn_record.begin_turn(session_id=SESSION, user_id="test-user"))

    warnings = [r for r in caplog.records if "[TURN_RECORD]" in r.getMessage() and r.levelname == "WARNING"]
    assert len(warnings) == 1, "expected exactly one warning per process, got {}".format(len(warnings))
    assert "NOTHING is being recorded" in warnings[0].getMessage()


def test_a_runaway_volatile_block_is_capped():
    """One pathological turn must not write a megabyte, and must admit the cut."""
    record = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.record_prompt(_PREFIX + "\n\n---\n\nSESSION CONTEXT\n" + ("x" * 200_000))
    prompt = record.payload["prompt"]
    assert len(prompt["volatile"]) == turn_record.MAX_VOLATILE_CHARS
    assert prompt["volatile_truncated"] is True
    assert prompt["volatile_chars"] > turn_record.MAX_VOLATILE_CHARS  # true length still recorded


# ---------------------------------------------------------------------------
# 3. Never on the response path
# ---------------------------------------------------------------------------


def test_note_does_no_io():
    """note() must be a dict write and nothing else.

    Enforced by making any socket construction during a note() call an error. A
    producer that later "just" resolved a user or looked something up would be
    adding I/O to every coaching turn, which is exactly the class of regression
    PR #433 spent its time removing.
    """
    import socket

    turn_record.begin_turn(session_id=SESSION, user_id=USER)
    real_socket = socket.socket

    def explode(*args, **kwargs):
        raise AssertionError("turn_record.note() opened a socket — it must never do I/O")

    socket.socket = explode
    try:
        turn_record.note(intent="fashion_question", knowledge_selected=["a", "b"])
        turn_record.record_prompt(_PREFIX + _VOLATILE)
    finally:
        socket.socket = real_socket


@pytest.mark.asyncio
async def test_a_write_failure_never_surfaces_to_the_turn(monkeypatch):
    """The DB being down must cost a log line at debug, not the user's answer."""
    record = turn_record.begin_turn(session_id=SESSION, user_id=USER)

    def boom(_record):
        raise RuntimeError("connection pool exhausted")

    monkeypatch.setattr("services.observability.turn_record_store._write_sync", boom)
    await persist(record)  # must not raise
    assert record.closed is True


@pytest.mark.asyncio
async def test_dev_identities_are_skipped_rather_than_failing_the_insert(monkeypatch):
    """`DEV_USER_ID` / "test-user" are not rows in `users`; the FK would reject them.

    Skipping quietly keeps local runs from logging an error on every single turn,
    which is how instrumentation ends up being disabled.
    """
    calls = []
    monkeypatch.setattr("services.observability.turn_record_store._write_sync", lambda r: calls.append(r))

    await persist(turn_record.begin_turn(session_id=SESSION, user_id="test-user"))
    assert calls == []

    assert _is_uuid(USER) and not _is_uuid("test-user") and not _is_uuid(None)


def test_the_kill_switch_stops_every_entry_point(monkeypatch):
    """One env var, and nothing in the module does anything at all."""
    monkeypatch.setattr(turn_record, "ENABLED", False)
    assert turn_record.begin_turn(session_id=SESSION, user_id=USER) is None
    turn_record.note(intent="x")
    turn_record.record_prompt(_PREFIX + _VOLATILE)
    assert turn_record.current() is None


# ---------------------------------------------------------------------------
# 3b. The write and the janitor — the parts that only run against a real DB
# ---------------------------------------------------------------------------


class _FakeCursor:
    def __init__(self):
        self.statements: list[tuple[str, tuple]] = []
        self.rowcount = 3

    def execute(self, sql, params=None):
        self.statements.append((" ".join(sql.split()), params))


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


def _fake_db(monkeypatch, cursor):
    """Stand in for ClosetDatabase so the real SQL text can be inspected."""
    import contextlib

    class FakeDB:
        def __init__(self, *a, **kw):
            pass

        @contextlib.contextmanager
        def get_connection(self):
            yield _FakeConn(cursor)

    monkeypatch.setattr("services.storage.closet_db.ClosetDatabase", FakeDB)


def test_the_insert_matches_the_table_it_writes_to(monkeypatch):
    """Column list and parameter tuple must line up, in order.

    This is the failure that cannot happen anywhere but production: no local
    Postgres, the write is fire-and-forget, and a mismatch is swallowed to a
    debug log. The table would simply stay empty. Pinning the statement text is
    the only thing standing between a reordered tuple and a silent no-op.
    """
    from services.observability.turn_record_store import _write_sync

    cursor = _FakeCursor()
    _fake_db(monkeypatch, cursor)

    record = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.note(intent="fashion_question", decided_by="llm")
    turn_record.record_prompt(_PREFIX + _VOLATILE)
    turn_record.close(record)
    _write_sync(record)

    prefix_sql, prefix_params = cursor.statements[0]
    assert "INSERT INTO turn_prompt_prefixes" in prefix_sql
    assert "ON CONFLICT (prefix_sha256) DO NOTHING" in prefix_sql
    assert prefix_params[0] == record.prompt_prefix_sha256
    assert prefix_params[1] == record._prefix_text

    turn_sql, turn_params = cursor.statements[1]
    assert "INSERT INTO turn_records" in turn_sql
    columns = turn_sql.split("(", 1)[1].split(")", 1)[0].replace(" ", "").split(",")
    assert columns == ["session_id", "user_id", "turn_number", "intent", "prompt_prefix_sha256", "payload"]
    assert len(turn_params) == len(columns), "parameter count must match the column list"
    assert turn_params[0] == SESSION
    assert turn_params[1] == USER
    assert turn_params[2] == record.turn_number
    assert turn_params[3] == "fashion_question"
    assert turn_params[4] == record.prompt_prefix_sha256


def test_a_turn_with_no_coaching_prompt_writes_no_prefix_row(monkeypatch):
    """Greeting / error turns never reached a prompt. Don't insert an empty one."""
    from services.observability.turn_record_store import _write_sync

    cursor = _FakeCursor()
    _fake_db(monkeypatch, cursor)

    record = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.note(controller_error="timeout")
    _write_sync(record)

    assert len(cursor.statements) == 1
    assert "INSERT INTO turn_records" in cursor.statements[0][0]


@pytest.mark.asyncio
async def test_the_janitor_runs_but_not_on_every_turn(monkeypatch):
    """Retention that ran per-turn would be a DELETE scan on the coaching path.

    Migration 047 records that retiring the retention scheduler is how mart_events
    started growing without limit, so this table sweeps itself — but it has to
    sweep rarely. Once, then throttled.
    """
    from services.observability import turn_record_store

    monkeypatch.setattr(turn_record_store, "_write_sync", lambda r: None)
    monkeypatch.setattr(turn_record_store, "_last_prune_at", None)

    prunes = []
    monkeypatch.setattr(turn_record_store, "_prune_sync", lambda: (prunes.append(1), (2, 1))[1])

    for _ in range(4):
        await turn_record_store.persist(turn_record.begin_turn(session_id=SESSION, user_id=USER))

    assert len(prunes) == 1, f"janitor ran {len(prunes)} times across 4 turns; expected 1"


@pytest.mark.asyncio
async def test_the_janitor_fires_on_a_freshly_booted_host(monkeypatch):
    """Regression: retention must not depend on machine uptime.

    `time.monotonic()` is seconds since boot on Linux. With 0.0 as the
    "never pruned" sentinel, `now - 0.0` on a host up for ten minutes is 600 —
    below the hour interval — so the first write read as "pruned recently" and
    retention did not start until the machine had been up an hour. Invisible on a
    laptop, which is always past the interval; caught by CI on a fresh runner.
    An explicit None sentinel has no dependency on when the box booted.
    """
    from services.observability import turn_record_store

    monkeypatch.setattr(turn_record_store, "_write_sync", lambda r: None)
    monkeypatch.setattr(turn_record_store, "_last_prune_at", None)
    monkeypatch.setattr(turn_record_store, "time", SimpleNamespace(monotonic=lambda: 12.0))

    prunes = []
    monkeypatch.setattr(turn_record_store, "_prune_sync", lambda: (prunes.append(1), (0, 0))[1])
    await turn_record_store.persist(turn_record.begin_turn(session_id=SESSION, user_id=USER))

    assert prunes == [1], "the first write on a just-booted host must still prune"


@pytest.mark.asyncio
async def test_a_broken_janitor_does_not_take_the_write_with_it(monkeypatch):
    """The record still lands even if retention is failing."""
    from services.observability import turn_record_store

    written = []
    monkeypatch.setattr(turn_record_store, "_write_sync", written.append)
    monkeypatch.setattr(turn_record_store, "_last_prune_at", None)

    def boom():
        raise RuntimeError("relation does not exist")

    monkeypatch.setattr(turn_record_store, "_prune_sync", boom)
    await turn_record_store.persist(turn_record.begin_turn(session_id=SESSION, user_id=USER))
    assert len(written) == 1


def test_dispatch_outside_an_event_loop_is_survivable():
    """Scripts and sync tests import this path; it must not raise."""
    from services.observability.turn_record_store import persist_in_background

    persist_in_background(turn_record.begin_turn(session_id=SESSION, user_id=USER))


# ---------------------------------------------------------------------------
# 4. The payload has to survive the trip to JSONB
# ---------------------------------------------------------------------------


def test_a_representative_payload_is_json_serialisable():
    """psycopg2's Json() adapter calls json.dumps; a stray object would fail at 3am.

    Deliberately not an assertion about WHICH fields exist — the field list is a
    draft. It asserts that a payload shaped like the current draft round-trips.
    """
    record = turn_record.begin_turn(session_id=SESSION, user_id=USER)
    turn_record.note(
        intent="shop_for_item",
        decided_by="llm",
        intents_all=["shop_for_item", "small_talk"],
        knowledge_selected=["denim_break_rule"],
        knowledge_domains=["fit"],
        controller="reused",
        camera_invoked=False,
        fsm_state="coaching_iterate",
        pipeline_metrics={"knowledge_entries": 3, "enrichment_injected": True},
        llm={"cache_read": 15400, "cache_write": 0, "input_tok": 16800, "latency_ms": 812.4},
        timings={"controller_ms": 900.2, "first_chunk_ms": 901.0, "drip_ms": 1.1, "total_ms": 902.1},
        user_text="find me a navy field jacket",
        response_text="Try the Taylor Stitch one.",
    )
    turn_record.record_prompt(_PREFIX + _VOLATILE)
    turn_record.record_mart_event({"kind": "drop", "product_id": "abc"})

    assert json.loads(json.dumps(record.payload)) == record.payload
    assert record.payload["mart_events"] == [{"kind": "drop", "product_id": "abc"}]


# ---------------------------------------------------------------------------
# 5. It is actually wired — the guard against shipping dark
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_real_clm_turn_emits_exactly_one_record(monkeypatch):
    """Drive the real generator and check a record comes out the other end.

    Every test above this line exercises the carrier in isolation, and all of them
    would keep passing if `begin_turn` were never called from hume.py — the exact
    failure mode where a feature reads correctly, renders correctly, and nothing
    ever writes it. This one runs `generate_live_response` itself.
    """
    from types import SimpleNamespace

    from api.routes import hume

    class StubController:
        def __init__(self):
            self.state = SimpleNamespace(
                session_id=SESSION,
                camera_invoked=False,
                get_fresh_cv_context=lambda: None,
            )
            self.fsm = SimpleNamespace(state=SimpleNamespace(value="coaching_iterate"))
            self._pipeline_metrics = {"intent": "fashion_question", "knowledge_entries": 2}

        async def process_user_request(self, user_input, **kwargs):
            # A producer two layers down, exactly as the real ones behave.
            turn_record.note(intent="fashion_question", decided_by="llm")
            return {"response": "Navy works here.", "data": None}

    session = hume.Session(session_id=SESSION, websocket=None, user_id=USER)
    monkeypatch.setitem(hume.sessions._sessions, SESSION, session)

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)
    hume._controllers[USER] = StubController()

    persisted = []
    monkeypatch.setattr(hume, "persist_in_background", persisted.append)

    try:
        chunks = [c async for c in hume.generate_live_response([{"role": "user", "content": "what colour?"}], SESSION)]
    finally:
        hume._controllers.pop(USER, None)

    assert "[DONE]" in chunks[-1]
    assert len(persisted) == 1, "exactly one record per turn"
    record = persisted[0]

    # Joinable to a session, and orderable within it.
    assert record.session_id == SESSION
    assert record.user_id == USER
    assert record.turn_number == 1
    # Written by the emission point...
    assert record.payload["user_text"] == "what colour?"
    assert record.payload["response_text"] == "Navy works here."
    assert record.payload["timings"]["total_ms"] >= 0
    assert record.payload["fsm_state"] == "coaching_iterate"
    assert record.payload["pipeline_metrics"]["knowledge_entries"] == 2
    # ...and by a producer inside the controller, which is the half that can
    # break without anything else noticing.
    assert record.intent == "fashion_question"
    assert record.payload["decided_by"] == "llm"


def _wire_hume(monkeypatch, controller):
    """A connected user whose turn runs the real generator, network stubbed."""
    from api.routes import hume

    monkeypatch.setitem(hume.sessions._sessions, SESSION, hume.Session(SESSION, websocket=None, user_id=USER))

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)
    monkeypatch.setitem(hume._controllers, USER, controller)
    persisted = []
    monkeypatch.setattr(hume, "persist_in_background", persisted.append)
    # The revised-transcript detector remembers the last utterance and answer per user. These tests
    # send the same line for the same user, so without a clean slate the second turn reads as Hume
    # re-sending the first and takes the exact-replay path instead of the one under test.
    monkeypatch.setattr(hume, "_last_utterance", {})
    monkeypatch.setattr(hume, "_last_response", {})
    return hume, persisted


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raised,expected",
    [(asyncio.TimeoutError(), "timeout"), (ValueError("pool exhausted"), "ValueError: pool exhausted")],
)
async def test_a_turn_that_failed_records_why_she_said_something_canned(monkeypatch, raised, expected):
    """The failure turns are the ones worth having, and they say the least.

    On a timeout or a controller exception the user hears "I had a hiccup" — a
    line Eura never generated. Without the reason on the record, that turn reads
    as her saying something inexplicable for no reason, which is precisely the
    turn someone would flag as bad and then be unable to explain.
    """
    from types import SimpleNamespace

    class ExplodingController:
        def __init__(self):
            self.state = SimpleNamespace(session_id=SESSION, get_fresh_cv_context=lambda: None)

        async def process_user_request(self, user_input, **kwargs):
            raise raised

    hume, persisted = _wire_hume(monkeypatch, ExplodingController())
    async for _ in hume.generate_live_response([{"role": "user", "content": "what colour?"}], SESSION):
        pass

    assert len(persisted) == 1, "a failed turn must still be recorded"
    assert persisted[0].payload["controller_error"] == expected
    # And her canned words are on the record too, so the transcript still reads.
    assert persisted[0].payload["response_text"]


@pytest.mark.asyncio
async def test_the_greeting_fast_path_records_nothing_and_does_not_crash(monkeypatch):
    """Session-start greetings return before a user is even resolved.

    The fast path exists to skip the controller entirely (~1.5s), and it runs
    before session_id/user_id exist — so there is nothing to key a record on. It
    must degrade to no record rather than to an exception on the first thing a
    user ever hears.
    """
    hume, persisted = _wire_hume(monkeypatch, None)
    chunks = [
        c
        async for c in hume.generate_live_response(
            [{"role": "user", "content": "Speak your greeting to the user"}], SESSION
        )
    ]
    assert "[DONE]" in chunks[-1]
    assert persisted == []


@pytest.mark.asyncio
async def test_a_slow_write_does_not_lengthen_the_turn(monkeypatch):
    """The turn must finish before the record does. This is the guard with teeth.

    A record that is awaited — or whose blocking psycopg2 call runs on the event
    loop — turns every DB hiccup into silence the user sits in. PR #433 spent
    itself removing ~870ms of exactly that from this path, and the failure is
    invisible in every other test because the record still gets written correctly.

    So: make the write take 400ms and prove the turn does not.
    """
    import time
    from types import SimpleNamespace

    from api.routes import hume
    from services.observability import turn_record_store

    class StubController:
        def __init__(self):
            self.state = SimpleNamespace(session_id=SESSION, get_fresh_cv_context=lambda: None)

        async def process_user_request(self, user_input, **kwargs):
            return {"response": "Navy works here.", "data": None}

    monkeypatch.setitem(hume.sessions._sessions, SESSION, hume.Session(SESSION, websocket=None, user_id=USER))

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)
    hume._controllers[USER] = StubController()

    wrote = asyncio.Event()

    def slow_write(_record):
        time.sleep(0.4)  # blocking, exactly like psycopg2

    monkeypatch.setattr(turn_record_store, "_write_sync", slow_write)
    monkeypatch.setattr(turn_record_store, "_is_uuid", lambda v: True)
    # Stub the janitor too. This test lets `persist` run to completion, and the
    # real _prune_sync would reach for a database — turning a latency assertion
    # into a test with a hidden DB dependency, and leaving _last_prune_at set for
    # whatever runs next.
    monkeypatch.setattr(turn_record_store, "_prune_sync", lambda: (0, 0))
    original = turn_record_store.persist

    async def tracked(record):
        await original(record)
        wrote.set()

    monkeypatch.setattr(turn_record_store, "persist", tracked)

    started = time.monotonic()
    try:
        async for _ in hume.generate_live_response([{"role": "user", "content": "what colour?"}], SESSION):
            pass
    finally:
        hume._controllers.pop(USER, None)
    turn_elapsed = time.monotonic() - started

    # The turn is over well before the 400ms write is.
    assert turn_elapsed < 0.3, f"the write leaked onto the response path: turn took {turn_elapsed:.3f}s"
    assert not wrote.is_set(), "the record finished before the turn did — it was awaited"

    # ...and the write does still happen, in its own time. Without this the test
    # would pass just as happily if the record were dropped entirely.
    await asyncio.wait_for(wrote.wait(), timeout=5)
