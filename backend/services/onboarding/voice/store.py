"""Persistence for the voice-onboarding conversation (migration 060).

Owns `onboarding_runs` and `onboarding_accumulator` and nothing else. It is a
STORE, not a service: no LLM calls, no transcription, no sequencing policy. What
prompt comes next is `sequencing.py`'s job reading `list_turns`; this module only
knows how to durably remember what was asked and what came back.

Its own module rather than a method on `ClosetDatabase` — the precedent set by
`services/observability/turn_record_store.py` and `services/sim/harness/state_store.py`.
closet_db is 2,506 lines with 22+ importers; a table used by exactly one feature
does not belong in it.

SYNCHRONOUS on purpose. psycopg2 is sync and the pool is shared, so every function
here blocks. Async callers wrap them: `await asyncio.to_thread(store.record_turn, ...)`,
the same shape `taste_context` uses. Doing the to_thread inside would hide the cost
from the endpoint that has a latency budget to defend.

TRANSACTIONS: `get_connection()` commits on success and rolls back on exception, so
each function here is one transaction. Where two statements must not interleave with
another request (resume, re-ask budget, finalize) the row is taken `FOR UPDATE` first.

Retention is not implemented yet. These rows hold verbatim speech about someone's job,
body and life, and the transcripts stop being useful once finalize has run. A sweep
that nulls `transcript` on long-complete runs is a follow-up, filed with the workstream.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from psycopg2.extras import Json

logger = logging.getLogger(__name__)

# How long a half-finished conversation stays resumable. Past this the answers are
# kept but the flow restarts (board #137 §5 Q4): picking up at prompt 4 a week later
# makes Eura sound amnesiac, which is worse than asking again. Finalize still merges
# the abandoned run's extractions, so the user loses the flow, never the answers.
RESUME_WINDOW_HOURS = 24

# How far back finalize looks for answers from runs that never finished.
PRIOR_RUN_MERGE_DAYS = 30

RUN_IN_PROGRESS = "in_progress"
RUN_AWAITING_FINALIZE = "awaiting_finalize"
RUN_COMPLETE = "complete"
RUN_ABANDONED = "abandoned"

# A run in either of these is still the user's live conversation: `in_progress` has
# prompts left, `awaiting_finalize` has writers left. Both resume.
_OPEN_STATUSES = (RUN_IN_PROGRESS, RUN_AWAITING_FINALIZE)

# How an answer arrived. NULL on a turn where none did (a skip, or a failed
# transcription) — distinct from "arrived by voice", and keeping them distinct is
# what stops the mix stats flattering us.
INPUT_VOICE = "voice"
INPUT_TEXT = "text"

TRANSCRIPT_OK = "ok"
TRANSCRIPT_EMPTY = "empty"
TRANSCRIPT_FAILED = "failed"
TRANSCRIPT_SKIPPED = "skipped"

EXTRACTION_PENDING = "pending"
EXTRACTION_OK = "ok"
EXTRACTION_EMPTY = "empty"
EXTRACTION_FAILED = "failed"

# A turn is TERMINAL when it will never be asked again in this run — either it
# produced usable speech or we gave up on it. `empty` and `failed` are not terminal:
# they're what triggers a re-ask, and only the re-ask budget turns them into `skipped`.
_TERMINAL_TRANSCRIPT_STATUSES = frozenset({TRANSCRIPT_OK, TRANSCRIPT_SKIPPED})


class OnboardingStoreError(Exception):
    """Base for the two conditions a caller has to tell apart."""


class RunNotFound(OnboardingStoreError):
    """No such run for this user. Maps to ONBOARDING_RUN_NOT_FOUND."""


class RunNotWritable(OnboardingStoreError):
    """The run exists but is complete or abandoned. Maps to ONBOARDING_RUN_COMPLETE.

    Distinct from RunNotFound so a client that resumed a stale run gets told to
    start over rather than told it doesn't exist — different fixes.
    """


@dataclass(frozen=True)
class OnboardingRun:
    run_id: str
    user_id: str
    status: str
    prompt_set_version: int
    audio_manifest_version: str
    reask_count: int
    started_at: datetime
    last_turn_at: datetime
    completed_at: datetime | None = None
    finalize_result: dict[str, Any] = field(default_factory=dict)

    @property
    def is_open(self) -> bool:
        return self.status in _OPEN_STATUSES

    @classmethod
    def from_row(cls, row: Any) -> OnboardingRun:
        return cls(
            run_id=str(row["run_id"]),
            user_id=str(row["user_id"]),
            status=row["status"],
            prompt_set_version=int(row["prompt_set_version"]),
            audio_manifest_version=row["audio_manifest_version"],
            reask_count=int(row["reask_count"]),
            started_at=row["started_at"],
            last_turn_at=row["last_turn_at"],
            completed_at=row.get("completed_at"),
            finalize_result=dict(row.get("finalize_result") or {}),
        )


@dataclass(frozen=True)
class OnboardingTurn:
    id: str
    run_id: str
    user_id: str
    sequence_num: int
    prompt_id: str
    prompt_version: int
    transcript: str | None
    transcript_status: str
    audio_duration_ms: int | None = None
    # "voice" | "text" | None (no answer arrived — skipped or failed).
    input_mode: str | None = None
    extracted: dict[str, Any] = field(default_factory=dict)
    extraction_status: str = EXTRACTION_PENDING
    extraction_confidence: float | None = None
    extractor_version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def is_terminal(self) -> bool:
        """Will this prompt be asked again in this run? (Sequencing reads this.)"""
        return self.transcript_status in _TERMINAL_TRANSCRIPT_STATUSES

    @classmethod
    def from_row(cls, row: Any) -> OnboardingTurn:
        confidence = row.get("extraction_confidence")
        return cls(
            id=str(row["id"]),
            run_id=str(row["run_id"]),
            user_id=str(row["user_id"]),
            sequence_num=int(row["sequence_num"]),
            prompt_id=row["prompt_id"],
            prompt_version=int(row["prompt_version"]),
            transcript=row.get("transcript"),
            transcript_status=row["transcript_status"],
            audio_duration_ms=row.get("audio_duration_ms"),
            input_mode=row.get("input_mode"),
            extracted=dict(row.get("extracted") or {}),
            extraction_status=row["extraction_status"],
            extraction_confidence=float(confidence) if confidence is not None else None,
            extractor_version=int(row["extractor_version"]),
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
        )


_RUN_COLUMNS = """run_id, user_id, status, prompt_set_version, audio_manifest_version,
                  reask_count, started_at, last_turn_at, completed_at, finalize_result"""

_TURN_COLUMNS = """id, run_id, user_id, sequence_num, prompt_id, prompt_version,
                   transcript, transcript_status, audio_duration_ms, input_mode,
                   extracted, extraction_status, extraction_confidence,
                   extractor_version, created_at, updated_at"""

# Same list, qualified. `run_id` and `user_id` exist on both tables, so the one
# query that joins them has to say which side it means.
_TURN_COLUMNS_QUALIFIED = """a.id, a.run_id, a.user_id, a.sequence_num, a.prompt_id,
                             a.prompt_version, a.transcript, a.transcript_status,
                             a.audio_duration_ms, a.input_mode, a.extracted,
                             a.extraction_status, a.extraction_confidence,
                             a.extractor_version, a.created_at, a.updated_at"""


def _db():
    # Imported lazily: this module is pulled in by a route at import time, and
    # ClosetDatabase builds a connection pool on construction.
    from services.storage.closet_db import ClosetDatabase

    return ClosetDatabase()


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


def start_or_resume_run(
    user_id: str,
    prompt_set_version: int,
    audio_manifest_version: str,
    resume_window_hours: int = RESUME_WINDOW_HOURS,
) -> tuple[OnboardingRun, bool]:
    """Return the user's live run, creating one if there isn't a resumable one.

    Returns `(run, resumed)`. Idempotent — calling it twice in a row hands back
    the same run, which is what lets the client treat entering the voice step as
    a plain GET rather than something it must only do once.

    Resume rules (board #137 §5 Q4):
      - `awaiting_finalize` ALWAYS resumes, at any age. The answers are complete;
        there is nothing to re-ask, only a writer to re-kick. Ageing one out would
        strand a user who answered everything and then lost signal.
      - `in_progress` resumes while `last_turn_at` is inside the window, otherwise
        it's marked `abandoned` and a fresh run starts. The rows stay either way:
        finalize merges extractions across the user's unfinished runs.

    A NEW run always pins the CURRENT versions; a RESUMED run keeps the versions it
    started on, so re-recorded clips and re-worded prompts can't reach a user
    mid-conversation. That's the whole point of the pin, so the caller's arguments
    are deliberately ignored on the resume path.
    """
    with _db().get_connection() as conn:
        cursor = conn.cursor()

        # FOR UPDATE, and the abandon+insert below share this transaction: two
        # concurrent /state calls (app foregrounded twice, or a retry) must not
        # both decide the stale run needs replacing and create two runs.
        # Freshness is computed in SQL, against the database clock. Comparing a
        # returned timestamp to the app's `datetime.now()` would make the window
        # depend on how far the Railway container's clock has drifted from Postgres's.
        cursor.execute(
            f"""
            SELECT {_RUN_COLUMNS},
                   (last_turn_at > NOW() - (%s * INTERVAL '1 hour')) AS within_window
            FROM onboarding_runs
            WHERE user_id = %s AND status = ANY(%s)
            ORDER BY last_turn_at DESC
            LIMIT 1
            FOR UPDATE
            """,
            (resume_window_hours, user_id, list(_OPEN_STATUSES)),
        )
        row = cursor.fetchone()

        if row:
            existing = OnboardingRun.from_row(row)
            if existing.status == RUN_AWAITING_FINALIZE or row["within_window"]:
                return existing, True

            cursor.execute(
                "UPDATE onboarding_runs SET status = %s WHERE run_id = %s",
                (RUN_ABANDONED, existing.run_id),
            )
            logger.info(
                f"[ONB:{user_id[:8]}] abandoned stale run {existing.run_id[:8]} "
                f"(idle > {resume_window_hours}h) — starting fresh; its answers still merge at finalize"
            )

        cursor.execute(
            f"""
            INSERT INTO onboarding_runs (user_id, prompt_set_version, audio_manifest_version)
            VALUES (%s, %s, %s)
            RETURNING {_RUN_COLUMNS}
            """,
            (user_id, prompt_set_version, audio_manifest_version),
        )
        created = OnboardingRun.from_row(cursor.fetchone())
        logger.info(
            f"[ONB:{user_id[:8]}] started run {created.run_id[:8]} "
            f"(prompt_set=v{prompt_set_version} manifest={audio_manifest_version})"
        )
        _note_milestone(user_id, "onboarding_started")
        return created, False


def _note_milestone(user_id: str, milestone: str) -> None:
    """Record a funnel milestone. Blocking but tiny; never raises.

    Called on the two boundaries this module already owns — a run opening and a run
    closing — because they are the only places the server witnesses them. An onboarding
    turn must never fail because a funnel row did not write.
    """
    try:
        from services.observability import session_activity

        session_activity.record_milestone(_db(), user_id, milestone)
    except Exception:  # pragma: no cover — telemetry never gates onboarding
        pass


def get_run(run_id: str, user_id: str) -> OnboardingRun:
    """Fetch one run, scoped by user. Raises RunNotFound.

    `user_id` is in the WHERE clause, not asserted afterwards — a run id in a
    request body is client-supplied, and this is the only thing standing between
    it and another user's transcripts.
    """
    with _db().get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT {_RUN_COLUMNS} FROM onboarding_runs WHERE run_id = %s AND user_id = %s",
            (run_id, user_id),
        )
        row = cursor.fetchone()
    if not row:
        raise RunNotFound(f"run {run_id} not found for this user")
    return OnboardingRun.from_row(row)


def bump_reask(run_id: str, user_id: str) -> int:
    """Spend one unit of the run-wide re-ask budget. Returns the new count."""
    with _db().get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE onboarding_runs SET reask_count = reask_count + 1
            WHERE run_id = %s AND user_id = %s
            RETURNING reask_count
            """,
            (run_id, user_id),
        )
        row = cursor.fetchone()
    if not row:
        raise RunNotFound(f"run {run_id} not found for this user")
    return int(row["reask_count"])


