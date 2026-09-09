"""`services.observability.session_activity` — the writer W4 retention rests on.

WHY THIS FILE EXISTS. This module is the only new surface the go/no-go seed metric
depends on, and the check that proves its premise — start a session, take one turn,
`kill -9` uvicorn, confirm the row survived — is a manual integration test that does
not survive into CI. These five cases are what does.

The property under test throughout is that `upsert_turn` CONVERGES rather than
accumulates: it is dispatched from a fire-and-forget background task, so a retry or a
duplicate must land on the same numbers. `turn_count` is therefore absolute
(`SessionState.turns_elapsed`), never an increment.

THESE RUN AGAINST THE REAL DATABASE, per backend/CLAUDE.md — there is no test DB. Each
test owns a throwaway `users` row and a fresh session UUID, and deletes the user
afterwards; the `session_activity` rows go with it on the FK cascade, which is itself
worth having exercised.

Run:  cd backend && .venv311/bin/python -m pytest tests/test_session_activity.py -q
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.observability import session_activity
from services.storage.closet_db import ClosetDatabase


@pytest.fixture()
def db() -> ClosetDatabase:
    return ClosetDatabase()


@pytest.fixture()
def user_id(db: ClosetDatabase):
    """A throwaway user row, removed afterwards whatever the test did."""
    uid = db.create_user("session_activity probe")
    try:
        yield uid
    finally:
        with db.get_connection() as conn:
            conn.cursor().execute("DELETE FROM users WHERE user_id = %s", (uid,))


@pytest.fixture()
def session_id() -> str:
    return str(uuid.uuid4())


def _row(db: ClosetDatabase, session_id: str):
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM session_activity WHERE session_id = %s", (session_id,))
        return cursor.fetchone()


def _count(db: ClosetDatabase, user_id: str) -> int:
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS n FROM session_activity WHERE user_id = %s", (user_id,))
        return int(cursor.fetchone()["n"])


def test_first_turn_creates_the_row_open(db, user_id, session_id):
    """The INSERT arm. `ended_at` is NULL because the session has not closed — the
    state every row is in for its whole life, and the one a redeploy leaves behind."""
    session_activity.upsert_turn(db, session_id=session_id, user_id=user_id, modality="voice", turn_count=1)

    row = _row(db, session_id)
    assert row is not None
    assert str(row["user_id"]) == str(user_id)
    assert row["modality"] == "voice"
    assert row["turn_count"] == 1
    assert row["started_at"] is not None
    assert row["last_turn_at"] is not None
    assert row["ended_at"] is None


def test_second_turn_updates_in_place_and_preserves_started_at(db, user_id, session_id):
    """The DO UPDATE arm. One row, advancing — not a row per turn. `started_at` must
    NOT move: it is the value the retention cohort is computed from."""
    session_activity.upsert_turn(db, session_id=session_id, user_id=user_id, modality="text", turn_count=1)
    first = _row(db, session_id)

    session_activity.upsert_turn(db, session_id=session_id, user_id=user_id, modality="text", turn_count=2)
    second = _row(db, session_id)

    assert _count(db, user_id) == 1
    assert second["turn_count"] == 2
    assert second["started_at"] == first["started_at"]
    assert second["last_turn_at"] >= first["last_turn_at"]


def test_replaying_the_same_turn_count_is_idempotent(db, user_id, session_id):
    """THE property that makes this safe on a fire-and-forget path. The write is
    dispatched from a background task; a retry, a duplicated task, or a task that ran
    twice across a reconnect must converge on the same number. An increment-based
    implementation passes every other test in this file and fails this one."""
    for _ in range(3):
        session_activity.upsert_turn(db, session_id=session_id, user_id=user_id, modality="voice", turn_count=4)

    assert _count(db, user_id) == 1
    assert _row(db, session_id)["turn_count"] == 4


def test_non_uuid_ids_are_skipped_silently(db, user_id, session_id):
    """Dev/sandbox identities (DEV_USER_ID, "test-user") are not rows in `users` and
    the FK would reject them. Skipping is correct; RAISING would cost the turn, since
    this runs inside the same task as the raw_session_logs write."""
    session_activity.upsert_turn(db, session_id="not-a-uuid", user_id=user_id, modality="voice", turn_count=1)
    session_activity.upsert_turn(db, session_id=session_id, user_id="test-user", modality="voice", turn_count=1)

    # Neither call may write. Checked by the user's row count: an unparseable
    # session_id cannot even be SELECTed back, which is the point — it never reaches SQL.
    assert _count(db, user_id) == 0


def test_mark_ended_stamps_once_and_then_no_ops(db, user_id, session_id):
    """`AND ended_at IS NULL` makes the FIRST close win. The session-end path is
    claimed once (FSM ENDED is the latch), but the row can be reached again by a later
    sweep, and the first stamp is the accurate one."""
    session_activity.upsert_turn(db, session_id=session_id, user_id=user_id, modality="voice", turn_count=1)

    session_activity.mark_ended(db, session_id)
    first_end = _row(db, session_id)["ended_at"]
    assert first_end is not None

    session_activity.mark_ended(db, session_id)
    assert _row(db, session_id)["ended_at"] == first_end


def test_the_flag_off_writes_nothing(db, user_id, session_id, monkeypatch):
    """The kill switch. It defaults ON — a dark instrument measures nothing — but it
    has to actually work, or it is worse than not having one."""
    from utils import config

    monkeypatch.setattr(config, "EURA_INSTRUMENTATION_ENABLED", False)

    session_activity.upsert_turn(db, session_id=session_id, user_id=user_id, modality="voice", turn_count=1)
    assert _count(db, user_id) == 0

    # And with it back on, the same call writes — so the assertion above is the flag
    # doing its job, not the write being broken.
    monkeypatch.setattr(config, "EURA_INSTRUMENTATION_ENABLED", True)
    session_activity.upsert_turn(db, session_id=session_id, user_id=user_id, modality="voice", turn_count=1)
    assert _count(db, user_id) == 1


# ---------------------------------------------------------------------------
# Tier 2 — the quality counters (migration 072). They ride the same write, so
# what needs proving is that they MERGE monotonically rather than assign.
# ---------------------------------------------------------------------------


def test_quality_counters_are_written_and_advance(db, user_id, session_id):
    session_activity.upsert_turn(
        db,
        session_id=session_id,
        user_id=user_id,
        modality="voice",
        turn_count=1,
        quality={"canned_turns": 1, "reasoner_failures": 1, "total_latency_ms": 900},
    )
    session_activity.upsert_turn(
        db,
        session_id=session_id,
        user_id=user_id,
        modality="voice",
        turn_count=2,
        quality={"canned_turns": 1, "reasoner_completions": 1, "reasoner_failures": 1, "total_latency_ms": 2100},
    )
    r = _row(db, session_id)
    assert (r["canned_turns"], r["reasoner_failures"], r["reasoner_completions"]) == (1, 1, 1)
    assert r["total_latency_ms"] == 2100
    # The read a dashboard does. Averaging per-session averages is not the population
    # average, which is why the column is a sum.
    assert round(r["total_latency_ms"] / r["turn_count"], 1) == 1050.0


def test_counters_never_go_backwards(db, user_id, session_id):
    """THE case GREATEST exists for. The counters live in memory on SessionState, so a
    process restart that hands an existing session_id to a fresh controller presents
    zeros. A plain assignment would overwrite the accumulated row with them — the session
    would read as clean precisely because it survived a crash."""
    session_activity.upsert_turn(
        db,
        session_id=session_id,
        user_id=user_id,
        modality="voice",
        turn_count=5,
        quality={"canned_turns": 3, "reconnect_count": 2, "total_latency_ms": 8000},
    )
    # A restarted controller: turn 1 of "this process", every tally at zero.
    session_activity.upsert_turn(
        db,
        session_id=session_id,
        user_id=user_id,
        modality="voice",
        turn_count=1,
        quality={},
    )
    r = _row(db, session_id)
    assert (r["turn_count"], r["canned_turns"], r["reconnect_count"], r["total_latency_ms"]) == (5, 3, 2, 8000)


def test_unknown_counter_keys_are_ignored(db, user_id, session_id):
    """`note_quality` takes any string, and a column name is not a place to trust a
    caller. An unknown key must be dropped, not reach SQL."""
    session_activity.upsert_turn(
        db,
        session_id=session_id,
        user_id=user_id,
        modality="text",
        turn_count=1,
        quality={"canned_turns": 1, "drop_table": 99, "nonsense": "x"},
    )
    assert _row(db, session_id)["canned_turns"] == 1


def test_note_quality_never_raises_and_tallies():
    """The bump helper runs on failure paths — a canned turn, a reasoner failure — where
    an exception is least affordable."""
    from controller.session_state import SessionState

    st = SessionState(user_id="u")
    st.note_quality("canned_turns")
    st.note_quality("canned_turns")
    st.note_quality("total_latency_ms", 1500)
    assert st.quality_counters == {"canned_turns": 2, "total_latency_ms": 1500}

    st.note_quality("canned_turns", None)  # must not raise
    st.note_quality(None)  # must not raise
    assert st.quality_counters["canned_turns"] == 2


# ---------------------------------------------------------------------------
# Tier 3 — milestones (migration 073). The funnel is only as good as its gate:
# what these prove is mostly what does NOT count.
# ---------------------------------------------------------------------------


def _milestones(db: ClosetDatabase, user_id: str) -> dict:
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT milestone, first_at FROM user_milestones WHERE user_id = %s", (user_id,))
        return {r["milestone"]: r["first_at"] for r in cursor.fetchall()}


def test_milestone_is_first_write_wins(db, user_id):
    session_activity.record_milestone(db, user_id, "onboarding_started")
    first = _milestones(db, user_id)["onboarding_started"]
    session_activity.record_milestone(db, user_id, "onboarding_started")
    assert _milestones(db, user_id)["onboarding_started"] == first, "first_at must not move"


def test_unknown_milestone_is_ignored_not_raised(db, user_id):
    """A typo at a call site should be a no-op with a log line, not a CHECK violation
    raised into a product path."""
    session_activity.record_milestone(db, user_id, "not_a_real_milestone")
    assert _milestones(db, user_id) == {}


def test_impressions_are_not_a_mart_interaction(db, user_id):
    """THE gate this milestone exists for. `log_mart_events_batch` is the single writer
    for every mart event type, and 'impression' means the card RENDERED — not that the
    user did anything. Ungated, every user who scrolls past the feed trips this and the
    funnel step becomes 'the app opened', which first_real_turn already tells us."""
    session_activity.record_mart_interaction(db, user_id, ["impression", "impression"])
    assert "first_mart_interaction" not in _milestones(db, user_id)

    session_activity.record_mart_interaction(db, user_id, ["impression", "card_click"])
    assert "first_mart_interaction" in _milestones(db, user_id)


def test_first_real_turn_is_set_by_the_first_turn_only(db, user_id, session_id):
    """It rides `upsert_turn`'s INSERT arm, so it costs one extra connection per SESSION
    rather than per turn — and it must not fire again on later turns or later sessions."""
    assert _milestones(db, user_id) == {}

    session_activity.upsert_turn(db, session_id=session_id, user_id=user_id, modality="voice", turn_count=1)
    stamped = _milestones(db, user_id)["first_real_turn"]

    session_activity.upsert_turn(db, session_id=session_id, user_id=user_id, modality="voice", turn_count=2)
    session_activity.upsert_turn(db, session_id=str(uuid.uuid4()), user_id=user_id, modality="text", turn_count=1)
    assert _milestones(db, user_id)["first_real_turn"] == stamped


def test_a_missing_milestones_table_cannot_cost_the_session_row(db, user_id, session_id, monkeypatch):
    """The coupling the separate-connection rule exists to prevent: on a database where
    073 has not run, the retention row (Tier 1) must still land. Simulated by making the
    milestone write raise."""

    def _boom(*_a, **_k):
        raise RuntimeError("relation user_milestones does not exist")

    monkeypatch.setattr(session_activity, "record_milestone", _boom)
    session_activity.upsert_turn(db, session_id=session_id, user_id=user_id, modality="voice", turn_count=1)

    assert _row(db, session_id) is not None, "Tier 1 must not depend on Tier 3's table"


# ---------------------------------------------------------------------------
# Session end — the two ordering properties that were WRONG in an earlier draft
# and that nothing else pins. Both are invariants a refactor could silently
# undo, and neither is visible from the writer's unit tests.
# ---------------------------------------------------------------------------


def _controller(user_id: str, session_id: str, modality: str = "voice"):
    from controller.mira_controller import MiraController

    c = MiraController(user_id=user_id, session_id=session_id, modality=modality)
    c.init_fsm()
    return c


def test_ended_at_never_precedes_the_last_turn(db, user_id, session_id):
    """`_run_session_end` stamps at stage 2b, AFTER the drain — because the drain
    completes in-flight `_log_raw_session_turn` tasks and each bumps `last_turn_at`.

    An earlier draft stamped at stage 0, before the drain, which produced rows where
    `ended_at < last_turn_at`: a negative tail, and `ended_at - started_at` quietly
    short. A NULL ended_at is documented and expected; a present-but-wrong one is the
    kind of number nobody re-checks. Moving the stamp back would pass every other test
    in this file.
    """
    import asyncio

    async def _drive():
        c = _controller(user_id, session_id)
        for n in (1, 2, 3):
            c.state.turns_elapsed = n
            # Queued as PENDING, the way process_user_request does — so the drain is
            # what completes the final write, which is the race being pinned.
            c._pending_bg_tasks.append(asyncio.create_task(c._log_raw_session_turn(f"t{n}", "r")))
        await c.on_session_end_async()

    asyncio.run(_drive())

    row = _row(db, session_id)
    assert row["ended_at"] is not None
    assert row["ended_at"] >= row["last_turn_at"], "the close stamp drifted back ahead of the drain"
    assert row["turn_count"] == 3, "a turn drained at session end did not reach the row"


def test_session_end_flushes_the_final_turns_counters(db, user_id, session_id):
    """The per-turn upsert snapshots `quality_counters` when its task RUNS, which is
    before that turn's `finally` adds its latency. Without the stage-2b flush the last
    turn's tally never reaches the row — so `total_latency_ms` would cover every turn
    but the last, which is exactly the kind of gap that looks like data rather than a bug.
    """
    import asyncio

    async def _drive():
        c = _controller(user_id, session_id)
        c.state.turns_elapsed = 1
        await c._log_raw_session_turn("t1", "r1")
        # Bumped AFTER the turn's write has already run, the way the summary `finally`
        # does. Only the session-end flush can pick this up.
        c.state.note_quality("total_latency_ms", 4321)
        c.state.note_quality("canned_turns")
        await c.on_session_end_async()

    asyncio.run(_drive())

    row = _row(db, session_id)
    assert row["total_latency_ms"] == 4321, "the final turn's latency never reached the row"
    assert row["canned_turns"] == 1
