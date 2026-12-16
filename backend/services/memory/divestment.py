"""Durable divestment — a garment he gave away stops coming back next session.

APPROVED BY MARCUS, board #9. The spec is `docs/design/EURA_DURABLE_DIVESTMENT_SPEC.md`
and this implements it WITH his three amendments, which are noted at each site.

THE GAP THIS CLOSES. The session fix (`5a72b85d`) flips a divested item to `not_owned`
for the rest of the conversation and nothing else. The next session starts from the
closet and the trousers come back. Recommending clothes he no longer owns three
sessions later is the ownership-truth failure the whole round exists to fix, and it is
the one place the session fix does not reach.

ONE SOURCE OF TRUTH, and CD asked this explicitly. `closet_items` has NO `status`
column — verified against the live schema, 37 columns, only `lifecycle_state`
(migration 007: ACTIVE | ARCHIVED | OFFBOARDING | REMOVED). CLAUDE.md's "status
active/no_longer_owned" is the ratified DESIGN vocabulary; `lifecycle_state` is how it
was built. There is nothing to reconcile and nothing new to add — a second ownership
field in a round about ownership truth would be its own defect.

WHY ARCHIVED AND NOT REMOVED. What someone chose to get rid of is a taste signal even
when the garment is gone: a man who has given away three slim-fit shirts has told us
something no preference field records. The row stays queryable and invisible to the
coaching loader, which reads `lifecycle_state='ACTIVE'`.

SESSION END, NOT MID-TURN. A divestment stated and corrected two turns later must not
already have been written.
"""

from __future__ import annotations

import logging

from controller.item_state import (
    _SHOPPING_FRAME_RE,
    NOT_OWNED,
    OWNED,
    _family_of,
    _phrase_key,
    folding_keys,
    is_divestment,
)

logger = logging.getLogger(__name__)

#: Confidence a row is restored at when he says he owns something we archived.
#:
#: MARCUS AMENDMENT 2. Reversal is mandatory and lands REDUCED, because one of the two
#: claims was wrong and we do not know which. Restoring at full confidence would treat
#: the second statement as strictly better evidence than the first, and it is not.
REACQUIRED_CONFIDENCE = 0.6


def _unambiguous(states: dict, key: str) -> bool:
    """Is `key` the ONLY thing he could have meant?

    MARCUS AMENDMENT 1, and it REPLACES the spec's confidence threshold. The bar is
    not how sure we are that he said it — it is whether the reference resolves to one
    garment. "If he owns two blazers and says he gave away a blazer, do not guess
    which one."

    A same-family sibling is the disqualifier: `navy:wool:blazer` and
    `grey::blazer` share the family `blazer`, so a divestment landing on either is a
    guess. Note this is family-level on purpose — colour is what people use to tell
    two of the same garment apart, and if they named the colour the extractor gives
    us the specific row anyway.
    """
    family = _family_of(key)
    if not family:
        return False
    siblings = [k for k in states if _family_of(k) == family]
    return len(siblings) == 1


def divestments_to_archive(states: dict) -> list[str]:
    """Item names whose durable row should be archived. Never raises.

    A row qualifies when the SESSION concluded he no longer owns it and the reference
    was unambiguous. There is deliberately no confidence bar — see `_unambiguous`.

    THE ASYMMETRY MARCUS RULED ON, recorded because it is the reasoning that sets the
    bar: a wrong remove is silent but low-cost (she does not mention the trousers, he
    does not notice, and the moment he says he owns them reversal brings them back). A
    wrong keep is louder but also self-correcting — she says "your navy blazer", he
    says "I don't have one", one turn. The real safety net is reversal, not a
    threshold.
    """
    out: list[str] = []
    try:
        for key, st in (states or {}).items():
            if getattr(st, "ownership", None) != NOT_OWNED:
                continue
            # Only a row the session actually turned over. A garment he never owned
            # ("I don't own derbies") has no durable row to archive.
            if getattr(st, "raised_by", "") not in ("user", "closet"):
                continue
            # Round 2 (L10) — A STATED NEED IS NOT A DIVESTMENT. "find me a white oxford" is
            # `not_owned` + `shopping_interest` (or, on the regex path, a shopping-frame clause),
            # and it qualified here as "he no longer owns his white oxford" — the durable fold
            # then matched it onto the ACTIVE "white oxford shirt" he owns. Declined unless the
            # row also carries divestment evidence ("gave it away, find me a new one").
            _evidence = getattr(st, "evidence", "") or ""
            _needed = bool(getattr(st, "shopping_interest", False)) or bool(_SHOPPING_FRAME_RE.search(_evidence))
            if _needed and not is_divestment(_evidence):
                logger.info("[DIVEST] a stated need, not a divestment: %s", getattr(st, "name", key))
                continue
            if not _unambiguous(states, key):
                logger.info("[DIVEST] ambiguous reference, not archiving: %s", getattr(st, "name", key))
                continue
            name = getattr(st, "name", "")
            if name:
                out.append(name)
    except Exception as e:  # pragma: no cover - defensive; must never break session end
        logger.warning("[DIVEST] scan failed (non-fatal): %s", e)
    return out


def reacquisitions(states: dict) -> list[str]:
    """Item names to restore to ACTIVE. Never raises.

    MARCUS AMENDMENT 2. An explicit later ownership statement naming the same garment
    un-archives it.

    SILENCE IS NOT REACQUISITION, and that is the load-bearing half. Eura proposing
    the item and the user not objecting does NOT count — this requires `raised_by ==
    "user"`, i.e. he said it. Without that clause, every archived garment she happened
    to mention would quietly restore itself and the feature would do nothing.
    """
    out: list[str] = []
    try:
        for st in (states or {}).values():
            if getattr(st, "ownership", None) != OWNED:
                continue
            if getattr(st, "raised_by", "") != "user":
                continue
            name = getattr(st, "name", "")
            if name:
                out.append(name)
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("[DIVEST] reacquisition scan failed (non-fatal): %s", e)
    return out