def mark_awaiting_finalize(run_id: str, user_id: str) -> bool:
    """Every required prompt is answered; the writers haven't run yet.

    Returns False if the run had already moved on — a replayed final turn, which
    is normal rather than an error.
    """
    with _db().get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE onboarding_runs SET status = %s
            WHERE run_id = %s AND user_id = %s AND status = %s
            RETURNING run_id
            """,
            (RUN_AWAITING_FINALIZE, run_id, user_id, RUN_IN_PROGRESS),
        )
        return cursor.fetchone() is not None


def complete_run(run_id: str, user_id: str, finalize_result: dict[str, Any]) -> bool:
    """Record what finalize wrote and close the run. Returns False if already closed.

    One atomic compare-and-swap: status, timestamp and result move together, so a
    run can never read `complete` with an empty `finalize_result`.

    This is AT-LEAST-ONCE by construction, and deliberately so. The caller runs the
    writers first and calls this after, so a crash mid-write leaves the run in
    `awaiting_finalize` and the next `/state` re-kicks it. That's safe because every
    writer downstream is idempotent — `upsert_taste_identity` is confidence-monotonic,
    `upsert_taste_extraction` is passed the FIXED `onboarding` session marker so a
    repeat can't inflate conviction, and `known_facts` is a last-write-wins merge of
    the same values. Losing a finalize costs a cold session 1; repeating one costs
    nothing.
    """
    with _db().get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE onboarding_runs
            SET status = %s, completed_at = NOW(), finalize_result = %s
            WHERE run_id = %s AND user_id = %s AND status = %s
            RETURNING run_id
            """,
            (RUN_COMPLETE, Json(finalize_result or {}), run_id, user_id, RUN_AWAITING_FINALIZE),
        )
        won = cursor.fetchone() is not None
    if won:
        logger.info(f"[ONB:{user_id[:8]}] run {run_id[:8]} complete | wrote={finalize_result}")
        # On the CAS WINNER only. complete_run is at-least-once by design (see the
        # docstring), so the loser of a repeat is not a second completion.
        _note_milestone(user_id, "onboarding_complete")
    return won


