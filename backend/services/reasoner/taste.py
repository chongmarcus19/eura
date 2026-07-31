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
            from services.storage.closet_db import ClosetDatabase

            taste = ClosetDatabase().get_taste_identity(user_id)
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
