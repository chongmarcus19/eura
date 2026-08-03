"""Taste-identity resolution for Phase C (board #350 item 2).

C must resolve taste from a RESOLVABLE SOURCE, not a single env var, so run 1 exercises the
taste-bearing half of C and the multi-profile A/B slice is real (one photo across N seeded
profiles -> different fixes + direction_alignment, IDENTICAL disposition). Precedence:

  1. an inline profile block passed by the caller (dict or str)
  2. a user_id -> users.taste_identity (seeded by eura-profile-injection set_profile; seeded ids
     start with test_). Read via the PUBLIC ClosetDatabase.get_taste_identity — no MCP dependency
     inside the instrument (the MCP writes the DB, the instrument reads it).
  3. VISUAL_QA_TASTE_JSON env var (Wahab-authored QA taste) — now ONE source, not the only one.
  4. None -> C treats lane alignment as unknown; NO placeholder is ever seeded.

This is taste-BEARING and is used ONLY by Phase C. It never enters Phase B (the diet).
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


class TasteResolutionError(RuntimeError):
    """A taste source was SPECIFIED but could not be resolved. Taste-bearing C must not silently
    run taste-less (board #356): the name-vs-uuid bug produced a plausible-but-taste-less C and
    every Tier-1 check still passed (the diet audit passes trivially when taste is nowhere at all).
    FAIL LOUD instead of defaulting to NULL."""


def _read_taste_identity(user_id: str) -> Any:
    """Read taste_identity, retrying ONCE on a dead connection (board #539).

    THE FAILURE: CD's first inspect_call of a session died with "server closed the connection
    unexpectedly"; the retry worked. The reasoner is unusually exposed to this — it is the one
    caller that reaches the DB after ~40s of pure LLM work, and from a process that can sit idle for
    many minutes between calls.

    WHY A RETRY AND NOT A LIVENESS CHECK, since "just retry" deserves an argument:

    The connection is killed by something we do not control — Railway's proxy, a Postgres restart, a
    failover, a network blip. NONE of those correlate with idle time, so no threshold prevents them;
    a probe against the live pool reconnected cleanly at 25s, 45s, 120s, 240s and 300s idle, which
    falsified the idle-reaping theory outright (board #543). "Make the connection not die" is not
    an available option.

    That leaves detect-before-use or recover-on-failure. Detect-before-use means validating on every
    checkout, which by closet_db's own docstring costs 5-15ms on EVERY DB call in the product,
    including the voice path trimmed to ~30s over an entire campaign — real latency everywhere to
    catch something rare. Recover-on-failure costs nothing until it happens.

    For a READ-ONLY, IDEMPOTENT query against a networked DB behind a proxy, retry-once IS the
    designed behaviour. It is a band-aid only if it is silent, which is why the log below is loud.

    RETRY ONLY ON A CONNECTION-LEVEL ERROR, never on a missing row. resolve_taste_identity is
    FAIL-LOUD by design (#356): a user_id that resolves to nothing MUST raise rather than silently
    become a no-taste run, because masking that is the exact bug the guard exists for. A blanket
    retry-on-Exception would blur the two, so the except clause names the psycopg2 transport errors
    and nothing else.

    SCOPE, checked rather than assumed: this is the only DB access ON A LIVE TURN that can raise.
    The reasoner touches the DB in exactly three places —
      taste.py            (here)            raises, and is the one run_c cannot proceed without
      retriever.py        closet matches    documented "never raises", swallows everything
      persistence.py      store/read        OFFLINE ONLY — store_artifact and read_artifacts are
                                            called from scripts/reasoner_{run,run1,harness}.py and
                                            from no live path, so a dead connection there fails a
                                            harness run, not a user's turn
    So fixing it here covers the x-ray AND production, since run_c is the prod path too.
    closet_db.py is untouched.

    """
    from psycopg2 import InterfaceError, OperationalError

    from services.storage.closet_db import ClosetDatabase

    try:
        return ClosetDatabase().get_taste_identity(user_id)
    except (OperationalError, InterfaceError) as e:
        # LOUD ON PURPOSE (Marcus, board #542-544). The objection to a retry is that it HIDES the
        # problem, and that objection is right about a silent one. This logs at WARNING every single
        # time it fires, with the phase and the error, so the recovery is visible in the logs rather
        # than absorbed. Recovered AND observable, not recovered and forgotten.
        #
        # If this line shows up often, the transient is not transient and the answer is upstream —
        # that is a finding, and it is one we currently have no way to make because the failure
        # leaves no trace at all today.
        logger.warning(
            "[REASONER_DB_RETRY] the taste read hit a dead connection and is retrying ONCE | "
            "%s: %s | if you are seeing this repeatedly the pool needs attention, not this retry",
            type(e).__name__,
            e,
        )
        # The pool discards a connection that errored on checkout, so the retry gets a fresh one.
        return ClosetDatabase().get_taste_identity(user_id)


def resolve_taste_identity(inline: Any = None, user_id: str | None = None) -> Any:
    """Resolve taste per the #350 precedence, FAIL-LOUD per #356.

    - inline profile wins.
    - a given user_id MUST resolve to a taste_identity, else raise TasteResolutionError (do NOT
      fall back to the env var — that would mask exactly the bug this guard exists for).
    - only when NO source is given (no inline, no user_id) do we consult VISUAL_QA_TASTE_JSON, and
      failing that return None — a DELIBERATE no-taste run (C treats lane alignment as unknown; no
      placeholder is ever seeded).
    """
    if inline:
        return inline

    if user_id:
        try:
            taste = _read_taste_identity(user_id)
        except Exception as e:  # DB/connection failure on a SPECIFIED profile is a hard error.
            raise TasteResolutionError(
                f"failed to read taste_identity for user_id={user_id!r}: {type(e).__name__}: {e}"
            ) from e
        if not taste:
            raise TasteResolutionError(
                f"user_id={user_id!r} has no taste_identity — a taste-bearing phase must not run "
                f"taste-less. Seed the profile (eura-profile-injection set_profile), or pass NO "
                f"user_id for a deliberate no-taste run."
            )
        return taste

    raw = os.getenv("VISUAL_QA_TASTE_JSON")
    if raw:
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.error("reasoner.taste: VISUAL_QA_TASTE_JSON is not valid JSON — ignoring.")

    return None
