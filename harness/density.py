"""F8 — the density cap, per response class, and the one place that knows which is which.

THE DEFECT THIS EXISTS TO CLOSE. `coach_scorecard` computed one p90 over every spoken line
against 30, and its comment asserted that the spoken lines are "exactly the population the cap
applies to". They are not. The prompt sets THREE caps, not one:

    coaching 30 · knowledge 40 · greeting/small talk 20

(`prompts/eura_coaching_system.py`, the HARD LIMITS block and the exceeds-word-limits line.)

Phase C's 63 spoken turns include 21 `direct_question` and 13 `closure`. Pooled against 30, a
legitimate 38-word knowledge answer counts as a breach — so a pooled `p90 <= 30` gate is
unreachable for a reason that is not a defect. Unreachable gates get relaxed at report time,
which is the failure the split ruling exists to prevent, reintroduced by the aggregation.

ONE TABLE, TWO READERS. `coach_scorecard` and `phase_c_data` both need the class of a turn and
both mirrored `COACHING_WORD_CAP` separately. A second copy of a policy table drifts the way a
second copy of a classifier does, so the table lives here and both import it.

AN UNCLASSIFIED TURN IS COACHING. That is the STRICTEST cap, chosen deliberately: a missing or
unrecognised intent must not silently relax the gate. The failure mode of the other default —
an unknown intent quietly earning 40 words — is a cap that stops applying to exactly the turns
nobody has reasoned about.

Pure. No backend imports, duck-typed over turn objects and turn dicts alike, never raises.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "CAPS",
    "cap_for",
    "density_class",
    "hard_cap_rows",
    "word_counts_by_class",
]

#: The three caps, verbatim from the prompt's HARD LIMITS block.
CAPS: dict[str, int] = {
    "coaching": 30,
    "knowledge": 40,
    "greeting": 20,
    # COMMERCE (board #74 ruling 2, 2026-08-30). Marcus reversed his own board-70 ruling here,
    # and the reversal is worth recording because the reason changed underneath it.
    #
    # #70 said the cap is not wrong, the channel was missing -- meaning the 84-word shopping
    # turn narrates five products because voice is the only surface. The channel was NOT
    # missing: `hume.py:1136` has pushed every shop turn's picks to the phone via
    # `push_shop_products` since before this round, before the words stream. So the question
    # #70 deferred is the actual question, and the answer is that two products with reasons and
    # a choice question is a legitimate voice turn when the card strip is on screen.
    #
    # THE SPLIT ALREADY DOES REAL WORK ONE CLASS UP. Phase D showed a pooled p90 would have
    # failed the knowledge class for being knowledge -- a "why" answer is longer than a read and
    # that is correct, not a breach. This is the same argument one class down.
    #
    # Condition 13 is measured against COACHING turns and shop turns are no longer among them.
    # Commerce is reported separately with its own denominator (R5), so the trade is visible
    # rather than absorbed.
    #
    # 50, AND PROVISIONAL IN A WAY 30 AND 40 ARE NOT. Marcus ruled 50 on board #80. It was
    # chosen because it carries four of the five observed runs -- so it is FITTED TO FIVE DATA
    # POINTS FROM ONE WAVE, and a reader should not treat it as load-bearing the way the
    # coaching cap is. Re-derive it on a larger n before anything depends on it.
    #
    # THE CAP DOES NOT ADDRESS THE ACTUAL FINDING. Commerce p90 ran 42, 47, 48, 52, 59 across
    # five runs of the same intent. A 17-word spread is a CONSISTENCY problem, not a length
    # one, and no cap fixes it. Open into Phase F.
    #
    # D2 (Phase F, W3.3) — RE-DERIVE OR RESTATE, and it is RESTATED. The plan asks for a
    # re-derivation on >=20 commerce turns or an explicit statement that 50 remains provisional.
    # The Phase E wave carried FOUR commerce turns and the Phase F waves have added a handful;
    # there is no n=20 to re-derive on without firing a wave whose only purpose is this number,
    # which is not worth a wave.
    #
    # So: 50 STANDS, STILL PROVISIONAL, STILL FITTED TO FIVE POINTS FROM ONE WAVE, and it has
    # now been carried through two rounds on that basis. Nothing in Phase F depends on it: it is
    # reported with its denominator and no condition gates on it.
    #
    # AND THE SPREAD IS THE FINDING, RESTATED CORRECTLY. Measured on the four commerce turns of
    # the wave-3 box run it is 27 words, not 17, and 23 within `shop_cam_cheaper` alone --
    # corrected at board #86 rather than repeated. Phase F went further: the real inconsistency
    # is the PRODUCT SET, not the caption. Identical photo and query one run apart returned five
    # Broncos hoodies in one run and slogan tees, hiking shoes and slide sandals in the other.
    # A word cap says nothing about that, which is why A7 gates the category instead.
    "commerce": 50,
}

#: Intents whose answer is knowledge rather than a read of what he is wearing. These are the
#: turns the 40-word cap was written for — a "why" answer, a fabric answer, an occasion answer.
_KNOWLEDGE_INTENTS: frozenset[str] = frozenset(
    {
        "fashion_question",
        "accessory_question",
        "scent_question",
        "grooming_question",
        "celebrity_style",
        "venue_dress_code",
        "weather_check",
    }
)

#: Greeting and small talk. Deliberately narrow: `general_chat` is NOT here, because it carries
#: substantive turns and giving it the 20-word cap would breach on ordinary coaching.
_GREETING_INTENTS: frozenset[str] = frozenset({"small_talk"})

#: The turn is a product recommendation. ONLY `shop_for_item`: a follow-up about a pick she
#: already returned classifies as fashion_question and is correctly knowledge-capped, and
#: widening this to "any turn near a shop turn" would quietly relax the cap on ordinary
#: coaching that happens to follow one.
_COMMERCE_INTENTS: frozenset[str] = frozenset({"shop_for_item"})


def density_class(intent: Any) -> str:
    """Which cap applies to a turn with this intent. Unknown or missing -> coaching."""
    key = str(intent or "").strip().lower()
    if key in _GREETING_INTENTS:
        return "greeting"
    if key in _COMMERCE_INTENTS:
        return "commerce"
    if key in _KNOWLEDGE_INTENTS:
        return "knowledge"
    return "coaching"


def cap_for(intent: Any) -> int:
    return CAPS[density_class(intent)]


def _spoken(turn: Any) -> str:
    """The line, from a CoachTurn or from a turn dict. Duck-typed, same as `grounding`."""
    if isinstance(turn, dict):
        return str(turn.get("eura") or "")
    return str(getattr(turn, "eura", "") or "")


def _intent(turn: Any) -> str:
    if isinstance(turn, dict):
        return str(turn.get("intent") or "")
    return str(getattr(turn, "intent", "") or "")


def word_counts_by_class(turns: Any) -> dict[str, list[int]]:
    """Spoken word counts bucketed by density class. Empty lines are not turns."""
    buckets: dict[str, list[int]] = {name: [] for name in CAPS}
    for turn in turns or []:
        line = _spoken(turn)
        if not line.strip():
            continue
        buckets[density_class(_intent(turn))].append(len(line.split()))
    return buckets


def _p90(values: list[int]) -> int | None:
    """Nearest rank, no interpolation — a fractional word count is not a thing, and the reader
    is comparing against an integer cap. Same convention as the pooled statistic it replaces."""
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, int(round(0.90 * (len(s) - 1))))]


def hard_cap_rows(turns: Any) -> dict[str, dict[str, Any]]:
    """One row per class, each with its own p90 and its own verdict.

    THE VERDICT IS p90 ALONE (Marcus, 2026-08-28). `over_cap_turns` ships in the row as a
    reported number with NO verdict attached, so the tail stays visible without the count
    silently becoming a second gate. A class with no turns reports `NOT MEASURED` rather than
    PASS — a cap nothing was measured against has not held, it has not been tested, and this
    round has already booked one zero from a dark gate as a result.
    """
    rows: dict[str, dict[str, Any]] = {}
    for name, counts in word_counts_by_class(turns).items():
        cap = CAPS[name]
        p90 = _p90(counts)
        rows[name] = {
            "cap": cap,
            "turns_measured": len(counts),
            # Reported, never a verdict. See the docstring.
            "over_cap_turns": sum(1 for n in counts if n > cap),
            "p90": p90,
            "verdict": "NOT MEASURED"
            if p90 is None
            else ("PASS" if p90 <= cap else "BREACH"),
        }
    return rows
