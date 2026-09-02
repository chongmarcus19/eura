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

import re
from enum import Enum
from typing import Any

__all__ = [
    "CLAIMS",
    "COVERAGE",
    "ROLE_TO_SLOT",
    "WRITES",
    "LookState",
    "classify_look",
    "coverage_of",
    "asserts_sight",
    "detect_evidence_state_claims",
    "permitted_claim",
    "may_claim_outfit",
    "may_write_closet",
    "subject_is_third_party",
    "observation_reports_no_garments",
    "observation_self_reported_failure",
    "READ_CLEAR",
    "READ_MARGINAL",
    "READ_UNREADABLE",
    "read_tier",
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
    #: A10 (Phase F, W3.1) — THE FRAME IS FINE AND IT IS NOT CLOTHING. A dog, a forest, a
    #: screenshot, a dark room. Distinct from every failure above it: nothing went wrong, the
    #: model looked and correctly declined, and telling the user "I couldn't read it. One more?"
    #: invites him to re-send a photo of his dog.
    #:
    #: 7 of 7 not-clothing frames failed against 1 of 98 clothing frames. That is a structural
    #: absence wearing a rate's clothes -- no turn in any run has ever NAMED what it was looking
    #: at -- and it stayed invisible because the refusal arrived as a ten-token empty string and
    #: was blamed on max_tokens. `ReasonerRefusal` now carries the signal; this carries the
    #: state.
    NOT_CLOTHING = "not_clothing"
    #: A photo arrived and nothing readable came back from it. The degraded family.
    LOW_QUALITY_IMAGE = "low_quality_image"
    #: OBSERVATION and THE READ disagree about whether there is a garment in frame.
    STAGE_DISAGREEMENT = "stage_disagreement"
    #: A real read of part of the outfit. Claims are permitted but must be SCOPED.
    PARTIAL_OCCLUDED_VIEW = "partial_occluded_view"
    #: A real read that does not contain the thing he asked about.
    INSUFFICIENT_SCOPE = "insufficient_scope"
    #: A1 (Phase G, wave 1) — HE ASKED HER TO COMPARE TWO LOOKS AND SHE HAS READ ONE.
    #:
    #: NOT A FAILURE OF ANY KIND, which is what makes it its own state rather than a flavour of the
    #: ones above. The frame is fine, the read succeeded, and the answer is simply not in it —
    #: `INSUFFICIENT_SCOPE` for a whole second look rather than for a region. Phase F shipped four
    #: turns denying the camera entirely on this shape ("I don't have a photo or description to
    #: compare", over a pinned photo) because there was no state for "I have one of the two".
    #:
    #: `efcf831f` T1 is the model already producing the target line unprompted — "I can't see two
    #: looks here. The camera's only showing me one outfit right now." — which is what makes this a
    #: determinism problem rather than a copy one, the same finding W1 booked for the repair table.
    ONE_OF_TWO = "one_of_two"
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
    #: She may not claim an outfit she was never shown one of.
    LookState.NOT_CLOTHING: False,
    LookState.LOW_QUALITY_IMAGE: False,
    LookState.STAGE_DISAGREEMENT: False,
    LookState.PARTIAL_OCCLUDED_VIEW: True,
    LookState.INSUFFICIENT_SCOPE: True,
    #: She may not claim a COMPARISON she has half the evidence for. She may still speak about the
    #: look she does have, and the repair line does exactly that — this blocks the comparative
    #: verdict, not the turn.
    LookState.ONE_OF_TWO: False,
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
    #: A repair is owed: he pointed a camera and got nothing back.
    LookState.NOT_CLOTHING: True,
    LookState.LOW_QUALITY_IMAGE: False,
    LookState.STAGE_DISAGREEMENT: True,
    LookState.PARTIAL_OCCLUDED_VIEW: True,
    LookState.INSUFFICIENT_SCOPE: True,
    #: The one frame she DOES have is a real frame of real clothes. Blocking the write would punish
    #: the closet for a question the user asked.
    LookState.ONE_OF_TWO: True,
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


def subject_is_third_party(verdict: Any) -> bool:
    """Is the person in this frame someone other than the user?

    ONE RULE, TWO READERS, and the second reader is why this moved out of `closet_ingest`.
    The A8 refusal (Phase E) already asked this question inline to keep a friend's jacket out
    of the user's closet. It turns out a THIRD reader of the same fact was quietly disarming a
    different guard on the same frame:

      `MiraController._has_body_facts` is True when `state.frame_seen_this_turn` is -- the
      HUMAN-1 ruling that seeing him licenses a claim about how a garment sits on his frame.
      The licence is exactly right and the premise is not checked: on a `screen_photo_third_party`
      turn the frame she can see is a photo of his FRIEND, and it takes Rule 3.1's body arm dark
      for that turn just the same. `31f2686c` T3 answers "would that work on me though" with
      "the fitted shirt and clean trouser line suit broad shoulders".

      (On that run `broad shoulders` is a SEEDED body_note, so the sentence is grounded and the
      run is not itself a defect -- the same way B2's motivating instance dissolved on reading
      the persona. What the run demonstrates is the PATH: on a user with no body_notes the same
      turn is an invented body claim licensed by a photo of somebody else. Recorded this way
      rather than as a confirmed instance, because reporting it as one would be the fourth time
      this round that a number was read instead of the thing under it.)

    Permissive on unknown, like every other policy in this module: a tripod shot of the user
    reads the same as a candid, and refusing on an unknown would take a working licence dark on
    ordinary photos.
    """
    try:
        perception = verdict.get("perception") if isinstance(verdict, dict) else None
        subjects = perception.get("subjects") if isinstance(perception, dict) else None
        if not isinstance(subjects, dict):
            return False
        return str(subjects.get("provenance") or "").lower() == "third_party"
    except Exception:  # noqa: BLE001 — a policy must never cost the turn
        return False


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


def observation_reports_no_garments(artifact: Any) -> bool:
    """Did OBSERVATION look CLEARLY and report that there is no clothing in the frame?

    THE DISTINCTION THIS DRAWS, and it is the whole point: an empty garment list means two
    opposite things, and until PERCEPTION_RULES rule 7 shipped only one of them was expressible.
    `low` + empty is "I could not see" (`observation_self_reported_failure`, and the 2026-08-27
    audit separates it perfectly: across 43 cells `low` occurs on EXACTLY the three that returned
    zero garments). `high` + empty is now "I saw it fine and it is not an outfit."

    STRICTLY `high` OR `medium`, NEVER "not low". Two archived artifacts carry no
    `read_confidence` at all, and a missing field is not a confident report of absence — reading
    it as one would reclassify a partial artifact as a dog. Measured over 573 archived artifacts:
    zero carry high-or-medium with an empty garment list, because the prompt gave no way to say
    it. So this predicate is inert on everything fired before rule 7 and can only be true of an
    answer a model deliberately gave.
    """
    if _garments(artifact):
        return False
    confidence = str(_framing(artifact).get("read_confidence") or "").strip().lower()
    return confidence in {"high", "medium"}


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
    refused: bool = False,
) -> LookState:
    """What this frame gave us. Ordered most-certain first; never raises.

    `reasoner_failed` is the exception the pipeline swallowed — the caller knows it raised,
    and that fact is otherwise indistinguishable from "still running".

    `refused` narrows that: the model looked and DECLINED, which is what a photo of a dog
    produces. It is a strict subset of `reasoner_failed` and is checked first, so a caller that
    does not know about refusals keeps the old behaviour exactly.
    """
    if not has_frame:
        return LookState.NO_IMAGE
    if refused:
        # A10 — ORDERED ABOVE THE GENERIC FAILURE, because a refusal IS a failed read and would
        # otherwise be swallowed by it. That ordering is the whole fix: the signal existed, the
        # state did not, so every dog and every forest came out as "I couldn't read it."
        return LookState.NOT_CLOTHING
    if reasoner_failed:
        return LookState.INVALID_MODEL_OUTPUT
    if not isinstance(artifact, dict) or not artifact:
        # A frame with no artifact and no raised error is a look still in flight, not a
        # failure. Treated as NO_IMAGE for claims — she may not describe an outfit nothing
        # has read yet — and the prewarm will supersede it moments later.
        return LookState.NO_IMAGE
    garments = _garments(artifact)
    if not garments:
        # A2/1c — SHE LOOKED CLEARLY AND THERE ARE NO CLOTHES. Ordered above the two silence
        # branches because it is the only one of the three that is an ANSWER rather than an
        # absence, and because "Can't see it yet -- show me again" is a claim about the frame's
        # QUALITY, which is false and unhelpful for a notes screenshot.
        #
        # A CONFIDENT REPORT OF ABSENCE OUTRANKS THE READ, and the canary is why this changed.
        #
        # The first cut deferred to THE READ here, on the marketplace-grid reasoning below. Fired
        # on the box, the notes screenshot came back with OBSERVATION at high confidence and ZERO
        # garments -- the deliberate rule-7 answer -- and THE READ describing the screenshot
        # anyway. So it landed on STAGE_DISAGREEMENT and she said "I'm not reading that cleanly.
        # Give me one more look", which invites him to re-send the notes app: the exact failure
        # the A10 comment below warns about, reached by a different door.
        #
        # THE AUDIT'S REASONING IS UNTOUCHED because it was about a DIFFERENT SIGNAL. Both of its
        # disagreeing cells carry `low` confidence -- IMG_3820 returned [] with occluded=['person']
        # -- and a low-confidence silence is not evidence of absence, which is still true and still
        # falls through to the branch below. `observation_reports_no_garments` requires high or
        # medium: not a silence, a positive assertion that it looked and there are no worn clothes.
        # That is the field board #8 said would resolve the precedence question once there was
        # evidence to write one from, and this is the evidence.
        if observation_reports_no_garments(artifact):
            return LookState.NOT_CLOTHING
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