def _rows_matching(by_key: dict[str, list], name: str) -> list:
    """Row ids whose garment resolves to the SAME canonical key as `name`.

    MATCHED BY KEY, NOT BY NAME, and CD's two-session probe is why.

    The first version matched `LOWER(name) = LOWER(%s)`, and the durable archive
    silently did half its job. The seeded closet held "olive utility vest"; when the
    user said "i sold the olive vest on grailed", the HEARD-ITEM WRITER minted a
    SECOND `closet_items` row named "olive vest" — a new owned garment created by the
    sentence saying he no longer owns it. The exact-name UPDATE archived the seeded
    row and left the new one ACTIVE, so the vest came back next session at 0.9,
    natural tier, speakable as owned.

    `item_state` canonicalises keys and `closet_items` does not, so two rows for one
    garment is a shape the durable layer can hold and the session layer cannot. Until
    that is reconciled upstream, the archive has to be the thing that tolerates it.

    This is also the "name drift across the boundary" in the probe: nothing
    re-normalised the row. There were two rows, and session 2 loaded both.
    """
    key = _phrase_key(name)
    if not key:
        return []
    matched = folding_keys(list(by_key), key, inclusive=True)
    if not matched:
        return []
    # MARCUS'S MATCH-UNAMBIGUITY RULING, ENFORCED HERE TOO. More than one DISTINCT
    # garment folding to the reference means the reference does not pick one, and the
    # rule is do not guess. Several rows under ONE key are the duplicate case and are
    # all archived — that is one garment recorded twice, not two garments.
    if len(matched) > 1 and not _all_one_garment(set(matched)):
        logger.info("[DIVEST] %r folds to %d distinct garments, archiving none", name, len(matched))
        return []
    return [item_id for k in matched for item_id in by_key[k]]


def _load_rows(cursor, user_id: str, state: str) -> dict[str, list]:
    """Every row in `state`, indexed by canonical garment key.

    LOADED ONCE PER LIFECYCLE STATE, not once per garment. This SELECT used to sit
    inside `_rows_matching`, so a session divesting three garments scanned the user's
    whole closet three times — and the dev DB is ~325ms RTT with a pool that
    serialises. The query does not depend on the garment, so it does not belong in
    the loop.
    """
    cursor.execute(
        "SELECT item_id, name FROM closet_items WHERE user_id = %s AND lifecycle_state = %s",
        (user_id, state),
    )
    by_key: dict[str, list] = {}
    for row in cursor.fetchall():
        row_key = _phrase_key(row.get("name") or "")
        if row_key:
            by_key.setdefault(row_key, []).append(row["item_id"])
    return by_key


def _specificity(key: str) -> int:
    """How many of `colour:subtype:family` a key actually fills."""
    return sum(1 for part in key.split(":") if part)


def _all_one_garment(keys: set) -> bool:
    """Do these keys form a single specificity CHAIN — one garment spelled at
    different levels of detail — rather than sibling garments?

    "navy::vest" and "::vest" are one vest written twice. "navy::vest" and
    "olive::vest" are two vests, and `folding_keys` already refuses those, so what
    reaches here is a chain unless something new is added to the fold rule.
    """
    return len({_specificity(k) for k in keys}) == len(keys)


def apply_divestments(db, user_id: str, states: dict) -> dict:
    """Write this session's ownership conclusions to the durable closet.

    Returns a summary for the log. Never raises: this runs inside the session-end
    sweep, which is best-effort by construction, and a memory write must never be the
    reason a session fails to close.
    """
    archived, restored = [], []
    try:
        gone = divestments_to_archive(states)
        back = reacquisitions(states)
        if not gone and not back:
            return {"archived": 0, "restored": 0}
        with db.get_connection() as conn:
            cursor = conn.cursor()
            active = _load_rows(cursor, user_id, "ACTIVE") if gone else {}
            archived_rows = _load_rows(cursor, user_id, "ARCHIVED") if back else {}
            for name in gone:
                for row_id in _rows_matching(active, name):
                    cursor.execute(
                        "UPDATE closet_items SET lifecycle_state = 'ARCHIVED' WHERE item_id = %s",
                        (row_id,),
                    )
                    archived.append(name)
            for name in back:
                for row_id in _rows_matching(archived_rows, name):
                    cursor.execute(
                        "UPDATE closet_items SET lifecycle_state = 'ACTIVE', confidence = %s WHERE item_id = %s",
                        (REACQUIRED_CONFIDENCE, row_id),
                    )
                    restored.append(name)
        # LOGGED BOTH WAYS on purpose. A row that archives and un-archives repeatedly
        # is a matcher bug reporting itself, and this is the only place that would
        # ever be visible.
        if archived:
            logger.info("[DIVEST] archived %d item(s): %s", len(archived), archived)
        if restored:
            logger.info("[DIVEST] restored %d item(s) at reduced confidence: %s", len(restored), restored)
    except Exception as e:  # pragma: no cover - defensive
        # THE TRANSACTION ROLLED BACK, SO NOTHING WAS WRITTEN. These lists were
        # appended to inside the `with`, and reporting them here would claim writes
        # that no longer exist — a log that lies in the one channel anyone would use
        # to audit a durable change.
        logger.warning(
            "[DIVEST] durable write failed and rolled back (non-fatal): %s | discarded %d archive(s), %d restore(s)",
            e,
            len(archived),
            len(restored),
        )
        return {"archived": 0, "restored": 0, "rolled_back": True}
    return {"archived": len(archived), "restored": len(restored)}
