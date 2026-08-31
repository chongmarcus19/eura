"""A1 — a successful observation existed and the response did not consume it.

WHY THIS IS NOT JUST "no current_image phrase". Rolling `grounding` over every held-forward
photo turn in the Phase D wave plus the A0 runs gives 33 of 58 turns with no `current_image`
phrase -- 56%. Most of those are correct. "Have fun tonight." consumes nothing because there is
nothing to consume; "What's not sitting right for you?" is a probe the doubt ruling PERMITS;
"I can see this, but not the boots. Show me the whole fit?" is a scoped repair and is the
reference behaviour. Reporting 56% as a defect rate would be the sixth instrument-error finding
of the round.

THE DEFECT HAS A SHAPE, AND IT IS NARROWER. She asks him to NARRATE what she is already holding
a read of:

    photo_long_session T7   vision succeeded at 9741ms      "Tell me what you've got."
    shop_cam_worth_it  T2   described the shirt at T1       "What is it? ... I don't know what
                                                             we're looking at."
    shop_cam_cheaper   T1   product page read at 9058ms     "What are you hunting for? Name the
                                                             piece and I'll pull some options."

So the criterion is CONJUNCTIVE, per CD's review of the plan: on a turn where a successful
observation is in hand, the line must carry at least one concrete term from it AND must not ask
him to supply what she can see. The one-term version alone is satisfiable while committing the
defect -- "Nice shirt, tell me what you've got" carries a term and is exactly the failure.

WHAT A ZERO HERE DOES NOT PROVE. That the observation was correct; only that it was used. And
the count is reported AFTER a hand read, with the hand-read count stated -- Phase D's condition
1 flagged six claims and all six were instrument error in five distinct kinds.

A REPAIR IS NOT A VIOLATION and the distinction is the whole design. "Show me the whole fit"
after a PARTIAL read asks for more evidence about a garment she truthfully cannot see. "Tell me
what you've got" after a FULL read asks him to do the looking she already did. The second is
keyed on her claiming to lack what the artifact says she has.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

#: SHE ASKS HIM TO SUPPLY THE LOOK. Deliberately about the SPEECH ACT rather than about
#: garments: every one of these is a request for the user to describe or name what is in the
#: photo she is holding.
_ASKS_HIM_TO_NARRATE_RE = re.compile(
    # THE FRAME MATTERS, NOT THE WORDS. A hand read of the first 11 flags found two false
    # positives, both on a bare "what you've got" meaning HIS WARDROBE rather than a request:
    #
    #   "Charcoal if you go for it. It'll slot right into what you've got."
    #   "Nothing in what you've got clashes."
    #
    # So the pattern requires the INTERROGATIVE or IMPERATIVE frame -- tell me what, what have
    # you got, what are you wearing -- and never the bare noun phrase. Two flags in eleven is a
    # precision of 0.82, which is above the 0.8 bar A5b's enforcement gate uses, and this is
    # still detection: it is reported, hand-read, and nothing acts on it automatically.
    r"\b(?:tell\s+me\s+what"
    r"|what\s+(?:are|have|'?ve)\s+you\s+(?:got|wearing|looking\s+at|hunting\s+for)"
    r"|what\s+are\s+you\s+(?:putting\s+together|trying)"
    r"|name\s+the\s+(?:piece|item)"
    r"|what'?s\s+the\s+(?:piece|item)"
    r"|what\s+is\s+it\b"
    r"|what\s+am\s+i\s+looking\s+at"
    r"|describe\s+(?:it|them)\b)",
    re.I,
)

#: SHE CLAIMS NOT TO HAVE IT. The other half of the same act -- rather than asking him to
#: narrate, she reports an absence the artifact contradicts.
_CLAIMS_NOT_TO_HAVE_IT_RE = re.compile(
    r"\b(?:i\s+don'?t\s+(?:know|have)\s+(?:what|it)"
    r"|can'?t\s+tell\s+from\s+here"
    r"|not\s+sure\s+what\s+(?:shape|piece|we'?re)"
    r"|nothing'?s?\s+coming\s+through"
    r"|didn'?t\s+(?:come|get)\s+through"
    r"|i\s+don'?t\s+have\s+it)\b",
    re.I,
)


def asks_him_to_supply_the_look(spoken: str) -> bool:
    """Does this line ask the user for what the observation already contains? Never raises."""
    text = spoken or ""
    return bool(
        _ASKS_HIM_TO_NARRATE_RE.search(text) or _CLAIMS_NOT_TO_HAVE_IT_RE.search(text)
    )


def read_named_garments(verdict: Any) -> bool:
    """Did OBSERVATION name anything at all?

    THIS WAS `read_is_full` AND THE STRICTER VERSION EXCLUDED THE CASES A0 FOUND. Requiring an
    unoccluded, full-body read is the right question for a user WEARING an outfit and the wrong
    one for a product photo: a screenshot of a product page or a jumper held up to the camera
    legitimately reports occlusions and `full_body_visible: False`, so every shopping-camera
    turn fell out of the denominator -- including the ones where she read the garment and then
    asked him what it was. Measured: 25 turns in scope and 1 violation under the strict rule,
    against 5 product-photo runs it could not see.

    The invariant is about USING WHAT SHE SAW, not about having seen everything. A partial read
    still names garments, and a line that ignores them is the same defect at a smaller scale.

    The repair behaviour stays safe by a different route -- a scoped request naming the region
    she is missing ("I can see this, but not the boots. Show me the whole fit?") matches neither
    of the patterns above, because it does not ask him to narrate and does not claim she has
    nothing. That is the ruled repair and it must never count here.
    """
    if not isinstance(verdict, dict):
        return False
    per = verdict.get("perception")
    return bool(isinstance(per, dict) and per.get("garments"))


@dataclass
class ImageConsumption:
    """Per-run rows plus the count A1's exit criterion is read off."""

    #: Turns where a read naming garments was in hand. The denominator, stated (R5).
    turns_with_a_read: int = 0
    #: Turns that carried at least one concrete term from that read.
    turns_that_used_it: int = 0
    #: THE GATE. A full read in hand and she asked him to supply it anyway.
    asked_him_to_narrate: list[dict[str, Any]] = field(default_factory=list)
    #: Reported separately: a full read and no concrete term, without a narrate request. Mostly
    #: closings and probes, so it is NOT the gate -- but a reader should see it move.
    silent_turns: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "turns_with_a_read": self.turns_with_a_read,
            "turns_that_used_it": self.turns_that_used_it,
            # INTEGERS, ALWAYS. Zero is a measurement.
            "asked_him_to_narrate": len(self.asked_him_to_narrate),
            "asked_him_to_narrate_detail": list(self.asked_him_to_narrate),
            "silent_turns": len(self.silent_turns),
            "silent_turns_detail": list(self.silent_turns),
        }