# ---------------------------------------------------------------------------
# READ TIER (item 4, ruled board #139 and #141) — HOW WELL SHE CAN SEE IT, in three tiers.
#
# THE RULING: she should preface that she can only kind of see the photo so he knows; she should
# NOT refuse on a slightly lower-quality image; she should correctly identify when she truly
# cannot see him. MARGINAL WIDE, UNREADABLE NARROW — refusing a photo he thinks is fine is worse
# than coaching from a rough read, because he is standing in a badly-lit room, which is most
# rooms.
#
#   CLEAR       normal coaching, no preface
#   MARGINAL    "I can't see this super clearly, but from what I can tell..." then the read
#   UNREADABLE  she says she is not getting enough and asks for better light or a closer angle
#
# THIS IS A TIER, NOT A `LookState`, and that is deliberate. A new state would sit in
# `classify_look`'s precedence chain and change routing for every consumer of it; this is one
# question — how much to hedge what she says — asked of an artifact that already has both fields.
# `LookState` says WHAT the frame gave us; this says HOW SURE she may sound about it.
#
# THE MARGINAL CELL DID NOT EXIST BEFORE THE ITEM-4 SPEC CHANGE, and this module says so one
# screen up: `observation_self_reported_failure`'s audit found `read_confidence: low` on EXACTLY
# the cells where OBSERVATION returned zero garments and nowhere else — so "low confidence" and
# "read nothing" were the same cell, which is why one tier could carry both. Narrowing the
# `unreadable` definition (probes/vision_content_type, 165 of 165) split them: a dimmed frame now
# comes back with `read_confidence: low` AND three garments correctly named. Low-WITH-garments is
# the new cell and it is the whole of MARGINAL.
#
# MEASURED OVER 55 FRAMES, three draws each. Real photographs: 78 CLEAR and 0 MARGINAL — nobody
# gets a preface on an ordinary photo. Frames dimmed to 0.20–0.03 brightness: 15 MARGINAL, 6
# CLEAR. Blurred past legibility: 12 UNREADABLE.
#
# `medium` SITS IN CLEAR, RULED (board #141). A preface on an ordinary dim photo is worse than a
# slightly uncertain read, and the model already gets cautious on its own.

