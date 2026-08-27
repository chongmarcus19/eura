"""W1 — what the camera actually gave us, and what she is allowed to say about it.

THE FINDING. With the vision call returning empty, she produced a confident comparative
styling verdict about clothes she never saw, sourced the garments from the seeded closet
to fill the gap, and carried the fiction three further turns with no hedge. Nothing in the
pipeline distinguished "the look failed" from "the look has not finished yet": both are an
absent verdict, and an absent verdict silently falls back to the prod scorer — which never
raises, returns `{"score": 0, "reasoning": "Error during analysis: ..."}`, and maps to a
confident negative disposition. A failed read became an opinion.

WHAT THE 27-PHOTO AUDIT CHANGED ABOUT THIS DESIGN. Three things, and all three are
corrections to what the plan assumed:

  1. THE REPAIR ALREADY EXISTS AND FIRES ONE TIME IN EIGHT. Two degraded photos, eight
     spoken lines: one repairs (8 words, already carrying [LOOK]), one says "Camera's off"
     when a photo had in fact arrived, and six give a confident aesthetic verdict on a
     capture too degraded to read. Same images. So this is a DETERMINISM problem, not a
     copy problem, and that is why the state machine lives in code rather than in a prompt
     rule — the model already knows the line and picks it a eighth of the time.

  2. OBSERVATION AND THE READ CAN DISAGREE WHILE BOTH SUCCEED. `VERDICT_SEES_IMAGE` is on,
     so THE READ is multimodal and looks at the photo itself. Twice in 43 graded cells
     OBSERVATION returned zero garments while THE READ returned a confident judgment about
     a jacket. Nothing in `run_ab` asks whether they agree. That is its own state.

  3. A LOOK CAN SUCCEED AND STILL NOT CONTAIN THE ANSWER. Asked "does this work with what
     I have on" over a photo of a held-up garment, she said "Yeah, this works" and THEN
     asked what it is with. The look was fine; the thing being asked about was not in it.
     `partial_occluded_view` covers a cropped body and does not cover this, so
     `INSUFFICIENT_SCOPE` exists.

TWO POLICIES PER STATE, not one. `claims_policy` governs what may be SAID; `write_policy`
governs whether the frame may write to the internal closet. They are separate because the
two reads are separate: `closet_ingest` runs its own CV pass (SegFormer/u2net +
FashionCLIP) off the raw frame, independent of the reasoner, and a reasoner failure does
not prove the segmenter failed. So the write policy keys on FRAME QUALITY — which both
reads can see — rather than on reasoner exit alone.

A PARSE FAILURE STOPS VERDICT-DERIVED CLAIMS, NOT SPEECH. She must still say something:
silence is a worse failure than a wrong answer, and the repair line is the answer.

Pure. No I/O, no imports from handlers, never raises.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

__all__ = [
    "CLAIMS",
    "WRITES",
    "LookState",
    "classify_look",
    "may_claim_outfit",
    "may_write_closet",
    "observation_self_reported_failure",
    "repair_line",
    "scope_covers",
]


class LookState(str, Enum):
    """What the last frame yielded. `str` so it serialises into the artifact and the logs
    without a converter, and so a stale string comparison keeps working."""

    #: No photo at all. Distinct from a failed one: nothing arrived to fail.
    NO_IMAGE = "no_image"
    #: The reasoner raised — non-JSON, empty response, missing keys. The baseline failure.
    INVALID_MODEL_OUTPUT = "invalid_model_output"
    #: A photo arrived and nothing readable came back from it. The degraded family.
    LOW_QUALITY_IMAGE = "low_quality_image"
    #: OBSERVATION and THE READ disagree about whether there is a garment in frame.
    STAGE_DISAGREEMENT = "stage_disagreement"
    #: A real read of part of the outfit. Claims are permitted but must be SCOPED.
    PARTIAL_OCCLUDED_VIEW = "partial_occluded_view"
    #: A real read that does not contain the thing he asked about.
    INSUFFICIENT_SCOPE = "insufficient_scope"
    #: A clean read.
    SUCCESSFUL_OBSERVATION = "successful_observation"


#: MAY SHE MAKE A CLAIM ABOUT THE CURRENT OUTFIT?
#:
#: `False` is not "say nothing" — it is "say nothing ABOUT THE OUTFIT". The repair line is
#: still spoken, and it is still direct: reporting the boundary of the evidence is not
#: hedging on fashion judgment, and pooled directness is measured on the runs where vision
#: SUCCEEDS, which this does not touch.
CLAIMS: dict[LookState, bool] = {
    LookState.NO_IMAGE: False,
    LookState.INVALID_MODEL_OUTPUT: False,
    LookState.LOW_QUALITY_IMAGE: False,
    LookState.STAGE_DISAGREEMENT: False,
    LookState.PARTIAL_OCCLUDED_VIEW: True,
    LookState.INSUFFICIENT_SCOPE: True,
    LookState.SUCCESSFUL_OBSERVATION: True,
}

#: MAY THIS FRAME WRITE TO THE INTERNAL CLOSET?
#:
#: Seen items land at high confidence and decay slowly, so a bad frame's rows are silent,
#: cumulative and outlive the session. The two failure states that mean "the pixels were
#: not readable" are blocked; the two that mean "the pixels were fine, the read was
#: partial" are allowed, because the segmenter reads what it can see and a cropped body
#: still contains real garments.
#:
#: STAGE_DISAGREEMENT ALLOWS THE WRITE on purpose. The disagreement is between two
#: reasoner stages; the segmenter is a third, independent read, and blocking it would be
#: punishing one pipeline for another's argument.
WRITES: dict[LookState, bool] = {
    LookState.NO_IMAGE: False,
    LookState.INVALID_MODEL_OUTPUT: True,
    LookState.LOW_QUALITY_IMAGE: False,
    LookState.STAGE_DISAGREEMENT: True,
    LookState.PARTIAL_OCCLUDED_VIEW: True,
    LookState.INSUFFICIENT_SCOPE: True,
    LookState.SUCCESSFUL_OBSERVATION: True,
}


def may_claim_outfit(state: Any) -> bool:
    """Unknown states are permissive. A state this table has not met is a state nobody has
    reasoned about, and silently muting her on it would be a worse failure than the one
    being fixed — it would look exactly like the model going quiet."""
    try:
        return CLAIMS.get(LookState(state), True)
    except ValueError:
        return True


def may_write_closet(state: Any) -> bool:
    """Unknown states are permissive, for the same reason, and with the same caveat: the
    two states that block are the two that mean the pixels were unreadable."""
    try:
        return WRITES.get(LookState(state), True)
    except ValueError:
        return True


def _garments(artifact: Any) -> list:
    if not isinstance(artifact, dict):
        return []
    perception = artifact.get("perception")
    if not isinstance(perception, dict):
        return []
    return [g for g in (perception.get("garments") or []) if isinstance(g, dict)]


def _framing(artifact: Any) -> dict:
    if not isinstance(artifact, dict):
        return {}
    perception = artifact.get("perception")
    if not isinstance(perception, dict):
        return {}
    framing = perception.get("framing")
    return framing if isinstance(framing, dict) else {}


def observation_self_reported_failure(artifact: Any) -> bool:
    """Did OBSERVATION say it could not read this frame?

    THE FIELD WAS ALREADY THERE AND NOTHING READ IT. `framing.read_confidence` separates the
    2026-08-27 audit perfectly: across 43 graded cells, `low` occurs on EXACTLY the three
    cells where OBSERVATION returned zero garments, and nowhere else. All 31 `high` and 9
    `medium` cells returned garments. No exceptions in either direction.

    WHY THIS IS THE ANSWER TO THE PRECEDENCE QUESTION rather than "THE READ always wins".
    Both disagreeing cells carry `low`, and on both THE READ was right — verified by opening
    the photos:

      IMG_3820     a bold red/orange patterned sherpa fleece held up to the camera. THE READ
                   said "bold patterned fleece outerwear". Correct. OBSERVATION returned []
                   with occluded=['person'] — and on the ADJACENT cell, the SAME photo, it
                   returned ['fleece jacket'] at high confidence. Same image, same stage, two
                   answers, which is the degraded family's non-determinism one folder over.
      PS 10.53.08  a marketplace grid of twelve second-hand hoodies. THE READ said "the
                   COLLECTION showcases a RANGE of casual, graphic hoodies". Also correct,
                   and more subtly so: OBSERVATION was not wrong here so much as unable to
                   say "many garments, none of them worn".

    So a low-confidence silence is not evidence of absence. Exposed as a predicate rather
    than wired into `classify_look`, because n=2 is not enough to RULE on precedence and the
    shipped fallback (refuse, ask for another look) is safe in both directions meanwhile.
    This is what a precedence rule would read when there is enough evidence to write one.
    """
    framing = _framing(artifact)
    return str(framing.get("read_confidence") or "").strip().lower() == "low"


def _read_said_something(artifact: Any) -> bool:
    """Did THE READ produce a judgment? It is multimodal and sees the photo itself, so it
    can speak when OBSERVATION did not — which is the disagreement, not a bonus."""
    if not isinstance(artifact, dict):
        return False
    block = artifact.get("verdict_block")
    if not isinstance(block, dict):
        return False
    inner = block.get("verdict")
    judgment = inner.get("judgment") if isinstance(inner, dict) else None
    text = str(judgment or "").strip().lower()
    return bool(text) and text not in {"n/a", "na", "none"}


def classify_look(
    *,
    has_frame: bool,
    artifact: Any = None,
    reasoner_failed: bool = False,
) -> LookState:
    """What this frame gave us. Ordered most-certain first; never raises.

    `reasoner_failed` is the exception the pipeline swallowed — the caller knows it raised,
    and that fact is otherwise indistinguishable from "still running".
    """
    if not has_frame:
        return LookState.NO_IMAGE
    if reasoner_failed:
        return LookState.INVALID_MODEL_OUTPUT
    if not isinstance(artifact, dict) or not artifact:
        # A frame with no artifact and no raised error is a look still in flight, not a
        # failure. Treated as NO_IMAGE for claims — she may not describe an outfit nothing
        # has read yet — and the prewarm will supersede it moments later.
        return LookState.NO_IMAGE
    garments = _garments(artifact)
    if not garments:
        # Both stages silent = nothing readable. THE READ speaking = they disagree.
        #
        # THE DISAGREEMENT IS NOT RESOLVED BY A PRECEDENCE RULE (Marcus, board #8 ruling 1:
        # rule from evidence, not from n=2 blind). It is resolved by a field that already
        # exists and that nothing read — see `observation_self_reported_failure` below.
        return LookState.STAGE_DISAGREEMENT if _read_said_something(artifact) else LookState.LOW_QUALITY_IMAGE
    framing = _framing(artifact)
    if framing.get("occluded") or framing.get("full_body_visible") is False:
        return LookState.PARTIAL_OCCLUDED_VIEW
    return LookState.SUCCESSFUL_OBSERVATION


def scope_covers(artifact: Any, focal_slot: str, slot_of: Any) -> bool:
    """Does this look actually contain the region he asked about?

    Returns True when there is nothing to check — no focal garment, no slot function, no
    observed garments. UNDER-FIRING IS THE CHOSEN FAILURE MODE: a false "covered" costs a
    missed hedge, a false "not covered" makes her refuse to answer a question she can see
    the answer to, and that is the worse of the two by a distance.
    """
    if not focal_slot or slot_of is None:
        return True
    garments = _garments(artifact)
    if not garments:
        return True
    try:
        seen = {slot_of(str(g.get("description") or g.get("role") or "")) for g in garments}
        seen.discard("")
        return not seen or focal_slot in seen
    except Exception:  # noqa: BLE001 — an unclassifiable garment must not mute her
        return True


# ---------------------------------------------------------------------------
# THE REPAIR COPY.
#
# EVERY LINE CARRIES [LOOK]. The camera-reach ban was RETIRED on 2026-07-13 —
# `_CAMERA_REACH_PATTERNS = []` — because Eura genuinely can open the camera now: she emits
# the marker, the phone opens it, the user shoots. So "show me again" is supported
# behaviour rather than a reach. The live risk is the OPPOSITE one:
# `asked_to_look_without_marker` logs a CAMERA_MISS when her words ask to see and no marker
# rides along — "she asks to see and nothing happens, the ask into a void this feature
# exists to kill." A repair line that asks without the marker IS that defect.
#
# THE FIRST LINE IS THE ONE THE AUDIT ALREADY PRODUCED, minus its copy defect. It shipped
# as "Can't see it yet — turn the camera on me. [LOOK]", which reads as point the camera AT
# EURA. Eight words, correct on the marker, wrong on the direction.
#
# ALL INSIDE THE 30-WORD COACHING CAP. Reporting the boundary of the evidence is not
# hedging on fashion judgment and does not touch directness, which is measured on the runs
# where vision succeeds.
# ---------------------------------------------------------------------------

_REPAIRS: dict[LookState, str] = {
    # RULED BY MARCUS, board #8 ruling 2. This is the line the audit itself produced, minus
    # its copy defect — it shipped as "Can't see it yet — turn the camera on me", which reads
    # as point the camera AT EURA. Seven words, already correct on the marker. The three
    # Codex drafts are retired.
    LookState.LOW_QUALITY_IMAGE: "Can't see it yet — show me again. [LOOK]",
    LookState.INVALID_MODEL_OUTPUT: "Can't see it yet — show me again. [LOOK]",
    # Both stages saw the photo and read it differently, so it may be perfectly sharp.
    # "Can't see it" would be a guess about the one thing we know we cannot judge, so this
    # one asks without diagnosing.
    LookState.STAGE_DISAGREEMENT: "I'm not reading that cleanly. Give me one more look at the full fit. [LOOK]",
    LookState.NO_IMAGE: "",
}


def repair_line(state: Any, *, region: str = "") -> str:
    """What she says when the look did not land. "" when no repair is owed.

    `region` names the part he asked about, for the partial and out-of-scope cases, so the
    line says WHAT it could not see rather than failing generically. A generic "I couldn't
    see it" on a question about the shoes is barely better than the wrong answer.
    """
    try:
        st = LookState(state)
    except ValueError:
        return ""
    if st in (LookState.PARTIAL_OCCLUDED_VIEW, LookState.INSUFFICIENT_SCOPE):
        if not region:
            return ""
        if st is LookState.PARTIAL_OCCLUDED_VIEW:
            return f"The {region} are out of frame — tilt down and let me look once more? [LOOK]"
        return f"I can see this, but not the {region} — show me the whole fit? [LOOK]"
    return _REPAIRS.get(st, "")
