"""The voice-onboarding accumulator store (migration 060, board #137/#138).

Two layers, on purpose:

  - FAKE-CURSOR tests prove the SQL SHAPE — that the idempotency conflict target
    matches the unique index, that the finalize CAS is one statement, that reads
    are scoped by user_id. These run anywhere, including CI without a database.

  - REAL-DB tests prove the behaviour the shape is supposed to produce: a
    retransmitted turn doesn't duplicate, a stale run is abandoned rather than
    resumed, finalize wins exactly once. Project convention is the real database
    (there is no test DB), so each one creates its own `users` row under a
    test_-prefixed name and deletes it in a finally — the CASCADE takes the
    onboarding rows with it.

The assertion this file exists for most is in the LAST test: onboarding writes no
`distilled_sessions` row. The formation window counts rows, and a row from here
would close it at coaching session 2 (board #138 Q1).
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.onboarding.voice import store
from services.onboarding.voice.store import (
    EXTRACTION_OK,
    RUN_ABANDONED,
    RUN_AWAITING_FINALIZE,
    RUN_COMPLETE,
    RUN_IN_PROGRESS,
    OnboardingRun,
    OnboardingTurn,
    RunNotFound,
    RunNotWritable,
)

PROMPT_SET_V = 1
MANIFEST_V = "test-manifest"


# --------------------------------------------------------------------------- #
# Fake cursor — SQL shape, no database
# --------------------------------------------------------------------------- #


class _FakeCursor:
    def __init__(self, results):
        self._results = list(results)
        self.executed: list[tuple[str, tuple]] = []

    def execute(self, sql, params=None):
        self.executed.append((" ".join(sql.split()), params))

    def fetchone(self):
        return self._results.pop(0) if self._results else None

    def fetchall(self):
        return self._results.pop(0) if self._results else []


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeDB:
    def __init__(self, cursor):
        self._cursor = cursor

    def get_connection(self):
        return _FakeConn(self._cursor)


def _patch_db(monkeypatch, results):
    cursor = _FakeCursor(results)
    monkeypatch.setattr(store, "_db", lambda: _FakeDB(cursor))
    return cursor


def _turn_row(**over):
    row = {
        "id": str(uuid.uuid4()),
        "run_id": str(uuid.uuid4()),
        "user_id": str(uuid.uuid4()),
        "sequence_num": 0,
        "prompt_id": "intro_who",
        "prompt_version": 1,
        "transcript": "I write code for a living.",
        "transcript_status": "ok",
        "audio_duration_ms": 8200,
        "extracted": {},
        "extraction_status": "pending",
        "extraction_confidence": None,
        "extractor_version": 1,
        "created_at": None,
        "updated_at": None,
    }
    row.update(over)
    return row


def _run_row(**over):
    row = {
        "run_id": str(uuid.uuid4()),
        "user_id": str(uuid.uuid4()),
        "status": RUN_IN_PROGRESS,
        "prompt_set_version": PROMPT_SET_V,
        "audio_manifest_version": MANIFEST_V,
        "reask_count": 0,
        "started_at": None,
        "last_turn_at": None,
        "completed_at": None,
        "finalize_result": {},
        "within_window": True,
    }
    row.update(over)
    return row


def test_the_turn_insert_conflicts_on_the_column_pair_the_unique_index_covers():
    """The idempotency guarantee is only real if the ON CONFLICT target is the
    index. A mismatch raises at runtime on the FIRST retransmit — in prod, on a
    phone with bad signal, which is exactly where nobody is watching."""
    migration = (Path(__file__).parent.parent / "migrations" / "060_add_onboarding_accumulator.sql").read_text()
    assert "ON onboarding_accumulator(run_id, sequence_num)" in migration
    assert "CREATE UNIQUE INDEX" in migration

    source = (Path(__file__).parent.parent / "services" / "onboarding" / "voice" / "store.py").read_text()
    assert "ON CONFLICT (run_id, sequence_num) DO NOTHING" in source


def test_a_replayed_turn_writes_nothing_and_reports_it_was_not_created(monkeypatch):
    existing = _turn_row(sequence_num=2)
    # run lookup -> insert returns nothing (conflict) -> read-back
    cursor = _patch_db(monkeypatch, [{"status": RUN_IN_PROGRESS}, None, existing])

    turn, created = store.record_turn(
        run_id=existing["run_id"],
        user_id=existing["user_id"],
        sequence_num=2,
        prompt_id="intro_who",
        prompt_version=1,
        transcript="…",
        transcript_status="ok",
    )

    assert created is False, "a conflicting insert must report the row as pre-existing"
    assert turn.sequence_num == 2
    statements = [sql for sql, _ in cursor.executed]
    assert not any("UPDATE onboarding_runs SET last_turn_at" in s for s in statements), (
        "a replay must not extend the resume window — otherwise a retrying client keeps a dead run alive forever"
    )


def test_a_new_turn_stamps_last_turn_at(monkeypatch):
    row = _turn_row(sequence_num=3)
    cursor = _patch_db(monkeypatch, [{"status": RUN_IN_PROGRESS}, {"id": row["id"]}, row])

    _, created = store.record_turn(
        run_id=row["run_id"],
        user_id=row["user_id"],
        sequence_num=3,
        prompt_id="never_wear",
        prompt_version=1,
        transcript="Nothing shiny.",
        transcript_status="ok",
    )

    assert created is True
    assert any("UPDATE onboarding_runs SET last_turn_at" in sql for sql, _ in cursor.executed)


def test_a_turn_against_a_closed_run_is_refused_distinctly_from_a_missing_one(monkeypatch):
    """Two different client fixes — start over vs. you're looking at the wrong run —
    so they must not collapse into one error."""
    _patch_db(monkeypatch, [{"status": RUN_COMPLETE}])
    with pytest.raises(RunNotWritable):
        store.record_turn("r", "u", 0, "intro_who", 1, "hi", "ok")

    _patch_db(monkeypatch, [None])
    with pytest.raises(RunNotFound):
        store.record_turn("r", "u", 0, "intro_who", 1, "hi", "ok")


def test_every_read_is_scoped_by_user_id(monkeypatch):
    """run_id arrives in a request body. The WHERE clause is the only thing between
    a guessed uuid and another user's verbatim transcripts."""
    cursor = _patch_db(monkeypatch, [_run_row()])
    store.get_run("r", "u")
    sql, params = cursor.executed[0]
    assert "user_id = %s" in sql
    assert "u" in params