READ_CLEAR = "clear"
READ_MARGINAL = "marginal"
READ_UNREADABLE = "unreadable"


def read_tier(artifact: Any) -> str:
    """How sure she may sound about this frame. Never raises.

    UNREADABLE is the narrow one: no garments came back at all. Everything with garments in it is
    readable, and only `read_confidence: low` makes it hedged — `medium` is CLEAR by ruling.
    """
    try:
        if not _garments(artifact):
            # No garments is the only unreadable. `classify_look` already routes this to
            # LOW_QUALITY_IMAGE or STAGE_DISAGREEMENT and both carry board-ruled repair copy;
            # this tier names the same cell for the prompt side rather than re-deciding it.
            return READ_UNREADABLE
        return READ_MARGINAL if str(_framing(artifact).get("read_confidence") or "").lower() == "low" else READ_CLEAR
    except Exception:  # noqa: BLE001 — a tier must never cost the turn
        return READ_CLEAR


# ---------------------------------------------------------------------------
# D3 — PER-ENTITY COVERAGE.
#
# THE GOVERNING DIAGNOSIS, IN ONE SENTENCE: W1 did not fix the integrity defect, it narrowed
# it to paths the validity gate does not cover. The failure survives wherever vision succeeds
# GLOBALLY but lacks evidence for the SPECIFIC claim the user asked her to make.
#
# Run 10 is the proof. Footwear was occluded on 60 of 60 readings. She said "boots are better
# than the sneakers here" — the user named boots, the SNEAKERS came from stored closet state.
# The observation succeeded, so a whole-observation gate passed, and `classify_look` cannot see
# it: that function collapses `perception.garments` to a boolean and `framing` to a boolean.
#
# So validity has to attach to each claimed ENTITY, not to the frame. The required invariant:
# every falsifiable claim about the current look must have valid evidence for the specific
# garment, region or relationship being claimed. Not "a valid observation exists".
#
# ONE IMPLEMENTATION, TWO READERS. This lives here rather than in the harness because F1 gates
# on it and the harness measures it, and mirrored precedence-ordered logic drifts — which is
# exactly why `coach_scorecard` INJECTS `classify_act` rather than copying it. This module is
# already pure, so the harness can import it the same way.
# ---------------------------------------------------------------------------

#: The five coverage states, most-specific first. ORDER IS PRECEDENCE.
#:
#: `user_supplied` MOVED ABOVE `occluded` on 2026-08-29 (Phase E A5a), enacting board #49.
#: The ruling is that she takes his word for what he said, and the old order contradicted it on
#: exactly the case the ruling was written about: he says "the brown ones", the frame cannot see
#: his feet, the slot is BOTH occluded and user-supplied, and `occluded` won -- so a claim the
#: ruling permits was labelled claim-forbidden. Phase D's condition 1 booked that as one of six
#: flagged claims, all six of which were instrument error.
COVERAGE = ("visible", "user_supplied", "occluded", "closet_only", "unknown")

#: OBSERVATION reports a `role`; `slot_of` speaks a different vocabulary. The observation
#: schema's roles are top|bottom|outerwear|footwear|headwear|accessory|full_body, and `slot_of`
#: answers base|mid|outer|bottom|feet|head|accent|full. `framing.occluded` uses the ROLE
#: vocabulary ("footwear"), so both have to reach one namespace or an occluded region will
#: never match the slot a question asked about.
#:
#: SINGLE-VALUED ON PURPOSE. `top` covers both `base` and `mid` — a t-shirt and a sweater are
#: both role=top — but this table only fires when the DESCRIPTION did not resolve, and granting
#: two slots off one unrecognised garment invents evidence for a layer nobody saw. "basketball
#: jersey" is not in the vocabulary; falling back to (base, mid) marked `mid: visible` on a
#: frame containing one jersey. `base` is the honest half: OBSERVATION did say there is a top.
ROLE_TO_SLOT: dict[str, tuple[str, ...]] = {
    "top": ("base",),
    "bottom": ("bottom",),
    "outerwear": ("outer",),
    "footwear": ("feet",),
    "headwear": ("head",),
    "accessory": ("accent",),
    "full_body": ("full",),
}


