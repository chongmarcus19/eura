"""The durable record that a session existed — one row per session, written per turn.

WHY THIS IS NOT WRITTEN AT SESSION END. There was no sessions table at all: a
"session" is a UUID minted in-process by SessionState and stamped onto rows in
raw_session_logs / turn_records / distilled_sessions, alive only on the in-memory
controller. The obvious fix — write the row when the session ends — does not
survive contact with two facts:

  1. A Railway redeploy takes the end write with it. The lifespan shutdown never
     iterates hume._controllers and never calls on_session_end_async(); worse,
     _finalize_session_end opens with a 10s grace sleep, so a socket closing during
     the deploy loses the write before it starts.
  2. Text sessions have no end at all. conversation.py caches controllers in a
     TTLCache(ttl=900) and eviction discards them silently.

So the row is written from the TURN path (`upsert_turn`, called once per turn from
`EuraController._log_raw_session_turn`), and `mark_ended` is a refinement layered on
top. A lost end write costs precision on session duration. It never costs the
existence of the session, which is all a retention cohort needs.

CONTRACT, inherited from this package's __init__: nothing here may affect behaviour
or add latency to a turn. Every entry point swallows its own exceptions and degrades
to "no row". The caller is already a fire-and-forget background task; these functions
are the BLOCKING half and must be reached through `asyncio.to_thread`.
"""

from __future__ import annotations

import logging

# Reused rather than re-implemented: dev/sandbox identities (DEV_USER_ID, "test-user")
# are not rows in `users` and the FK rejects them. A second copy of this predicate is a
# second thing to drift, and the two writers must agree on what they skip.
from services.observability.turn_record_store import _is_uuid

logger = logging.getLogger(__name__)

# One-shot latch for the non-UUID warning, same reasoning as turn_record_store: loud
# enough to see in Railway (where it means NOTHING is being recorded), quiet enough
# that local runs don't emit a line per turn.
_warned_non_uuid: bool = False


def _enabled() -> bool:
    """Call-time read so a test or the build-loop MCP can monkeypatch it."""
    try:
        from utils import config

        return bool(config.EURA_INSTRUMENTATION_ENABLED)
    except Exception:
        # A missing or unreadable flag must not cost a turn — default to recording.
        return True


def _skip_ids(session_id: str | None, user_id: str | None) -> bool:
    """True when these ids can't be written. Warns once per process."""
    if _is_uuid(session_id) and _is_uuid(user_id):
        return False
    global _warned_non_uuid
    if not _warned_non_uuid:
        _warned_non_uuid = True
        logger.warning(
            "[SESSION_ACTIVITY] skipping writes — ids are not UUIDs (session=%s user=%s). "
            "Expected locally (DEV_USER_ID / test-user); in prod it means retention is "
            "recording NOTHING. Logged once per process.",
            session_id,
            user_id,
        )
    return True


# The quality counters (migration 072) this writer flushes. A key outside this set is
# IGNORED: the dict comes from `note_quality`, which anything on the turn path can call,
# and a column name is not a place to trust a caller. All five are always written — the
# set is fixed and small, so there is no dynamic SQL here and no f-string near it.
_QUALITY_COLUMNS = (
    "canned_turns",
    "reasoner_completions",
    "reasoner_failures",
    "reconnect_count",
    "total_latency_ms",
)