def test_finalize_is_a_single_compare_and_swap(monkeypatch):
    """Status, timestamp and result move in one statement, so no run can ever read
    `complete` with an empty finalize_result."""
    cursor = _patch_db(monkeypatch, [{"run_id": "r"}])
    assert store.complete_run("r", "u", {"taste_identity": True}) is True

    sql, _ = cursor.executed[0]
    assert sql.count("UPDATE onboarding_runs") == 1
    assert "status = %s" in sql and "completed_at = NOW()" in sql and "finalize_result = %s" in sql
    assert "AND status = %s" in sql, "must CAS on the prior status, not blind-write"


def test_a_second_finalize_loses_the_swap(monkeypatch):
    _patch_db(monkeypatch, [None])
    assert store.complete_run("r", "u", {"taste_identity": True}) is False


def test_mergeable_turns_exclude_finalized_runs_and_the_current_one(monkeypatch):
    """Answers from a run that already wrote to the real stores must not be replayed
    over newer ones; the run in hand is read separately."""
    cursor = _patch_db(monkeypatch, [[]])
    store.list_mergeable_turns("u", "current-run")
    sql, params = cursor.executed[0]
    assert "a.run_id <> %s" in sql
    assert "r.status <> %s" in sql
    assert RUN_COMPLETE in params
    assert EXTRACTION_OK in params, "only successful extractions are worth merging"