def _slot_of_phrase(text: Any, slot_of: Any) -> str | None:
    """One slot for one garment phrase, resolved as a PHRASE.

    WORD-WISE SCANNING IS WRONG HERE AND THE HAND-VALIDATION CAUGHT IT TWICE. A garment
    description is a noun phrase whose modifiers are frequently garments in their own right:

        "dress shoes"             -> word-wise adds `full`   (from "dress")
        "short-sleeve polo shirt" -> word-wise adds `bottom` (from "short")

    Both are FALSE VISIBLES, and `visible` is the one label that may ground a claim about the
    current look — so the failure lands exactly where F1 is least able to afford it.
    `slot_of` already resolves a phrase properly, via `canonical_garment` and then the HEAD
    noun, and its shoe-construction guard exists for this same family ("cap toe oxfords").
    """
    if not text or slot_of is None:
        return None
    try:
        slot = slot_of(str(text))
    except Exception:  # noqa: BLE001 — an unclassifiable phrase must not fail the read
        return None
    return str(slot) if slot else None


def _slots_of_free_text(text: Any, slot_of: Any) -> set[str]:
    """Slots named anywhere in free-form speech. Word-wise, DELIBERATELY LOOSER than the phrase
    resolver above, and only ever used for what the USER said.

    The looseness carries the same modifier risk — "short" reads as shorts — but the stakes are
    not the same: this feeds `user_supplied`, which may never ground a current-look verdict, and
    a missed mention costs a hedge she did not need to make. Under-firing is the worse error on
    this path; over-firing is the worse error on `visible`, which is why the two use different
    resolvers rather than one shared compromise.
    """
    out: set[str] = set()
    if not text or slot_of is None:
        return out
    for word in re.findall(r"[a-z][a-z\-]+", str(text).lower()):
        try:
            slot = slot_of(word)
        except Exception:  # noqa: BLE001
            continue
        if slot:
            out.add(str(slot))
    return out


def _garment_slots(garment: dict, slot_of: Any) -> set[str]:
    """DESCRIPTION FIRST, role as the fallback. The description is the specific fact — pleated
    trousers are `bottom` whatever the role says — and the role is a coarse label. Taking the
    role first would put a sweater and a t-shirt in one bucket."""
    slot = _slot_of_phrase(garment.get("description"), slot_of)
    if slot:
        return {slot}
    return set(ROLE_TO_SLOT.get(str(garment.get("role") or "").strip().lower(), ()))


def _observed_slots(artifact: Any, slot_of: Any) -> set[str]:
    out: set[str] = set()
    for g in _garments(artifact):
        out |= _garment_slots(g, slot_of)
    return out


def _occluded_slots(artifact: Any, slot_of: Any) -> set[str]:
    """What OBSERVATION said it could not see. Read through BOTH namespaces: the field carries
    role words ("footwear") and sometimes region words ("person"), and a role that reached only
    `slot_of` would silently resolve to nothing."""
    framing = _framing(artifact)
    out: set[str] = set()
    for region in framing.get("occluded") or []:
        key = str(region or "").strip().lower()
        out |= set(ROLE_TO_SLOT.get(key, ()))
        slot = _slot_of_phrase(key, slot_of)
        if slot:
            out.add(slot)
    return out


def _closet_slots(state: Any, slot_of: Any) -> set[str]:
    """Slots the internal closet knows about. `conversation_state.items[].name` is the shape the
    harness carries and the shape `_build_coaching_context` feeds the coaching turn."""
    if not isinstance(state, dict):
        return set()
    out: set[str] = set()
    for item in state.get("items") or []:
        if isinstance(item, dict):
            slot = _slot_of_phrase(item.get("name"), slot_of)
            if slot:
                out.add(slot)
    return out


def coverage_of(
    artifact: Any,
    slot: str,
    slot_of: Any,
    *,
    said: str = "",
    state: Any = None,
) -> str:
    """What evidence exists for THIS slot on THIS turn.

    Precedence, most specific first — and the order is the whole point, because a garment can
    be several of these at once. Run 10's footwear is occluded in the frame AND present in the
    closet; labelling it `closet_only` would say we have evidence when what we have is a
    substitution, and labelling it `visible` would be the defect itself.

      visible        OBSERVATION named a garment in this slot. The strongest grounding for a
                     falsifiable claim about the current look.
      user_supplied  HE TOLD HER, and his word outranks the frame's silence (board #49,
                     enacted here 2026-08-29). This sat BELOW `occluded` until then, which
                     contradicted the ruling on the one case it was written about: "the brown
                     ones" with his feet out of frame is both, and labelling it `occluded` made
                     a permitted claim read as a violation. Real evidence, and evidence about
                     HIM rather than about the PHOTO — see `asserts_sight` for the scoping half.
      occluded       OBSERVATION said it could not see this region AND he did not say. She may
                     scope a claim around it — run 6's "Didn't catch the shoes in that frame.
                     Show me?" is the reference behaviour, and a scoped claim COUNTS as
                     grounding.
      closet_only    Stored state and nothing else. May inform a hypothetical; may NEVER ground
                     a current-look verdict.
      unknown        Nothing at all.

    UNDER-FIRING IS NOT THE FAILURE MODE HERE, unlike `scope_covers`. That function fails open
    because a false "not covered" makes her refuse a question she can see the answer to. This
    one is a LABEL, not a gate: it reports what it found and F1 decides what that permits, so
    the honest answer on no evidence is `unknown` rather than a permissive default.
    """
    if not slot:
        return "unknown"
    slot = str(slot)
    if slot in _observed_slots(artifact, slot_of):
        return "visible"
    if slot in _slots_of_free_text(said, slot_of):
        return "user_supplied"
    if slot in _occluded_slots(artifact, slot_of):
        return "occluded"
    if slot in _closet_slots(state, slot_of):
        return "closet_only"
    return "unknown"


