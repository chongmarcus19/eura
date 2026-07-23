"""Persistence + retention for per-turn records.

Split from turn_record.py on purpose: that module is imported by hot-path
producers (persona_client, intent_classifier, knowledge_selector) and stays
free of any DB dependency. This one owns the single write and the janitor, and
is only imported by the emission point.

Fire-and-forget in the sense CLAUDE.md means it: `persist()` is dispatched with
`asyncio.create_task` AFTER `[DONE]` is on the wire, and the blocking psycopg2
work inside it runs in a worker thread via `asyncio.to_thread`, so it never
occupies the event loop that other turns are streaming on. A failure here logs
at debug and is otherwise invisible — a diagnostic must never cost a turn.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid

from psycopg2.extras import Json

from services.observability.turn_record import TurnRecord, close

logger = logging.getLogger(__name__)

# Retention. 30 days is chosen against the purpose, not against disk: these rows
# exist to explain a turn a founder can still remember, and to hold a window wide
# enough to compare "sessions feel slower later" across a few weeks of use. It is
# also the shortest window that keeps verbatim prompt context — the volatile block
# carries what the user said — from lingering longer than it is useful.
#
# Rough size: a turn is ~3-6KB (the volatile SESSION CONTEXT block dominates).
# At 200 turns/day that is ~1MB/day, ~30MB steady state. The prefix table is
# content-addressed, so it holds one row per DISTINCT prompt build — tens of rows,
# not one per session.
RETENTION_DAYS = 30

# The janitor runs at most this often per process, on the back of a turn write.
# No scheduler, no lifespan hook: migration 047 records that retiring
# data_retention_scheduler is exactly how mart_events and outfit_generations
# ended up growing without limit. Retention that lives inside the writer cannot
# be retired separately from the writer.
_PRUNE_INTERVAL_SEC = 3600.0
# None means "never pruned in this process", NOT 0.0. `time.monotonic()` is
# seconds since boot on Linux, so on a freshly-booted host `now - 0.0` is a small
# number and the very first write reads as "pruned recently" — retention would
# then not start until the machine had been up an hour. Harmless in production
# and invisible locally (a laptop is always past the interval), which is exactly
# the kind of environment-dependent behaviour that only ever shows up somewhere
# inconvenient. An explicit sentinel has no such dependency.
_last_prune_at: float | None = None

# One-shot latch for the "ids aren't UUIDs, nothing is being written" warning.
_warned_non_uuid: bool = False


def _is_uuid(value: str | None) -> bool:
    if not value:
        return False
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def _write_sync(record: TurnRecord) -> None:
    """The blocking half. Runs in a worker thread, never on the event loop."""
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()

        # Content-addressed prefix. ON CONFLICT DO NOTHING makes this a no-op on
        # every turn after the first that built this exact prompt — including
        # across sessions and across processes, which is what makes storing the
        # full 60KB prefix affordable at all.
        if record.prompt_prefix_sha256 and record._prefix_text:
            cursor.execute(
                """
                INSERT INTO turn_prompt_prefixes (prefix_sha256, prefix_text, prefix_chars)
                VALUES (%s, %s, %s)
                ON CONFLICT (prefix_sha256) DO NOTHING
                """,
                (record.prompt_prefix_sha256, record._prefix_text, len(record._prefix_text)),
            )

        cursor.execute(
            """
            INSERT INTO turn_records
                (session_id, user_id, turn_number, intent, prompt_prefix_sha256, payload)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                record.session_id,
                record.user_id,
                record.turn_number,
                record.intent,
                record.prompt_prefix_sha256,
                Json(record.payload or {}),
            ),
        )


def _prune_sync() -> tuple[int, int]:
    """Delete expired turns, then prefixes nothing references any more."""
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        # `%s * INTERVAL '1 day'` rather than INTERVAL '%s days': psycopg2 would
        # interpolate into the quoted literal too, which happens to work for an
        # int and stops working the moment anyone makes the value configurable.
        cursor.execute(
            "DELETE FROM turn_records WHERE created_at < NOW() - (%s * INTERVAL '1 day')",
            (RETENTION_DAYS,),
        )
        turns = cursor.rowcount or 0
        # Prefixes are shared across sessions, so they can only go once no
        # surviving turn points at them. The age guard keeps a prefix that was
        # just written by an in-flight turn from being swept before its row lands.
        cursor.execute(
            """
            DELETE FROM turn_prompt_prefixes p
            WHERE p.first_seen_at < NOW() - (%s * INTERVAL '1 day')
              AND NOT EXISTS (
                    SELECT 1 FROM turn_records t WHERE t.prompt_prefix_sha256 = p.prefix_sha256
              )
            """,
            (RETENTION_DAYS,),
        )
        prefixes = cursor.rowcount or 0
    return turns, prefixes


async def persist(record: TurnRecord | None) -> None:
    """Write one turn record. Never raises, never blocks the loop."""
    if record is None:
        return
    close(record)
    try:
        if not _is_uuid(record.session_id) or not _is_uuid(record.user_id):
            # Dev/sandbox identities (DEV_USER_ID, "test-user") are not real rows
            # in `users`, and the FK would reject them. Skipping is right — but
            # skipping SILENTLY is not. If a deploy ever produces non-UUID ids,
            # every turn is dropped and the only symptom is an empty table, found
            # at the moment someone sits down to read it. Warn ONCE per process:
            # loud enough to see in Railway, quiet enough that local runs (where
            # this is the normal, expected case) don't spam a line per turn.
            global _warned_non_uuid
            if not _warned_non_uuid:
                _warned_non_uuid = True
                logger.warning(
                    "[TURN_RECORD] skipping writes — ids are not UUIDs (session=%s user=%s). "
                    "Expected locally (DEV_USER_ID / test-user); in prod it means NOTHING is "
                    "being recorded. Logged once per process.",
                    record.session_id,
                    record.user_id,
                )
            return
        await asyncio.to_thread(_write_sync, record)
    except Exception as e:
        logger.debug(f"[TURN_RECORD] write failed (non-fatal): {type(e).__name__}: {e}")
        return

    global _last_prune_at
    now = time.monotonic()
    if _last_prune_at is not None and now - _last_prune_at < _PRUNE_INTERVAL_SEC:
        return
    _last_prune_at = now
    try:
        turns, prefixes = await asyncio.to_thread(_prune_sync)
        if turns or prefixes:
            logger.info(f"[TURN_RECORD] pruned | retention_days={RETENTION_DAYS} | turns={turns} | prefixes={prefixes}")
    except Exception as e:
        logger.debug(f"[TURN_RECORD] prune failed (non-fatal): {type(e).__name__}: {e}")


# Strong references to in-flight writes. asyncio holds only a weak reference to a
# running task, so without this a record can be garbage-collected mid-write.
_INFLIGHT: set[asyncio.Task] = set()


def persist_in_background(record: TurnRecord | None) -> None:
    """Dispatch `persist` without awaiting it. Call this after [DONE]."""
    if record is None:
        return
    try:
        task = asyncio.create_task(persist(record))
        _INFLIGHT.add(task)
        task.add_done_callback(_INFLIGHT.discard)
    except RuntimeError:
        # No running loop (sync test, script). Nothing to do — the record is a
        # diagnostic, not a durable side effect of the turn.
        logger.debug("[TURN_RECORD] no running loop — record dropped")