def test_terminal_is_about_whether_the_prompt_gets_asked_again():
    """`empty` and `failed` are the re-ask triggers, so they are NOT terminal —
    only the re-ask budget converts them to `skipped`. Getting this backwards
    silently drops a prompt on the first cough."""
    assert OnboardingTurn.from_row(_turn_row(transcript_status="ok")).is_terminal
    assert OnboardingTurn.from_row(_turn_row(transcript_status="skipped")).is_terminal
    assert not OnboardingTurn.from_row(_turn_row(transcript_status="empty")).is_terminal
    assert not OnboardingTurn.from_row(_turn_row(transcript_status="failed")).is_terminal


def test_a_run_awaiting_finalize_still_counts_as_open():
    assert OnboardingRun.from_row(_run_row(status=RUN_AWAITING_FINALIZE)).is_open
    assert not OnboardingRun.from_row(_run_row(status=RUN_COMPLETE)).is_open
    assert not OnboardingRun.from_row(_run_row(status=RUN_ABANDONED)).is_open


def test_the_resume_window_is_measured_by_the_database_clock(monkeypatch):
    """Against NOW(), not the app's clock — otherwise the window quietly becomes
    a function of how far the container has drifted from Postgres."""
    cursor = _patch_db(monkeypatch, [None, _run_row()])
    store.start_or_resume_run("u", PROMPT_SET_V, MANIFEST_V, resume_window_hours=6)

    lookup_sql, lookup_params = cursor.executed[0]
    assert "NOW() - (%s * INTERVAL '1 hour')" in lookup_sql
    assert lookup_params[0] == 6
    assert "FOR UPDATE" in lookup_sql, (
        "the lookup and the abandon+insert that may follow it must be one transaction, "
        "or two concurrent /state calls fork the conversation"
    )


def test_a_resumed_run_keeps_the_versions_it_started_on(monkeypatch):
    """The pin is the whole reason clips can be re-recorded mid-flight. A resume
    that adopted the caller's current versions would hand an in-flight user a
    manifest their run never agreed to."""
    _patch_db(monkeypatch, [_run_row(prompt_set_version=1, audio_manifest_version="old-manifest")])

    run, resumed = store.start_or_resume_run("u", prompt_set_version=2, audio_manifest_version="new-manifest")

    assert resumed is True
    assert run.prompt_set_version == 1
    assert run.audio_manifest_version == "old-manifest"


# --------------------------------------------------------------------------- #
# Real DB — behaviour
# --------------------------------------------------------------------------- #


@pytest.fixture
def db_user():
    """A throwaway user row. Everything this test writes cascades off it."""
    try:
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()
        with db.get_connection() as conn:
            conn.cursor().execute("SELECT 1")
    except Exception as e:  # no DB reachable in this environment
        pytest.skip(f"DB unavailable: {e}")

    user_id = str(uuid.uuid4())
    with db.get_connection() as conn:
        conn.cursor().execute(
            "INSERT INTO users (user_id, name) VALUES (%s, %s)",
            (user_id, "test_onboarding_accumulator"),
        )
    try:
        yield db, user_id
    finally:
        with db.get_connection() as conn:
            conn.cursor().execute("DELETE FROM users WHERE user_id = %s", (user_id,))


def test_start_is_idempotent_and_resumes_the_same_run(db_user):
    _, user_id = db_user
    first, resumed_first = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    second, resumed_second = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)

    assert resumed_first is False
    assert resumed_second is True
    assert second.run_id == first.run_id, "entering the voice step twice must not fork the conversation"


def test_a_stale_run_is_abandoned_and_superseded(db_user):
    db, user_id = db_user
    stale, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    with db.get_connection() as conn:
        conn.cursor().execute(
            "UPDATE onboarding_runs SET last_turn_at = NOW() - INTERVAL '48 hours' WHERE run_id = %s",
            (stale.run_id,),
        )

    fresh, resumed = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)

    assert resumed is False
    assert fresh.run_id != stale.run_id
    assert store.get_run(stale.run_id, user_id).status == RUN_ABANDONED