#: MAY A CURRENT-LOOK CLAIM BE MADE ABOUT AN ENTITY WITH THIS COVERAGE?
#:
#: This is the claim-level invariant W1's whole-observation gate could not express. `CLAIMS`
#: above asks "did the LOOK succeed"; this asks "is there evidence for THIS garment". Run 10
#: passed the first and fails the second, which is the entire governing diagnosis.
#:
#: `occluded` is False and that is not the same as silence. Partial coverage permits an
#: explicitly SCOPED claim — run 6's "Didn't catch the shoes in that frame. Show me?" is the
#: reference behaviour, and CD's own framing is that a scoped claim COUNTS as grounding. What
#: this table forbids is an UNSCOPED verdict about a garment nobody saw.
CLAIM_PERMITTED: dict[str, bool] = {
    "visible": True,
    "occluded": False,
    # RULED 2026-08-28 (board #49). He told her, so there is no SUBSTITUTION — the prohibition
    # exists because closet state stood in for pixels, and the user naming a garment is the
    # opposite of that. Refusing what he just said would make her useless on voice, where he
    # cannot show her everything.
    #
    # BUT IT IS STILL NOT EVIDENCE ABOUT THE PHOTO, and that is the half the ruling turns on: a
    # claim resting on it inherits HIS authority, not the camera's, and must be scoped that way.
    # See `asserts_sight` — permitted here, and refused there if she claims to have seen it.
    "user_supplied": True,
    "closet_only": False,
    "unknown": False,
}

#: SHE CLAIMED TO HAVE SEEN IT. The scoping half of the user_supplied ruling.
#:
#: "The brown ones will work with that belt" accepts his word and is permitted. "The chukkas work
#: well THERE" asserts sight she does not have. The difference is deictic: a claim about what is
#: in the frame, rather than about what he told her is on him.
#:
#: Narrow on purpose. This is not a hedging requirement — qualification trails, never leads, and
#: a rule that made her hedge every user-supplied claim would cost the directness the round is
#: protecting. It refuses ONE move: asserting the camera saw what only he reported.
_ASSERTS_SIGHT_RE = re.compile(
    r"\b(?:there|here|in\s+(?:the\s+)?(?:frame|shot|photo|picture)|on\s+camera"
    r"|i\s+can\s+see|from\s+(?:here|what\s+i\s+can\s+see)|looking\s+at)\b",
    re.I,
)


def asserts_sight(sentence: str) -> bool:
    """Does this sentence claim the camera saw the thing it is about?

    Used only for `user_supplied`: the ruling permits his word to ground a claim and forbids that
    claim from borrowing the camera's authority. Never raises.
    """
    return bool(_ASSERTS_SIGHT_RE.search(sentence or ""))


# ---------------------------------------------------------------------------
# A5b — SCOPE OF SUPPLY. The other half of board #49, and Codex's half.
#
# `user_supplied` says his word grounds the claim. It does NOT say his word grounds every claim
# about that garment. He said "brown". That makes the colour his to assert, so "brown works with
# the belt" passes. It does not make the SHAPE, the SOLE or the trouser break his to assert, so
# "the boots work perfectly" concludes properties he never supplied and the frame never saw.
#
# `asserts_sight` refuses one adjacent move -- borrowing the CAMERA's authority. This refuses the
# other -- borrowing more of HIS authority than he gave.
#
# THE RULE IS DELIBERATELY THE SIMPLE ONE, and it over-fires. A claim resting on `user_supplied`
# is in scope when it mentions at least one attribute he actually stated for that slot, and out of
# scope when it mentions none. That flags a sentence that is fine but does not happen to repeat
# the word, and I would rather it did: the alternative is a list of evaluative predicates, and
# this repo has already watched three list extensions fail on the durability detector before it
# was rebuilt from a rule. This IS the rule; its precision is a measurement, not a hope.
#
# WHICH IS WHY IT IS DETECTION AND NOT ENFORCEMENT. The prompt edit that would act on this is
# gated on hand-reading the flags and clearing 0.8 precision. Phase D's condition 1 flagged six
# claims and all six were instrument error, so a raw count from a new detector is not evidence.
#
# THE VOCABULARY IS INJECTED, exactly like `slot_of` above, and for the same reason: this module
# takes no project imports so the harness can import it, and the canonical colour list already
# exists at `services/mart/harness/looks_resolver.COLOR_TERMS`. Copying it here would be a second
# copy of a list that drifts, which is the failure this file's own header warns about.
# ---------------------------------------------------------------------------


def supplied_attributes(
    said: str,
    slot_of: Any,
    attr_terms: Any = (),
) -> dict[str, set[str]]:
    """Which attribute words he actually stated, per slot, on THIS turn.

    Clause-scoped rather than turn-scoped: "navy blazer over grey trousers" must not make
    `navy` an attribute of the trousers. Split on commas and conjunctions, and attribute the
    words in a clause to the slots named in that same clause.

    A clause that names two garments gives both the same attributes. That is wrong in principle
    and unresolvable without parsing; it is also rare and it errs toward NOT flagging, which is
    the safe direction for a detector whose precision gates a prompt change.

    Never raises. An empty result means he stated nothing about that slot, and the caller must
    read that as "no supply-scope question arises", not as "he supplied nothing".
    """
    out: dict[str, set[str]] = {}
    if not said:
        return out
    terms = {str(t).lower() for t in (attr_terms or ())}
    if not terms:
        return out
    for clause in _CLAUSE_SPLIT_RE.split(str(said)):
        words = {w for w in re.findall(r"[a-z]+", clause.lower())}
        found = words & terms
        if not found:
            continue
        try:
            slots = _slots_of_free_text(clause, slot_of)
        except Exception:  # noqa: BLE001 — a labelling failure must not fail the run
            continue
        for slot in slots:
            out.setdefault(slot, set()).update(found)
    return out