# ---------------------------------------------------------------------------
# Turns
# ---------------------------------------------------------------------------


def record_turn(
    run_id: str,
    user_id: str,
    sequence_num: int,
    prompt_id: str,
    prompt_version: int,
    transcript: str | None,
    transcript_status: str,
    audio_duration_ms: int | None = None,
    input_mode: str | None = None,
) -> tuple[OnboardingTurn, bool]:
    """Persist one answered (or skipped) prompt. Returns `(turn, created)`.

    IDEMPOTENT on `(run_id, sequence_num)`. A retransmitted turn returns the stored
    row with `created=False` and writes nothing — the caller uses that to skip
    re-transcribing and re-extracting. Without it a flaky connection turns one answer
    into two rows, two Whisper bills, and a silently skipped prompt because the
    sequence advanced twice.

    Also stamps `last_turn_at`, which is what the resume window is measured against.
    Raises RunNotWritable if the run is closed, so a late turn against a finalized
    run is rejected rather than orphaned.
    """
    with _db().get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute(
            "SELECT status FROM onboarding_runs WHERE run_id = %s AND user_id = %s FOR UPDATE",
            (run_id, user_id),
        )
        run_row = cursor.fetchone()
        if not run_row:
            raise RunNotFound(f"run {run_id} not found for this user")
        if run_row["status"] != RUN_IN_PROGRESS:
            raise RunNotWritable(f"run {run_id} is {run_row['status']}, not accepting turns")

        cursor.execute(
            """
            INSERT INTO onboarding_accumulator
                (run_id, user_id, sequence_num, prompt_id, prompt_version,
                 transcript, transcript_status, audio_duration_ms, input_mode)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (run_id, sequence_num) DO NOTHING
            RETURNING id
            """,
            (
                run_id,
                user_id,
                sequence_num,
                prompt_id,
                prompt_version,
                transcript,
                transcript_status,
                audio_duration_ms,
                input_mode,
            ),
        )
        inserted = cursor.fetchone()

        cursor.execute(
            f"SELECT {_TURN_COLUMNS} FROM onboarding_accumulator WHERE run_id = %s AND sequence_num = %s",
            (run_id, sequence_num),
        )
        turn = OnboardingTurn.from_row(cursor.fetchone())

        if inserted:
            cursor.execute(
                "UPDATE onboarding_runs SET last_turn_at = NOW() WHERE run_id = %s",
                (run_id,),
            )

    return turn, inserted is not None