def test_an_awaiting_finalize_run_resumes_at_any_age(db_user):
    """The answers are complete; there is nothing to re-ask, only a writer to
    re-kick. Ageing this one out strands a user who finished and lost signal."""
    db, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    assert store.mark_awaiting_finalize(run.run_id, user_id) is True
    with db.get_connection() as conn:
        conn.cursor().execute(
            "UPDATE onboarding_runs SET last_turn_at = NOW() - INTERVAL '30 days' WHERE run_id = %s",
            (run.run_id,),
        )

    resumed_run, resumed = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)

    assert resumed is True
    assert resumed_run.run_id == run.run_id
    assert resumed_run.status == RUN_AWAITING_FINALIZE


def test_a_retransmitted_turn_does_not_duplicate_the_row(db_user):
    db, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)

    first, created_first = store.record_turn(
        run.run_id, user_id, 0, "intro_who", 1, "I'm a software engineer in Brooklyn.", "ok", 9100
    )
    second, created_second = store.record_turn(
        run.run_id, user_id, 0, "intro_who", 1, "I'm a software engineer in Brooklyn.", "ok", 9100
    )

    assert created_first is True and created_second is False
    assert first.id == second.id
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM onboarding_accumulator WHERE run_id = %s", (run.run_id,))
        assert cur.fetchone()["n"] == 1


def test_extraction_lands_on_its_turn_after_the_fact(db_user):
    _, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    turn, _ = store.record_turn(run.run_id, user_id, 0, "never_wear", 1, "Never anything shiny.", "ok")
    assert turn.extraction_status == "pending"

    assert store.set_extraction(turn.id, {"avoid_attributes": ["shiny"]}, EXTRACTION_OK, 0.8) is True

    reread = store.list_turns(run.run_id)[0]
    assert reread.extraction_status == EXTRACTION_OK
    assert reread.extracted == {"avoid_attributes": ["shiny"]}
    assert reread.extraction_confidence == pytest.approx(0.8)


def test_turns_come_back_in_the_order_they_were_asked(db_user):
    _, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    for seq, prompt in enumerate(["intro_who", "style_now", "best_outfit"]):
        store.record_turn(run.run_id, user_id, seq, prompt, 1, f"answer {seq}", "ok")

    assert [t.prompt_id for t in store.list_turns(run.run_id)] == ["intro_who", "style_now", "best_outfit"]


def test_an_abandoned_runs_answers_are_still_mergeable(db_user):
    """The other half of the resume ruling: restart the flow, keep the answers."""
    db, user_id = db_user
    old, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    turn, _ = store.record_turn(
        old.run_id, user_id, 0, "best_outfit", 1, "The navy suit at my brother's wedding.", "ok"
    )
    store.set_extraction(turn.id, {"quotes": ["the navy suit"]}, EXTRACTION_OK, 0.7)
    with db.get_connection() as conn:
        conn.cursor().execute(
            "UPDATE onboarding_runs SET last_turn_at = NOW() - INTERVAL '48 hours' WHERE run_id = %s",
            (old.run_id,),
        )

    new_run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    mergeable = store.list_mergeable_turns(user_id, new_run.run_id)

    assert [t.prompt_id for t in mergeable] == ["best_outfit"]
    assert mergeable[0].extracted == {"quotes": ["the navy suit"]}


def test_a_finalized_runs_answers_are_not_replayed(db_user):
    _, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    turn, _ = store.record_turn(run.run_id, user_id, 0, "style_now", 1, "Mostly workwear.", "ok")
    store.set_extraction(turn.id, {"aesthetic_references": ["workwear"]}, EXTRACTION_OK, 0.7)
    store.mark_awaiting_finalize(run.run_id, user_id)
    assert store.complete_run(run.run_id, user_id, {"taste_identity": True}) is True

    later, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    assert later.run_id != run.run_id
    assert store.list_mergeable_turns(user_id, later.run_id) == []