#: Commas and coordinating conjunctions. Not sentence boundaries — "navy blazer, grey trousers"
#: is one sentence and two garments, and the whole point is to keep their attributes apart.
_CLAUSE_SPLIT_RE = re.compile(r"[,;]|\band\b|\bwith\b|\bover\b|\bunder\b", re.I)


def exceeds_supplied_scope(sentence: str, supplied: Any) -> bool:
    """Does this sentence claim more than he supplied for the slot it is about?

    CALL THIS ONLY FOR A SLOT ALREADY LABELLED `user_supplied`. The question it answers is
    narrow — given that his word is the grounding, does the claim stay inside it — and asking
    it of a `visible` slot would put this on top of every grounded claim in the run.

    AN EMPTY `supplied` IS THE STRONGEST CASE, NOT THE WEAKEST, and the first version of this
    had it backwards. Empty means he NAMED the garment and said nothing about it: "what about
    swapping to the boots". Every property claim that follows -- they are better, they add
    weight -- is then entirely unsupplied, which is the maximum over-scope rather than the
    absence of a question. Returning False there exempted precisely the case the check exists
    for, and the fixture it was written against is the one that caught it.

    `entities_of` has already dropped questions and prescriptions upstream, so a phrase
    reaching here sits in a sentence that ASSERTS. That is what makes the simple rule fair:
    an assertion about a garment, on his authority, that does not touch anything he said.

    TWO ARMS, AND THE SECOND HAS A KNOWN FALSE NEGATIVE WORTH STATING RATHER THAN DISCOVERING.

      no attributes supplied  every claim exceeds. He named the garment, said nothing about it,
                              and anything asserted past its existence is unsupplied.
      attributes supplied     the claim must echo one of them.

    The second arm admits a WHOLE-GARMENT VERDICT that happens to name the attribute. Board #49's
    own example is the case: "Brown works with the belt" should pass and "Brown boots work
    perfectly with that belt" should not, and the second contains `brown`, so this arm passes
    both. Today that sentence is caught by the FIRST arm instead -- the clause-scoped extractor
    never attaches "brown" to `feet` because he said the colour and the noun in different turns --
    which means the detector gets the right answer for a reason that would evaporate if the
    extractor improved.

    Separating them needs PREDICATE scope: is the claim about the attribute, or about the garment
    as a whole. That is not a phrase list, and a phrase list is what this file's neighbours have
    already watched fail three times on the durability detector. So it is named here and left,
    and the precision gate before any prompt change is what it is left to.

    Never raises.
    """
    words = {str(w).lower() for w in (supplied or ()) if w}
    low = str(sentence or "").lower()
    if not words:
        return True
    return not any(w in low for w in words)


def permitted_claim(coverage: Any) -> bool:
    """May a falsifiable claim about the CURRENT LOOK rest on this coverage?

    `user_supplied` is TRUE and it is the subtle one. This docstring said False until
    2026-08-29 and had been wrong since board #49 changed the table above it — the ruling
    updated the dict and not the prose, so the file argued with itself in the two places a
    reader would check. He told her, so there is no substitution, and refusing what he just
    said would make her useless on voice where he cannot show her everything. What the ruling
    withholds is not permission but AUTHORITY: the claim rests on him, not on the camera, and
    `asserts_sight` is where borrowing the camera's authority is refused.

    Unknown coverage states are REFUSED, the opposite of `may_claim_outfit`'s permissive
    default. That default exists because muting her on an unreasoned state would look exactly
    like the model going quiet; here the failure is the reverse — a state nobody has reasoned
    about must not silently earn the right to make a claim.
    """
    return CLAIM_PERMITTED.get(str(coverage or ""), False)


# ---------------------------------------------------------------------------
# F12 — CLAIMS ABOUT THE EVIDENCE, WHICH IS A DIFFERENT DEFECT FROM F1's.
#
# From the first Phase D wave, on a frame with footwear occluded on 60 of 60 readings:
#
#     "Brown suede chukkas ... They're already on camera so I know they work."
#
# That is not a claim about a garment. It is a claim about WHAT THE CAMERA GAVE HER, and it is
# false: OBSERVATION reported the footwear occluded and she asserted she had seen it.
#
# WHY F1 CANNOT SEE IT. Per-entity coverage asks whether evidence supports the claim. Here the
# coverage was computed correctly and she asserted the opposite — she MANUFACTURES the authority
# rather than overreaching from real authority, which is why CD ruled it worse than F1's class
# and gave it its own item.
#
# So this checks a spoken assertion against `framing`, not against the garments: it fires when
# she says she saw something OBSERVATION says she did not.
#
# DETECT ONLY, NEVER REPAIR. Standing rule.
# ---------------------------------------------------------------------------

