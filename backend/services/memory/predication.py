"""T1 (2026-08-25) — the durable predication axes, written at session end.

WHY THIS EXISTS. `item_state` gained six axes so that seven distinct things about a
garment stop collapsing onto ownership and stance. Five of them are facts about the
GARMENT rather than about tonight, and a fact about the garment that dies with the
session is a database column pretending to be memory:

    session 1  "make sure the overshirt isn't too boxy"
    session 10 "is the overshirt boxy on you?"

That is the moat leaking. A stylist who asks twice is not one.

WHAT IS AND IS NOT WRITTEN, and the line is the whole design. A fact about the GARMENT
is durable; a fact about THIS OCCASION is not. So `stance` and `rejection_scope` are
deliberately absent from this writer — declining the boots tonight is an occasion
request, and CLAUDE.md's rule is that a preference is never inferred from one.
`general_dislike` ("I don't wear loafers") is the durable half of the same split and IS
written. `shopping_interest` is about this session and is not.

MATCHING IS `divestment`'s, IMPORTED. `item_state` canonicalises keys and `closet_items`
does not, so one garment can be two rows down there — the exact defect CD's two-session
probe found, where the archive updated the seeded row and left the heard duplicate
ACTIVE. That question is answered in `_rows_matching`, including Marcus's
match-unambiguity ruling, and answering it a second time here is how the last three
rounds each produced a drifted copy of a rule. One implementation, two callers.

ADDITIVE, NEVER SUBTRACTIVE. An axis is written when this session learned something and
is left alone when it did not. A turn that merely mentions the overshirt must not clear
a fit concern raised three sessions ago — the same conservatism `item_extractor.merge`
applies within a session, applied across them.
"""

from __future__ import annotations

import logging

from controller.item_state import RAISED_BY_CLOSET

from .divestment import _load_rows, _rows_matching

logger = logging.getLogger(__name__)

#: The axes that survive a session, and the column each lands in. Free-text axes are
#: written only when non-empty; flags are written only when TRUE, because a False flag
#: is indistinguishable from "he did not mention it" and clearing one on that basis
#: would let silence retract something he said.
_TEXT_AXES = ("fit_concern", "condition_issue", "wants_variant")
_FLAG_AXES = ("wants_replacement", "general_dislike")

#: Column widths from migration 062. Trimmed here as well as at extraction because this
#: is the last point before the write, and a value that reaches the DB too long fails
#: the whole session-end sweep rather than one row.
_LIMITS = {"fit_concern": 32, "condition_issue": 32, "wants_variant": 64}

#: The only columns this writer may ever name. See the note at the UPDATE.
_WRITABLE_COLUMNS = frozenset(_TEXT_AXES) | frozenset(_FLAG_AXES)


def predications_to_write(states: dict) -> dict[str, dict]:
    """{garment name: {column: value}} for every row this session learned something about.

    Pure. Rows Eura merely PROPOSED are excluded: `raised_by == "eura"` means she put
    the garment on the table, and a property she inferred about a garment he never
    confirmed owning has no business in his closet. Seeded rows are included — he can
    tell us something new about a garment the closet already knows.
    """
    out: dict[str, dict] = {}
    for st in (states or {}).values():
        if getattr(st, "raised_by", "eura") not in ("user", RAISED_BY_CLOSET):
            continue
        fields: dict = {}
        for axis in _TEXT_AXES:
            value = getattr(st, axis, None)
            if isinstance(value, str) and value.strip():
                fields[axis] = value.strip()[: _LIMITS[axis]]
        for axis in _FLAG_AXES:
            if getattr(st, axis, False):
                fields[axis] = True
        if fields and getattr(st, "name", ""):
            out[st.name] = fields
    return out


def apply_predications(db, user_id: str, states: dict) -> dict:
    """Write this session's durable garment facts onto `closet_items`. Never raises.

    Best-effort like the rest of the session-end sweep: a memory write must never be
    why a session fails to close.
    """
    written = 0
    skipped = 0
    try:
        pending = predications_to_write(states)
        if not pending:
            return {"written": 0, "skipped": 0}
        with db.get_connection() as conn:
            cursor = conn.cursor()
            by_key = _load_rows(cursor, user_id, "ACTIVE")
            for name, fields in pending.items():
                item_ids = _rows_matching(by_key, name)
                if not item_ids:
                    # No ACTIVE row for this garment. Deliberately NOT created here:
                    # minting a closet row is the heard-item writer's job and it has its
                    # own rules about what counts as owning something. A property with
                    # no garment under it is dropped and counted.
                    skipped += 1
                    continue
                # COLUMN NAMES FROM A FIXED ALLOW-LIST, ASSERTED RATHER THAN ASSUMED.
                # CLAUDE.md forbids f-strings in SQL outright. The names here come from
                # `_TEXT_AXES` / `_FLAG_AXES` — module constants, never user input — but
                # "it happens to be safe" is the argument every injection post-mortem
                # starts with, so the set is checked at the call site and a stray key is
                # dropped rather than interpolated. Values stay parameterised.
                safe = {col: val for col, val in fields.items() if col in _WRITABLE_COLUMNS}
                if not safe:
                    continue
                assignments = ", ".join(f"{col} = %s" for col in safe)
                params = list(safe.values())
                for item_id in item_ids:
                    cursor.execute(
                        f"UPDATE closet_items SET {assignments} WHERE item_id = %s",
                        (*params, item_id),
                    )
                    written += 1
        if written or skipped:
            logger.info("[PREDICATION] wrote %d row(s), skipped %d unmatched", written, skipped)
    except Exception as e:
        logger.warning("[PREDICATION] session-end write failed (non-fatal): %s", e)
    return {"written": written, "skipped": skipped}