def test_finalize_records_what_it_wrote_and_only_wins_once(db_user):
    _, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    store.mark_awaiting_finalize(run.run_id, user_id)

    assert store.complete_run(run.run_id, user_id, {"known_facts": 2, "terms": 5}) is True
    assert store.complete_run(run.run_id, user_id, {"known_facts": 99}) is False

    reread = store.get_run(run.run_id, user_id)
    assert reread.status == RUN_COMPLETE
    assert reread.finalize_result == {"known_facts": 2, "terms": 5}
    assert reread.completed_at is not None


def test_the_reask_budget_is_per_run_and_counts_up(db_user):
    _, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    assert store.bump_reask(run.run_id, user_id) == 1
    assert store.bump_reask(run.run_id, user_id) == 2
    assert store.get_run(run.run_id, user_id).reask_count == 2


def test_another_user_cannot_read_this_users_run(db_user):
    _, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    with pytest.raises(RunNotFound):
        store.get_run(run.run_id, str(uuid.uuid4()))


def test_deleting_the_user_takes_the_transcripts_with_them(db_user):
    """These rows hold verbatim speech about someone's job and body. A deletion
    that leaves them behind is the kind of thing you only discover from outside."""
    db, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    store.record_turn(run.run_id, user_id, 0, "fit_body", 1, "Shirts are always tight across the chest.", "ok")

    with db.get_connection() as conn:
        conn.cursor().execute("DELETE FROM users WHERE user_id = %s", (user_id,))
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM onboarding_accumulator WHERE user_id = %s", (user_id,))
        assert cur.fetchone()["n"] == 0
        cur.execute("SELECT COUNT(*) AS n FROM onboarding_runs WHERE user_id = %s", (user_id,))
        assert cur.fetchone()["n"] == 0


def test_onboarding_writes_no_distilled_session_row(db_user):
    """THE GUARD (board #138 Q1). The coaching formation window is
    `1 <= count_distilled_sessions <= 3` and it counts ROWS. A row written from
    onboarding consumes a slot and closes the window at the end of coaching
    session 2 — measured in docs/analysis/ARC10_BASELINE.md. Nothing in this
    workstream may ever write one; this asserts the whole store stays clean.
    """
    db, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)
    for seq, prompt in enumerate(["intro_who", "style_now", "best_outfit"]):
        turn, _ = store.record_turn(run.run_id, user_id, seq, prompt, 1, f"answer {seq}", "ok")
        store.set_extraction(turn.id, {"k": seq}, EXTRACTION_OK, 0.7)
    store.mark_awaiting_finalize(run.run_id, user_id)
    store.complete_run(run.run_id, user_id, {"ok": True})

    assert db.count_distilled_sessions(user_id) == 0


def test_how_the_answer_arrived_round_trips_through_the_column(db_user):
    """The in-memory fake in the route tests cannot prove this: `input_mode` was
    added to an INSERT whose column list and value tuple have to stay in step, and
    a mis-ordered pair writes a plausible-looking wrong value rather than failing."""
    _, user_id = db_user
    run, _ = store.start_or_resume_run(user_id, PROMPT_SET_V, MANIFEST_V)

    store.record_turn(run.run_id, user_id, 0, "intro_who", 1, "spoken", "ok", 9000, store.INPUT_VOICE)
    store.record_turn(run.run_id, user_id, 1, "style_now", 1, "typed", "ok", None, store.INPUT_TEXT)
    store.record_turn(run.run_id, user_id, 2, "best_outfit", 1, None, "skipped", None, None)

    turns = store.list_turns(run.run_id)
    assert [t.input_mode for t in turns] == ["voice", "text", None], "a skip is not a spoken answer"
    assert [t.transcript for t in turns] == ["spoken", "typed", None]
    assert turns[0].audio_duration_ms == 9000, "values are still aligned with their columns"