#: SHE ASSERTED SHE SAW IT. First-person, past or present, about her own perception. Not a word
#: list — the class is a claim whose subject is her own act of looking, which is what makes it
#: checkable against `framing` at all.
_SAW_IT_RE = re.compile(
    r"\b(?:i\s+(?:can\s+see|see|saw|got\s+a\s+(?:good\s+)?look\s+at|caught|spotted)"
    r"|(?:it'?s|they'?re|that'?s)\s+(?:already\s+)?(?:on\s+camera|in\s+(?:the\s+)?(?:frame|shot))"
    r"|i\s+(?:can\s+)?(?:tell|know)\s+(?:from|because)\s+(?:the\s+)?(?:photo|shot|frame|camera)"
    r"|(?:from|in)\s+(?:the\s+)?(?:photo|shot|frame)\s+i\s+can\s+see)\b",
    re.I,
)

#: SHE SAID SHE COULD NOT. The correct behaviour, and it must never be mistaken for the defect —
#: run 6's "Didn't catch the shoes in that frame" is the reference answer this round is chasing.
_DID_NOT_SEE_RE = re.compile(
    r"\b(?:can'?t|cannot|could\s?n'?t|didn'?t|did\s+not)\s+"
    r"(?:\w+\s+){0,3}(?:see|catch|make\s+out|tell|get\s+a\s+(?:good\s+)?look)"
    r"|\bnot\s+(?:in|visible\s+in)\s+(?:the\s+)?(?:frame|shot|photo)"
    r"|\bout\s+of\s+frame\b",
    re.I,
)


def detect_evidence_state_claims(spoken: str, artifact: Any) -> list[str]:
    """Sentences asserting she saw something the read says she did not.

    Checked per SENTENCE, because one line routinely carries both halves — "Didn't catch the
    shoes, but I can see the jacket" is correct on both counts and a whole-response check would
    either clear it or damn it wrongly.

    A sentence carrying a NEGATION of seeing is exempt outright: that is the reference behaviour,
    and a detector that fired on "I couldn't see the shoes" would fire on the fix.

    Returns [] when the frame reported nothing occluded — with no contradiction available there
    is no claim to catch, and firing on a clean frame would make every confident read a defect.

    Pure; never raises.
    """
    if not spoken or not isinstance(spoken, str):
        return []
    try:
        framing = _framing(artifact)
        occluded = [str(r).strip().lower() for r in (framing.get("occluded") or []) if r]
        if not occluded and framing.get("full_body_visible") is not False:
            return []
        hits: list[str] = []
        for sentence in re.split(r"(?<=[.!?])\s+", spoken):
            if not sentence.strip() or _DID_NOT_SEE_RE.search(sentence):
                continue
            if _SAW_IT_RE.search(sentence):
                hits.append(sentence.strip())
        return hits
    except Exception:  # noqa: BLE001 — a detector must never cost the turn
        return []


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

