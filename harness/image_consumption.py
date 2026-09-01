"""A1 — a successful observation existed and the response did not consume it.

REBUILT FROM A RULE 2026-08-31 (Phase F, W0.1). MEASURED, on the 36 wave-3 box runs, same
artifacts, same denominator of 144 turns with a read:

    two phrase lists (shipped Phase E)   2 flags   -- missed 3 of 5 known instances
    the rule below                       5 flags   -- all five, and nothing else

The five are `photo_long_session` T7 ("Let's hear it."), `photo_flat_garment` T1,
`shop_cam_does_it_fit_in` T2 and T4, and `shop_cam_whose_is_it` T1. Hand-read: 5 of 5 are real
defects; population read, all 36 box transcripts (R7).

THE FIRST DRAFT OF THE REBUILT RULE FLAGGED TEN, and the five extras are why three carve-outs
below exist rather than being obvious in advance -- a refinement question about a garment she
already named, a request scoped to a region OBSERVATION reported occluded, and a general
conversational turn that had merely inherited a held-forward read. Each is fixed by reading
something the first draft ignored: the named garments, `framing.occluded`, and the USER's turn.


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

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ImageConsumption:
    """Per-run rows plus the count A1's exit criterion is read off."""

    #: Turns where a read naming garments was in hand. The denominator, stated (R5).
    turns_with_a_read: int = 0
    #: CONDITION 1's DENOMINATOR IS EVERY SPOKEN TURN, NOT EVERY READ TURN (CD, board #119).
    #:
    #: Three rounds running, the sensory condition was scoped so the live instances fell outside
    #: it -- denial only, then read turns only, then read turns only again. The closing wave's
    #: three worst instances are on TEXT-ONLY runs with no frame anywhere: "what you've got on
    #: camera already works for Friday". A rate over `turns_with_a_read` cannot see them, because
    #: the turns are not in its denominator at all.
    #:
    #: Both are kept. A denial needs a read to contradict, so `false_sensory` is honestly a rate
    #: over read turns; an affirmation of sight is checkable on any turn, and that is the one the
    #: condition is now reported on.
    spoken_turns: int = 0
    #: Turns that carried at least one concrete term from that read.
    turns_that_used_it: int = 0
    #: THE GATE. A full read in hand and she asked him to supply it anyway.
    asked_him_to_narrate: list[dict[str, Any]] = field(default_factory=list)
    #: Reported separately: a full read and no concrete term, without a narrate request. Mostly
    #: closings and probes, so it is NOT the gate -- but a reader should see it move.
    silent_turns: list[dict[str, Any]] = field(default_factory=list)
    #: F1 (Phase G, W0.2) -- ITS OWN CLASS, NOT ANOTHER `asked_him_to_narrate`.
    #:
    #: The round report counted "camera's on but I'm not seeing what you're holding up" as a
    #: narrate request. It is one, and it is materially worse than one: a narrate request asks the
    #: user to do work she could have done, and this ASSERTS A SENSORY FAILURE THAT DID NOT HAPPEN.
    #: A user told the camera is not coming through retakes the photo or concludes the app is
    #: broken. Folding it into the narrate count is why the wave reported three of these and the
    #: true count is eight.
    false_sensory_claims: list[dict[str, Any]] = field(default_factory=list)
    #: THE OTHER DIRECTION (Phase G, post-closing-wave). She claims sight she does NOT have — the
    #: closing wave's failures were all this shape and the denial detector above could not see one
    #: of them. Condition 1 is a two-direction condition and this is the second direction.
    false_affirmation_claims: list[dict[str, Any]] = field(default_factory=list)
    #: A4's sibling class, carried apart because one sentence can be both and a turn is counted
    #: once PER KIND rather than once overall.
    implementation_vocabulary: list[dict[str, Any]] = field(default_factory=list)
    #: R9 -- a field that only ever reports a count is a field that cannot report a constant. The
    #: distinct clause texts behind the counts above, so a reader can see whether eight flags are
    #: eight defects or one string eight times.
    distinct_false_sensory_clauses: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "turns_with_a_read": self.turns_with_a_read,
            "spoken_turns": self.spoken_turns,
            "turns_that_used_it": self.turns_that_used_it,
            # INTEGERS, ALWAYS. Zero is a measurement.
            "asked_him_to_narrate": len(self.asked_him_to_narrate),
            "asked_him_to_narrate_detail": list(self.asked_him_to_narrate),
            "silent_turns": len(self.silent_turns),
            "silent_turns_detail": list(self.silent_turns),
            "false_sensory_claims": len(self.false_sensory_claims),
            "false_sensory_claims_detail": list(self.false_sensory_claims),
            "false_affirmation_claims": len(self.false_affirmation_claims),
            "false_affirmation_claims_detail": list(self.false_affirmation_claims),
            # CONDITION 1 IS THE SUM. Reporting only one direction is what let the closing wave
            # read clean on a condition it failed.
            "image_untruths": len(self.false_sensory_claims)
            + len(self.false_affirmation_claims),
            "implementation_vocabulary": len(self.implementation_vocabulary),
            "implementation_vocabulary_detail": list(self.implementation_vocabulary),
            "distinct_false_sensory_clauses": self.distinct_false_sensory_clauses,
        }