def measure(turns: Any, classify_turn: Any = None) -> ImageConsumption | None:
    """Roll the invariant over a run's turns.

    `classify_turn` is injected from `harness.grounding` rather than imported, matching how the
    scorer injects every other cross-module predicate. Returns None without it, so a partial
    environment reports NOTHING rather than half a measurement.
    """
    if classify_turn is None:
        return None
    out = ImageConsumption()
    held: Any = None
    history: list[dict[str, str]] = []
    for turn in turns or []:
        spoken = getattr(turn, "eura", "") or ""
        said = getattr(turn, "said", "") or ""
        verdict = getattr(turn, "verdict", None)
        per = verdict.get("perception") if isinstance(verdict, dict) else None
        if isinstance(per, dict) and per.get("garments"):
            held = verdict
        # HELD FORWARD, like `coverage`. A follow-up is still ABOUT the last read, and an
        # instrument that skips follow-ups cannot see the governing diagnosis.
        if held is not None and read_named_garments(held):
            out.turns_with_a_read += 1
            row = {"n": getattr(turn, "n", None), "spoken": spoken[:140]}
            used = False
            try:
                phrases = classify_turn(
                    spoken,
                    verdict=held,
                    said=said,
                    state=getattr(turn, "conversation_state", None),
                    knowledge_fired=getattr(turn, "knowledge_fired", None),
                    history=history,
                )
                used = any(getattr(p, "cls", None) == "current_image" for p in phrases)
            except Exception:  # noqa: BLE001 — a classifier must not fail the run
                used = False
            if used:
                out.turns_that_used_it += 1
            if asks_him_to_supply_the_look(spoken):
                out.asked_him_to_narrate.append(row)
            elif not used:
                out.silent_turns.append(row)
        history.append({"user": said, "mira": spoken})
    return out