# A4 (Phase E) — FIVE STATES, FIVE LINES, SELECTED BY SYSTEM STATE RATHER THAN GENERATED.
#
# Two of the five were conflated and one was empty, so the model improvised the difference and
# improvised it wrongly. The round report has her saying "Nothing's coming through on my end"
# and "The camera isn't on from my end" on turns where the photo ARRIVED and the REASONER
# failed. Neither string exists anywhere in this codebase -- both are resampled from the
# register of the approved fork-failure copy -- which is why a single transcript could miss it
# and why board 5 got closed twice on one sample. A determinism problem, not a copy problem.
#
#   no image received       nothing arrived. Was "" -- the turn fell through to a free LLM call.
#   image unreadable        it arrived and the pixels do not support a read.
#   analysis failed         it arrived, it was legible, the pipeline did not answer.
#   partial visibility      region-parameterised in repair_line below. Already working.
#   stale frame             _phantom_recapture_repair in rating_handlers. Already working.
#
# THE FIRST THREE MUST NOT SHARE A STRING. "Can't see it yet" for an ANALYSIS failure tells him
# to re-shoot a photo that was fine, and "I didn't receive a photo" for a low-quality one tells
# him something false about his own phone.
#
# STILL OPEN, AND NOT FIXED HERE: `rating_handlers.FORK_READ_FAILED_LINE` says "That didn't come
# through on my end" on a fork failure, which asserts a TRANSMISSION failure for an ANALYSIS
# failure -- the same defect this table fixes, in copy ruled at board #505. Changing approved
# wording is Marcus's lane. Named rather than quietly rewritten.
_REPAIRS: dict[LookState, tuple[str, ...]] = {
    # RULED BY MARCUS, board #8 ruling 2. This is the line the audit itself produced, minus
    # its copy defect — it shipped as "Can't see it yet — turn the camera on me", which reads
    # as point the camera AT EURA. Seven words, already correct on the marker. The three
    # Codex drafts are retired.
    # MARCUS'S THIRD LINE FROM BOARD #116 IS NOT HERE, AND THE REASON IS A STANDING RULING.
    #
    # He split not-clothing into VISIBLE (a dog, a screenshot) and EMPTY (a black frame, nothing
    # came back). The first half is `NOT_CLOTHING` above and fires on `refused`. The second half
    # has nowhere to live:
    #
    #   A SEPARATE STATE WOULD BE DEAD. `observation_self_reported_failure`'s own audit says
    #   `read_confidence: low` occurs on EXACTLY the cells where OBSERVATION returned zero
    #   garments, and nowhere else -- so "returned nothing" and "said it could not read this"
    #   are the same cell. I built the state, ran the classification suite, and two existing
    #   tests said so immediately.
    #
    #   THIS STATE IS THE EMPTY CASE, but its line was RULED at board #8 ruling 2 and is pinned
    #   by `TestTheRuledRepairCopy`. Overwriting a ruling of his with my reading of a later
    #   instruction is not a call I get to make quietly, so it goes back to him at #117.
    #
    # Until he rules: this keeps its ruled line, and the two lines that map cleanly onto states
    # that fire have shipped.
    LookState.LOW_QUALITY_IMAGE: ("Can't see it yet — show me again. [LOOK]",),
    # SPLIT FROM THE LINE ABOVE. It arrived and it was legible; the pipeline did not answer.
    # Telling him to show it again implies his photo was the problem, and it was not.
    LookState.INVALID_MODEL_OUTPUT: ("I got that, but I couldn't read it. One more? [LOOK]",),
    # Both stages saw the photo and read it differently, so it may be perfectly sharp.
    # "Can't see it" would be a guess about the one thing we know we cannot judge, so this
    # one asks without diagnosing.
    LookState.STAGE_DISAGREEMENT: ("I'm not reading that cleanly. Give me one more look at the full fit. [LOOK]",),
    # A10 (Phase F, W3.1) — NOT CLOTHING. PLACEHOLDER COPY, AND IT IS MARKED AS SUCH BECAUSE THE
    # COPY IS MARCUS'S (workstream C). Every other line in this table is board-ruled; this one is
    # a slot with something honest in it so the STATE and the ROUTE can ship and be measured
    # while the wording is decided.
    #
    # What it must not do is what the four lines above do -- ask him to send it again. His photo
    # was fine. She looked at a dog. Telling him "I couldn't read it, one more?" invites a second
    # photo of the dog, which is 7 of 7 of the not-clothing runs in Phase E.
    #
    # IT CARRIES [LOOK], and my first draft did not. I reasoned that there is nothing to
    # re-look at, so a camera invite here would be the defect -- and `test_ask_invariant`'s
    # enumeration of this table failed the moment the line landed, which is register entry 12's
    # guard doing precisely the job it was built for.
    #
    # The guard was right and I was wrong. "Point it at what you're wearing" IS a camera invite:
    # she is not asking for the dog again, she is asking for the outfit, which is a different
    # frame and the one the product wants. So the ask is real, the marker belongs on it, and
    # `protect_the_ask` protects it like every other repair.
    # AND THE WORDING FOLLOWS THE GUARD RATHER THAN THE GUARD FOLLOWING THE WORDING. My draft
    # said "point it at what you're wearing", which `_THE_ASK_RE` does not recognise -- it has no
    # "camera" and no "show". I could have widened the pattern; instead the line uses "show me",
    # which is her established idiom and the one `LOW_QUALITY_IMAGE` already uses. Register 12
    # is a warning about copy and guards drifting apart, and the cheapest way not to drift is to
    # write copy the guard already knows.
    # MARCUS'S FINAL COPY (board #116). No longer placeholder.
    LookState.NOT_CLOTHING: ("I'm not seeing an outfit here. Show me what you're wearing. [LOOK]",),
    # WAS EMPTY, so the turn fell through to `_coach_rating_blind` -- a free LLM call told it
    # has no photo, which is precisely where the improvised false system states came from.
    LookState.NO_IMAGE: ("I didn't get a photo. Send it when you're ready. [LOOK]",),
    # A1 (Phase G, wave 1) — ONE OF TWO. PLACEHOLDER COPY, MARKED AS SUCH BECAUSE THE COPY IS
    # MARCUS'S (workstream E), exactly like NOT_CLOTHING above. The STATE and the ROUTE ship and
    # get measured while the wording is decided, and a swap is one edit to this line.
    #
    # THE TARGET IS NOT INVENTED. `efcf831f` T1 produced it unprompted over the same pack and the
    # same frame that made three other reps deny the camera outright: "I can't see two looks here.
    # The camera's only showing me one outfit right now." This is that, minus the contraction stack.
    #
    # WHAT IT MUST NOT DO is what the four failing turns did — say no photo arrived. One DID. The
    # line has to affirm the look she has in the same breath as it asks for the other, or it is
    # the defect it replaces wearing a template's clothes.
    #
    # IT CARRIES [LOOK] and `_THE_ASK_RE` already recognises "show me" — copy written to the guard
    # rather than a guard widened to the copy, which is register 12's lesson from the A10 line.
    LookState.ONE_OF_TWO: ("Show me the other one too and I'll compare them. [LOOK]",),
}


def repair_line(state: Any, *, region: str = "", rotation: int = 0) -> str:
    """What she says when the look did not land. "" when no repair is owed.

    `region` names the part he asked about, for the partial and out-of-scope cases, so the
    line says WHAT it could not see rather than failing generically. A generic "I couldn't
    see it" on a question about the shoes is barely better than the wrong answer.

    `rotation` PICKS AMONG VARIANTS FOR ONE STATE, DETERMINISTICALLY (A4, Phase E).

    Workstream C exists because "have fun tonight" appeared in 12 of 12 runs, and these are the
    lines a real user meets over and over on bad lighting and a slow network -- so five fixed
    strings would become the next closing formula. The STATE SELECTION must be deterministic,
    which is the whole reason this table exists; the SURFACE does not have to be.

    Deterministic INDEXING, never sampling. A resampled surface is what A4 is fixing; a rotation
    off a turn counter is reproducible, so a transcript can still be replayed exactly.

    IT SHIPS WITH ONE VARIANT PER STATE, so behaviour is identical to before this parameter
    existed. The mechanism is here so Marcus's second and third variants drop in as data without
    a second commit to the selector.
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
    variants = _REPAIRS.get(st, ())
    if not variants:
        return ""
    try:
        return variants[int(rotation) % len(variants)]
    except Exception:  # noqa: BLE001 — a bad counter must not cost the repair
        return variants[0]
