"""Per-turn record — the CARRIER, not the cargo.

One row per coaching turn, answering "why did she say that?" without opening
logs. Board #127 froze the *field list* until three genuinely-bad turns have been
identified and the what-would-we-have-needed question is answered against them.
So this module builds the thing that carries fields and deliberately does not
settle which fields ride in it.

Everything the design has to get right, and how:

1. ONE RECORD PER TURN, JOINABLE TO A SESSION LATER.
   `session_id` + `turn_number` are columns; `turn_number` is a monotonic
   per-session counter kept here (see `_TURN_SEQ`). It is NOT
   `len(conversation_history)` — that list is truncated to the last 5 entries in
   session_state, so the existing raw_session_logs.turn_number saturates at 5 and
   cannot order a long session. This counter does not.

   There is deliberately no FK to a sessions table and no session-start /
   session-end hook: the session boundary is being unified in a parallel change.
   A plain UUID column is the clean seam — it can gain the FK later without
   touching a single stored row.

2. ADDITIVE SHAPE — no schema churn per field.
   Two promoted columns, everything else in a JSONB `payload`. The promotion rule
   is narrow and worth stating, because "promote the useful ones" is how a JSONB
   table turns back into a wide table: a field earns a column ONLY if a query
   FILTERS or JOINS on it. That is `session_id`, `user_id`, `turn_number`,
   `created_at` (retention + ordering), `intent` (the coarse slice you group by),
   and `prompt_prefix_sha256` (the drift query is literally
   `GROUP BY session_id, prompt_prefix_sha256` — see §4).
   Every draft field — decided_by, handler, knowledge_selected, taste_state,
   mart_events — is a payload key. Adding one is `note(new_field=...)` and
   nothing else: no migration, no ALTER, no deploy ordering.

3. NEVER ON THE RESPONSE PATH.
   Producers call `note(...)` — a dict update on an object already in memory, no
   I/O, no await, wrapped in a bare except. The single write happens after
   `[DONE]` is on the wire, dispatched with `asyncio.create_task`, and the
   blocking psycopg2 call inside it runs in a worker thread. PR #433 removed
   ~870ms of accidental latency from this exact path; nothing here hands it back.
   tests/test_turn_record.py guards the "no I/O in note()" property.

4. PROMPT STORAGE (settled by board #127, with one deliberate improvement).
   The coaching prompt is ~16.8k tokens, ~15.4k of it a stable cached prefix.
   Board: full prefix once per session, sha256 every turn, volatile SESSION
   CONTEXT verbatim every turn.

   Implemented content-addressed instead of once-per-session: the prefix is
   stored in `turn_prompt_prefixes` keyed BY ITS HASH, inserted ON CONFLICT DO
   NOTHING. This is strictly cheaper and strictly more useful than once-per-
   session:
     - cheaper — the prefix is identical across sessions, so session 1 stores
       60KB and every session after it stores zero, rather than 60KB each.
     - more useful — the board's stated purpose for the snapshot is "you can diff
       against the session snapshot when needed". Once-per-session stores only
       the FIRST prefix, so when a turn's hash differs you learn that something
       changed and have nothing to diff against. Content-addressing stores BOTH
       sides of the flip, so the diff is actually available.

   A per-turn hash that differs from the session's first hash IS the finding: one
   of the fourteen conditional sections in prompts/eura_coaching_system.py flipped
   mid-session (voice_mode disappears when the camera opens; commerce sections
   appear once products have been shown; escalation follows coaching state) and
   the 15.4k-token prefix was re-read. Paired with cache_write from #433, that is
   what proves or kills the theory that cache thrash is why later sessions feel
   slower.

5. RETENTION — decided now, not on the day the table is huge.
   30 days, enforced by a throttled sweep inside the writer (see
   turn_record_store.prune). This table is the one that most obviously becomes
   the next unbounded one: migration 047 already records that retiring
   data_retention_scheduler left mart_events and outfit_generations growing
   without limit, with the note "if retention matters, re-add a slim janitor".
   The janitor is in the writer so it cannot be forgotten separately from it.

How producers use it — no call signatures change anywhere:

    from services.observability import turn_record
    turn_record.note(intent="fashion_question", decided_by="regex_fast_path")

`note()` is a no-op when no turn is open (sandbox harnesses, tests, HTTP routes
that don't go through the CLM), so producers never need to check.
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# Kill switch. Default ON: the whole point is to have records from the next live
# coaching sessions, and a diagnostic that ships dark is a diagnostic that isn't
# there when the bad turn happens. Set EURA_TURN_RECORD_ENABLED=false to disable.
ENABLED = os.getenv("EURA_TURN_RECORD_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")

# Marker that splits the cached prefix from the per-turn SESSION CONTEXT block.
# Mirrors PersonaClient._SESSION_CONTEXT_MARKER; kept as its own constant so this
# module has no import dependency on the LLM client (and so a drift between the
# two shows up as prefix_split=False in the record rather than as silence).
SESSION_CONTEXT_MARKER = "\n\n---\n\nSESSION CONTEXT"

# The volatile block is stored verbatim every turn. It carries the rendered
# avoids, the knowledge body and the transcript — the things you need to tell
# "she ignored a known preference" from "the preference never reached the
# prompt". Capped so one pathological turn can't write a megabyte.
MAX_VOLATILE_CHARS = 24_000
MAX_PREFIX_CHARS = 200_000


# ---------------------------------------------------------------------------
# Per-session turn numbering
# ---------------------------------------------------------------------------
# Bounded LRU so a long-lived process can't accumulate one entry per session
# forever. Sessions evicted after _MAX_TRACKED_SESSIONS restart their numbering,
# which is acceptable: created_at still orders them, and the cap is far above the
# number of sessions a single worker holds concurrently.
_MAX_TRACKED_SESSIONS = 512
_TURN_SEQ: OrderedDict[str, int] = OrderedDict()


def _next_turn_number(session_id: str) -> int:
    n = _TURN_SEQ.get(session_id, 0) + 1
    _TURN_SEQ[session_id] = n
    _TURN_SEQ.move_to_end(session_id)
    while len(_TURN_SEQ) > _MAX_TRACKED_SESSIONS:
        _TURN_SEQ.popitem(last=False)
    return n


@dataclass
class TurnRecord:
    """A mutable bag that follows one turn through the stack.

    Mutable on purpose. Producers deep in the call stack mutate this object
    rather than rebinding the ContextVar, because `asyncio.wait_for` (used by
    hume.py around `process_user_request`) wraps the coroutine in a Task, and a
    Task COPIES the context at creation. A `.set()` from inside would never be
    visible to the caller; a mutation of a shared object always is.
    """

    session_id: str
    user_id: str
    turn_number: int
    path: str = "live"
    started_at: float = field(default_factory=time.monotonic)

    # Promoted (column) fields. Both stay None on turns that never got there —
    # a greeting-path turn has no intent and no coaching prompt, and that is
    # itself worth being able to see.
    intent: str | None = None
    prompt_prefix_sha256: str | None = None

    # Everything else. DRAFT — see module docstring; the field list is not
    # settled and must not be settled here.
    payload: dict[str, Any] = field(default_factory=dict)

    # The full stable prefix, carried out-of-band so it lands in the
    # content-addressed prefix table rather than in every turn's payload.
    _prefix_text: str | None = None

    # Set once the record has been handed to the writer. Late background work
    # (a fire-and-forget extraction finishing after the turn) must not mutate a
    # record that is already being persisted.
    closed: bool = False

    def note(self, **fields: Any) -> None:
        if self.closed:
            return
        for key, value in fields.items():
            if key == "intent":
                self.intent = value if value is None else str(value)
            self.payload[key] = value

    def append(self, key: str, value: Any) -> None:
        """Accumulate into a list-valued payload slot (e.g. mart_events)."""
        if self.closed:
            return
        bucket = self.payload.get(key)
        if not isinstance(bucket, list):
            bucket = []
            self.payload[key] = bucket
        bucket.append(value)


_CURRENT: ContextVar[TurnRecord | None] = ContextVar("eura_turn_record", default=None)


# ---------------------------------------------------------------------------
# Lifecycle — called by the emission point (api/routes/hume.py)
# ---------------------------------------------------------------------------


def begin_turn(*, session_id: str, user_id: str, path: str = "live") -> TurnRecord | None:
    """Open a record for this turn and publish it to descendants.

    Returns the record so the caller can hold it in a LOCAL. Read it back from
    the local, not from the ContextVar: an async generator's later `asend()`
    calls are not guaranteed to run in the context the first one set, but a local
    in the generator frame always survives.
    """
    if not ENABLED:
        return None
    try:
        record = TurnRecord(
            session_id=session_id,
            user_id=user_id,
            turn_number=_next_turn_number(session_id),
            path=path,
        )
        _CURRENT.set(record)
        return record
    except Exception:  # pragma: no cover — a diagnostic must never break a turn
        return None


def current() -> TurnRecord | None:
    if not ENABLED:
        return None
    try:
        return _CURRENT.get()
    except Exception:  # pragma: no cover
        return None


def note(**fields: Any) -> None:
    """Record fields on the open turn. No-op when no turn is open.

    Pure in-memory dict writes. No I/O, no await, no exceptions escape — this is
    what makes it safe to call from anywhere on the response path.
    """
    if not ENABLED:
        return
    try:
        record = _CURRENT.get()
        if record is not None:
            record.note(**fields)
    except Exception:  # pragma: no cover
        pass


def append(key: str, value: Any) -> None:
    """Accumulate into a list-valued slot on the open turn. No-op when none."""
    if not ENABLED:
        return
    try:
        record = _CURRENT.get()
        if record is not None:
            record.append(key, value)
    except Exception:  # pragma: no cover
        pass


def record_mart_event(event: dict) -> None:
    """Attach a mart drop/card that fired during this turn, as TURN METADATA.

    Public slot for the commerce lane to call into; nothing in services/mart or
    need_generator is wired to it here, deliberately — that is another engineer's
    lane. Note that mart_events.session_id was dropped in migration 051, so mart
    events currently cannot be joined to a session at all; this carrier is the
    cheaper way to get them onto a turn if that is wanted.

    Never a session delimiter — explicit board decision.
    """
    append("mart_events", event)


# ---------------------------------------------------------------------------
# Prompt capture (board #127 — settled)
# ---------------------------------------------------------------------------


def record_prompt(system_message: str | None) -> None:
    """Capture a coaching system prompt: prefix hash + volatile verbatim.

    Called with the system prompt as it is actually about to go on the wire, so
    the hash describes what the model saw rather than what an assembler intended.

    FIRST call in a turn wins; later ones land in `extra_coaching_calls` (see
    `record_llm_call`). Two reasons it is first rather than last. The promoted
    `prompt_prefix_sha256` column has to be deterministic — it is the key the
    cache-drift query groups on, and a column that silently reflects whichever
    call happened to go second is worse than no column. And the second prompt in
    a turn is the one most likely to be a non-coaching prompt with no SESSION
    CONTEXT marker (the dormant generation handlers build one), which would
    otherwise overwrite a real coaching hash with a whole-prompt hash.
    """
    if not ENABLED or not system_message:
        return
    try:
        record = _CURRENT.get()
        if record is None or record.closed:
            return

        if SESSION_CONTEXT_MARKER in system_message:
            prefix, volatile_tail = system_message.split(SESSION_CONTEXT_MARKER, 1)
            volatile = SESSION_CONTEXT_MARKER + volatile_tail
            split = True
        else:
            # Non-coaching system prompt, or the marker drifted. Hash the whole
            # thing and say so, rather than silently recording a prefix that is
            # actually prefix+volatile and whose hash then changes every turn.
            prefix, volatile, split = system_message, "", False

        # Hash exactly the bytes we STORE, not the bytes we were handed. The
        # prefix table is content-addressed: storing a truncated text under the
        # digest of the untruncated original would put a row in it whose text
        # does not hash to its own primary key, and every later lookup would be
        # quietly wrong. The cap is far above the real ~60KB prefix, so this only
        # matters in the pathological case — which is exactly when a silently
        # broken invariant would be hardest to spot.
        prefix_stored = prefix[:MAX_PREFIX_CHARS]
        captured = {
            "prefix_split": split,
            "prefix_chars": len(prefix),
            "prefix_truncated": len(prefix) > MAX_PREFIX_CHARS,
            "volatile_chars": len(volatile),
            "volatile": volatile[:MAX_VOLATILE_CHARS],
            "volatile_truncated": len(volatile) > MAX_VOLATILE_CHARS,
        }

        if record.prompt_prefix_sha256 is not None:
            _append_extra_call(record, {"prompt": captured})
            return

        record.prompt_prefix_sha256 = hashlib.sha256(prefix_stored.encode("utf-8")).hexdigest()
        record._prefix_text = prefix_stored
        record.note(prompt=captured)
    except Exception:  # pragma: no cover
        pass


def record_llm_call(info: dict) -> None:
    """Capture one coaching LLM call's telemetry (model, cache, latency).

    Same first-wins rule as `record_prompt`, and for the same reason: a turn that
    made two coaching calls must not look like a turn that made one. One call is
    overwhelmingly the norm — the controller runs a single handler per turn — so
    `payload.llm` stays directly queryable and the list only appears when there
    was genuinely something extra to say.
    """
    if not ENABLED or not info:
        return
    try:
        record = _CURRENT.get()
        if record is None or record.closed:
            return
        if "llm" in record.payload:
            _append_extra_call(record, {"llm": info})
            return
        record.note(llm=info)
    except Exception:  # pragma: no cover
        pass


def _append_extra_call(record: TurnRecord, entry: dict) -> None:
    """Second-and-later coaching calls in one turn. Nothing is dropped."""
    record.append("extra_coaching_calls", entry)


def close(record: TurnRecord | None) -> None:
    """Mark a record final. Idempotent; safe on None."""
    if record is not None:
        record.closed = True