def upsert_turn(
    db,
    *,
    session_id: str,
    user_id: str,
    modality: str,
    turn_count: int,
    quality: dict[str, int] | None = None,
) -> None:
    """Record that this session is alive, has taken `turn_count` turns, and how it went.

    Blocking — call from a worker thread. The INSERT arm fires once, on the first turn,
    and stamps `started_at`; every later turn takes the DO UPDATE arm.

    EVERY COUNTER IS ABSOLUTE AND MERGED WITH GREATEST, never incremented. Two reasons,
    and they compound:

      - The write is dispatched from a fire-and-forget background task, so a retry or a
        duplicated task must CONVERGE on the right number rather than inflate it.
      - The counters live in memory on SessionState. If a process restart hands an
        existing session_id to a fresh controller, its tallies start at zero — and a
        plain assignment would overwrite the accumulated row with those zeros. GREATEST
        makes the row monotonic, so a restart can only fail to advance it.

    `turn_count` comes from `SessionState.turns_elapsed`, the same counter
    raw_session_logs.turn_number uses (a counter, not len(conversation_history) — that
    list is trimmed to the last 5, the defect noted on _log_raw_session_turn).

    `modality` is NOT updated on conflict. A session is voice or text at birth; a later
    turn claiming otherwise is a bug, and letting the row flip would hide it.

    `quality` is SessionState.quality_counters. None or an empty dict writes zeros on
    INSERT and, thanks to GREATEST, cannot lower an existing row.
    """
    if not _enabled() or _skip_ids(session_id, user_id):
        return

    q = quality or {}
    counters = tuple(int(q.get(col, 0) or 0) for col in _QUALITY_COLUMNS)

    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO session_activity
                (session_id, user_id, modality, started_at, last_turn_at, turn_count,
                 canned_turns, reasoner_completions, reasoner_failures,
                 reconnect_count, total_latency_ms)
            VALUES (%s, %s, %s, NOW(), NOW(), %s, %s, %s, %s, %s, %s)
            ON CONFLICT (session_id) DO UPDATE SET
                last_turn_at         = NOW(),
                turn_count           = GREATEST(EXCLUDED.turn_count,           session_activity.turn_count),
                canned_turns         = GREATEST(EXCLUDED.canned_turns,         session_activity.canned_turns),
                reasoner_completions = GREATEST(EXCLUDED.reasoner_completions, session_activity.reasoner_completions),
                reasoner_failures    = GREATEST(EXCLUDED.reasoner_failures,    session_activity.reasoner_failures),
                reconnect_count      = GREATEST(EXCLUDED.reconnect_count,      session_activity.reconnect_count),
                total_latency_ms     = GREATEST(EXCLUDED.total_latency_ms,     session_activity.total_latency_ms)
            RETURNING (xmax = 0) AS inserted
            """,
            (session_id, user_id, modality, turn_count, *counters),
        )
        # `xmax = 0` is true only on the INSERT arm — on the DO UPDATE arm xmax carries
        # the locking transaction id. So this is "was this the first turn of this
        # session", without a second SELECT.
        row = cursor.fetchone()
        first_turn_of_session = bool(row and row["inserted"])

    # FUNNEL: first_real_turn.
    #
    # OUTSIDE THE TRANSACTION ABOVE, and only once per session. Inside it, a missing
    # `user_milestones` (a database where 073 has not run) would raise and roll back the
    # session_activity write with it — making Tier 1's retention row depend on Tier 3's
    # table. That is exactly the coupling the separate-connection rule elsewhere in this
    # write exists to prevent. Once-per-session rather than once-per-turn keeps the extra
    # checkout negligible; the table's own first-write-wins does the rest.
    if first_turn_of_session:
        # Guarded HERE as well as inside record_milestone. This module's contract is that
        # every entry point swallows its own exceptions, and by this line the
        # session_activity row is already committed — letting anything escape would
        # report a failure for a write that succeeded, to a caller whose only recourse is
        # to log it. Belt and braces on the one path where the two tiers touch.
        try:
            record_milestone(db, user_id, "first_real_turn")
        except Exception as e:
            logger.debug(f"[MILESTONE] first_real_turn not recorded (non-fatal): {type(e).__name__}: {e}")


def mark_ended(db, session_id: str) -> None:
    """Stamp a clean close. Blocking — call from a worker thread.

    `AND ended_at IS NULL` makes this idempotent and makes the FIRST close win: the
    session-end path is claimed once (FSM ENDED is the latch) but the row may also be
    reached by a later sweep, and the first stamp is the accurate one.

    A row that never gets here keeps ended_at NULL. That is the expected outcome of a
    redeploy, not an error — read `last_turn_at` for duration.
    """
    if not _enabled() or not _is_uuid(session_id):
        return
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE session_activity SET ended_at = NOW() WHERE session_id = %s AND ended_at IS NULL",
            (session_id,),
        )


# ---------------------------------------------------------------------------
# MILESTONES (migration 073) — the onboarding funnel.
# ---------------------------------------------------------------------------

# The mart event types that count as an INTERACTION. `mart_events` records
# 'impression' too — the card rendering on screen, which is not a thing the user
# did — and `tracking.log_mart_events_batch` is the single writer for every type.
# Ungated, this milestone fires for anyone who scrolls past the feed and the funnel
# step degenerates into "the app opened and the feed painted", which `first_real_turn`
# already tells us.
#
# THE GATE LIVES HERE, NOT AT THE CALL SITE, so the batch endpoint stays a dumb pipe
# and the definition of "interaction" has one home.
#
# 'unlike' is excluded on purpose. It IS intentional, but it is only reachable after a
# 'like', so the earlier event has already set the milestone — admitting it changes no
# outcome while widening the allowlist.
MART_INTERACTION_EVENTS = frozenset({"card_click", "modal_open", "buy_click", "like"})

# Every milestone the table's CHECK admits. Kept here so a typo at a call site is a
# no-op with a log line rather than a constraint violation on a background path.
_MILESTONES = frozenset(
    {
        "onboarding_started",
        "onboarding_complete",
        "first_real_turn",
        "first_camera_use",
        "first_mart_interaction",
    }
)


def record_milestone(db, user_id: str, milestone: str) -> None:
    """Record the FIRST time a user reached `milestone`. Blocking; never raises.

    Idempotent by construction: the composite primary key (user_id, milestone) plus
    ON CONFLICT DO NOTHING means every caller can fire on every occurrence and the row
    keeps the earliest timestamp. No read-before-write, no lock, no way to double-count.

    Callers are ordinary product paths (the onboarding store, the camera transport, the
    mart batch endpoint), so this swallows everything: a funnel row must never be the
    reason an onboarding turn or a tracking POST fails.
    """
    if not _enabled() or not _is_uuid(user_id):
        return
    if milestone not in _MILESTONES:
        logger.debug("[MILESTONE] unknown milestone %r — ignored", milestone)
        return
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO user_milestones (user_id, milestone)
                VALUES (%s, %s)
                ON CONFLICT (user_id, milestone) DO NOTHING
                """,
                (user_id, milestone),
            )
    except Exception as e:
        logger.debug(f"[MILESTONE] {milestone} not recorded (non-fatal): {type(e).__name__}: {e}")


def record_mart_interaction(db, user_id: str, event_types) -> None:
    """`first_mart_interaction`, but only for events that mean the user did something.

    Takes the whole batch's event types so the caller does not have to know the rule —
    see MART_INTERACTION_EVENTS for why 'impression' is not one of them.
    """
    try:
        if any(str(t) in MART_INTERACTION_EVENTS for t in (event_types or ())):
            record_milestone(db, user_id, "first_mart_interaction")
    except Exception as e:  # pragma: no cover — a tracking POST must not fail on this
        logger.debug(f"[MILESTONE] mart interaction not recorded (non-fatal): {e}")