def set_extraction(
    turn_id: str,
    extracted: dict[str, Any],
    status: str,
    confidence: float | None = None,
    extractor_version: int = 1,
) -> bool:
    """Attach a per-prompt extractor's output to its turn. Returns False if the turn is gone.

    Separate from `record_turn` because extraction runs AFTER the response is on the
    wire (board #137 §5 Q2): transcription is inline because it decides whether to
    re-ask, extraction isn't because nothing in the turn waits on it. The row is
    written `pending` and filled in here.
    """
    with _db().get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE onboarding_accumulator
            SET extracted = %s, extraction_status = %s, extraction_confidence = %s,
                extractor_version = %s, updated_at = NOW()
            WHERE id = %s
            RETURNING id
            """,
            (Json(extracted or {}), status, confidence, extractor_version, turn_id),
        )
        return cursor.fetchone() is not None


def list_turns(run_id: str) -> list[OnboardingTurn]:
    """Every turn of one run, in the order they were asked.

    The read `sequencing.py` works from: what's been answered decides what's next.
    """
    with _db().get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT {_TURN_COLUMNS} FROM onboarding_accumulator WHERE run_id = %s ORDER BY sequence_num",
            (run_id,),
        )
        return [OnboardingTurn.from_row(row) for row in cursor.fetchall()]


def list_mergeable_turns(
    user_id: str,
    current_run_id: str,
    since_days: int = PRIOR_RUN_MERGE_DAYS,
) -> list[OnboardingTurn]:
    """Successful extractions from this user's EARLIER unfinished runs.

    The other half of the resume ruling: a user who answered five prompts last week
    and let the window lapse restarts the conversation, but their answers are still
    here. Finalize merges these under the current run's own answers.

    Excludes runs that already finalized — those were written to the real stores at
    the time, and replaying them would re-assert stale answers over newer ones.
    """
    with _db().get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT {_TURN_COLUMNS_QUALIFIED}
            FROM onboarding_accumulator a
            JOIN onboarding_runs r ON r.run_id = a.run_id
            WHERE a.user_id = %s
              AND a.run_id <> %s
              AND r.status <> %s
              AND a.extraction_status = %s
              AND a.created_at > NOW() - (%s * INTERVAL '1 day')
            ORDER BY a.created_at
            """,
            (user_id, current_run_id, RUN_COMPLETE, EXTRACTION_OK, since_days),
        )
        return [OnboardingTurn.from_row(row) for row in cursor.fetchall()]