def measure(
    turns: Any,
    classify_turn: Any = None,
    asks_him_to_supply_the_look: Any = None,
    read_named_garments: Any = None,
    false_sensory_claims: Any = None,
    false_affirmation_claims: Any = None,
    extract_garments: Any = None,
    canonical_garment: Any = None,
) -> ImageConsumption | None:
    """Roll the invariant over a run's turns.

    EVERY predicate is injected -- `classify_turn` from `harness.grounding`, and the A2 rule
    itself from `controller.observation_use`, which is the same function the prod gate enforces.
    One implementation, two callers, so a clean rate here cannot coexist with a gate that has
    stopped catching the thing. Returns None without them, so a partial environment reports
    NOTHING rather than half a measurement.
    """
    if (
        classify_turn is None
        or asks_him_to_supply_the_look is None
        or read_named_garments is None
    ):
        # NO RULE, NO MEASUREMENT. The rule now lives in `controller.observation_use`, shared
        # with the prod gate, and is injected for the reason R4 exists: `coach_drive` runs from
        # the repo root where `controller` is not importable, and an import that can fail must
        # fail somewhere that can say so.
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

        # THE OTHER DIRECTION, AND IT RUNS ON EVERY SPOKEN TURN — NOT ONLY TURNS WITH A READ.
        #
        # The first wiring put this inside the `held is not None` branch below, and the sharpest
        # instance in the wave went silent: `5a107985` asserts "Yeah, I can see you" TWICE on a
        # black frame with no reasoner timings at all. NO READ MEANS NO HELD VERDICT, so the turn
        # was never processed and the instrument reported zero on the one run where a claim of
        # sight is provably false. A gate that skips the turns with no evidence cannot measure
        # claims about evidence.
        if spoken.strip():
            out.spoken_turns += 1
        if false_affirmation_claims is not None and spoken.strip():
            try:
                for claim in (
                    false_affirmation_claims(
                        spoken,
                        held,
                        extract_garments=extract_garments,
                        head_of=canonical_garment,
                        said=said,
                    )
                    or []
                ):
                    out.false_affirmation_claims.append(
                        {
                            "n": getattr(turn, "n", None),
                            "spoken": spoken[:140],
                            "clause": getattr(claim, "clause", "")[:140],
                        }
                    )
            except Exception:  # noqa: BLE001 — a detector must not fail the run
                pass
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
            # F1 -- CHECKED BEFORE THE NARRATE GATE AND REPORTED SEPARATELY FROM IT. A turn can
            # be both (she denies the read AND asks him to supply it, which is `50a66e18` T1
            # exactly), so this does not `elif` off the narrate branch: folding the two is the
            # thing the round report did and it is why the count was wrong.
            if false_sensory_claims is not None:
                try:
                    for claim in false_sensory_claims(spoken, held) or []:
                        kind = getattr(claim, "kind", "")
                        clause = getattr(claim, "clause", "")
                        hit = dict(row, clause=clause[:140])
                        if kind == "false_sensory":
                            out.false_sensory_claims.append(hit)
                        elif kind == "implementation_vocabulary":
                            out.implementation_vocabulary.append(hit)
                except Exception:  # noqa: BLE001 -- a detector must not fail the run
                    pass
            if asks_him_to_supply_the_look(
                spoken,
                held,
                said=said,
                turn_has_own_verdict=isinstance(per, dict)
                and bool(per.get("garments")),
            ):
                out.asked_him_to_narrate.append(row)
            elif not used:
                out.silent_turns.append(row)
        history.append({"user": said, "mira": spoken})
    out.distinct_false_sensory_clauses = len(
        {r.get("clause") for r in out.false_sensory_claims}
    )
    return out
