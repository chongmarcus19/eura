# T2 ATTEMPT 2, REVERTED — LEFT HERE AS THE RESULT. The prose rule alone moved styling moves from
# 0 to 2 of 18 fix-bearing cells, so attempt 2 made the ladder an EMITTED field on the reasoning
# that a constraint the model must say out loud holds where advice does not (which is what happened
# for P1's visibility contract and C1's lead). It does not hold here: the field reaches the
# assembled prompt — verified directly — and gpt-5.6-terra emitted a rung on 0 of 26 fixes. So the
# emit line is removed rather than left in a prompt as text the model ignores.
#
# `Fix.rung`, the mapper and the renderer keep carrying it. They are inert, they cost nothing, and
# they are what a third attempt would need on day one.
"""Phase prompts for the Reasoning Multiplexer (A+B collapsed; C serial).

Two builders:
  - build_perception_verdict_prompt(): the ONE gpt-4o call. TASTE-BLIND. Emits a single JSON with
    two SEPARATE blocks (`perception`, `verdict_block`) so a later split onto a cheap perception
    model is a config change. NO taste_identity, NO brand-graph taste edges in here — the diet.
  - build_fit_prompt(): the serial Sonnet call. TASTE-BEARING. Receives B's verdict_block (breaks,
    intent, mechanics), the user's taste_identity, closet matches, and taste/brand knowledge.

STANDING NOTE (#346/#348): the verdict node has NO WORD CAP. It must not inherit the coaching
prompt's 30-word density instinct — assessments are full-length and falsifiable.
"""

from __future__ import annotations

import json
from typing import Any

from .config import (
    AESTHETIC_VOCAB,
    EURA_ELEVATION_ALWAYS,
    EURA_J05_MINOR_RUNG,
    EURA_K1_FIT_IN_READ,
    EURA_K2_WEIGHTING,
    EURA_K1_FIT_RUBRIC,
    EURA_READ_OCCASION_BLIND,
    EURA_RECOGNITION_ALWAYS,
    EURA_REMEDY_LADDER,
    EURA_VISIBILITY_CONTRACT,
    FLOOR_BUCKETS,
)
from .schema import SubjectBlock

# ---------------------------------------------------------------------------
# Phase A — perception (gpt-4o vision), TASTE-BLIND. Names what is on the body, no valuation.
# ---------------------------------------------------------------------------
# The one-line JSON contract every phase system prompt ends on. Named because the merged
# OBSERVATION+ROOM prompt (board #568/#571) has to end on the SAME sentence, and a second copy of it
# would be the first thing to drift.
_JSON_ONLY_TAIL = "You always answer in strict JSON with exactly the requested keys and nothing else."

_PERCEPTION_INTRO = (
    "You are the perception stage of a fashion reasoning instrument. You look at an outfit photo "
    "and name exactly what is on the body — garments, colors, fit descriptors, materials, framing."
)

# THE RULES ARE A CONSTANT, NOT A STRING LITERAL INSIDE THE SYSTEM PROMPT (board #571 merge 1).
# OBSERVATION and THE ROOM now share one physical call, so their rules must appear in TWO system
# prompts: the standalone one (still used by the negative control and the offline probes) and the
# merged one. Two copies of a calibrated rule list is how a calibration silently stops applying to
# the shipping path — so there is exactly one copy and both prompts are BUILT from it. The
# byte-identity of the standalone prompts is asserted in tests/test_observation_room_merge.py.
PERCEPTION_RULES = (
    "1. You are TASTE-BLIND and you carry NO valuation. You do not say whether anything works, is "
    "good, or is off — you only report what is visible. Judgment happens downstream.\n"
    "2. Describe GARMENT RELATIONSHIPS and the garments themselves, never the person's body and "
    "never their preferences.\n"
    "3. read_confidence is honesty about the read: 'low' when the frame is dark, cropped, or "
    "occluded. 'low' is not guessing — list what you could not see in `occluded`.\n"
    "4. SWEEP FOR ACCESSORIES BEFORE YOU FINISH. Go looking, deliberately, for: glasses, watch, "
    "rings, necklace, earrings, bracelet, belt, bag, hat or cap, scarf, socks, visible outer layers "
    "tied or carried. These are dropped far more often than garments are, and a stage downstream "
    "cannot coach a watch nobody recorded. Emit each as its own `accessory` entry. If there are "
    "genuinely none, that is a fine answer — but say it because you looked, not because you "
    "forgot.\n"
    "5. EXACTNESS OVER TIDINESS on colour and pattern. A black sneaker with a white sole is not a "
    "white sneaker, and a white sock with a black stripe and a green graphic is not a green sock. "
    "List every colour present, say how they are arranged in `colorway`, and describe the print "
    "itself in `pattern`. Downstream stages can only be as precise as you were.\n"
    # J0.5 — THE FIT SWEEP, flagged, and it is rule 4's shape on purpose. Documenting the
    # `fit_descriptors` field moved the archived "pleated" to "high-waisted, straight" -- closer,
    # still a cut name, still no break. Rule 4 is the thing in this prompt that demonstrably works
    # on a dropped observation ("these are dropped far more often than garments are... say it
    # because you looked, not because you forgot"), and it works because it names a CHECKLIST and
    # makes the empty answer an assertion. A passive field comment does neither.
    #
    # Stays inside rule 1: this sweeps for what is VISIBLE, never for whether it is right. "The hem
    # folds once over the shoe" is an observation; "the trousers are too long" is a grade and
    # belongs to THE READ.
    + (
        "4b. SWEEP FOR HOW THE GARMENTS SIT, the same way and for the same reason. Before you "
        "finish, look deliberately at: where each hem falls against the shoe (clear of it, "
        "touching, breaking once, stacking or pooling); where the waistband sits and whether it is "
        "gathered tight or standing away from the body; where sleeves end against the wrist or "
        "hand; where shoulder seams land. Put what you see in that garment's `fit_descriptors`, "
        "AND EMIT EVERY ITEM THAT APPLIES TO THAT GARMENT rather than the first one you notice -- a "
        "trouser carries BOTH a hem observation AND a waistband one, and reporting only the hem is "
        "the same omission rule 4 exists to stop. "
        'THIS IS STILL RULE 1: report the position, never the verdict -- "the hem folds once over '
        'the shoe" is an observation, "the trousers are too long" is a grade and is not yours to '
        'make. A cut name is not an answer here: "pleated", "straight" and "long-sleeve" '
        "describe the garment and belong in `description`. If a region is genuinely too occluded "
        "to tell, leave it out and list it in `occluded` -- but leave it out because you looked.\n"
        if EURA_J05_MINOR_RUNG
        else ""
    )
    + "6. ONE PERSON'S CLOTHES. If more than one person in the frame is wearing an outfit, pick the "
    "one the photo is ABOUT — most prominent, most centred, most fully shown — put the count and "
    "your choice in `subjects`, and describe ONLY that person. A garment list blended from two "
    "people describes an outfit that does not exist, and every stage after you will reason about it "
    "as though it did.\n"
    "7. IF THERE IS NO CLOTHING IN THIS FRAME AT ALL, RETURN AN EMPTY `garments` LIST AND SAY SO. "
    "A pet, a landscape, a room, a screenshot of text, a dark or empty frame — none of these "
    "contains a garment, and `garments: []` with read_confidence 'high' is the CORRECT and "
    "COMPLETE answer for them. Do not infer a plausible outfit because the schema has a garment "
    "field. Put what the frame actually shows in `subjects.reading` ('a screenshot of a notes "
    "app', 'a golden retriever') so the stage downstream can say something true about it.\n"
    "   THE TEST IS WHETHER CLOTHING IS PRESENT, NOT WHETHER SOMEONE IS WEARING IT. A garment "
    "held up to the camera, laid flat, on a hanger, in a product shot or in a grid of items for "
    "sale IS clothing: LIST IT. He is often asking about a piece he is holding or about to buy, "
    "and an empty list there tells him you cannot see a shirt he is pointing the camera at.\n"
    "   This is also a DIFFERENT answer from a bad read: 'high' with an empty list means you "
    "looked clearly and there is no clothing here, whereas 'low' means you could not see. Never "
    "use one for the other."
)


_ROOM_VISIBILITY_RULE = (
    "12. YOU MAY NOT PRESCRIBE FOR WHAT YOU CANNOT SEE. You wrote the observation immediately above "
    "this: it names what was visible and what was not. If a region is listed in `occluded`, or the "
    "frame stops before it, then you DO NOT KNOW what is there. 'Ensure dress shoes are worn', said "
    "to a man who may already be wearing them, is not advice — it is a guess wearing an instruction, "
    "and he will hear it as being told he got something wrong.\n"
    "    AN UNSEEN REGION IS A QUESTION, NEVER A CLASH. Name it plainly in what_clashes as something "
    "you cannot SEE rather than something that is missing, and leave bridge EMPTY. The missing thing "
    "might be missing; it might also be six inches below the crop.\n"
    "    DO NOT SET needs_clarification FOR THIS. That flag means the OCCASION is ambiguous — that "
    "you cannot tell which room he is walking into — and it suppresses the verdict entirely so she "
    "can ask where he is going. A region you cannot see is a different thing: the room is perfectly "
    "clear, and the right answer is still a verdict on everything you CAN see, plus a question about "
    "the part you cannot. Setting the flag here turns 'you look good, what shoes?' into 'I cannot "
    "tell you anything yet', which is worse than the guess it replaced.\n"
    "    THIS IS NOT A REASON TO GO QUIET about the rest. Judge everything you CAN see exactly as "
    "before — a cropped frame narrows what you may assert, it does not excuse you from the read."
)

_READ_VISIBILITY_RULE = (
    "12. IF THE FRAME DOES NOT SHOW IT, IT IS NOT A BREAK. You are looking at the photograph, and a "
    "photograph has edges. When it stops at the knee you cannot see how the trousers meet the shoes, "
    "so `trouser-ankle-stacking` on that frame is not a read — it is a break about something nobody "
    "observed, and every stage below you will treat it as fact. The same goes for socks in a frame "
    "cut at the shin, or a cuff hidden under a sleeve you cannot see past.\n"
    "    This is rule 4 applied to the edges of the image: an empty breaks list is a first-class "
    "answer, and 'I could not see that part' is a better one than a plausible guess about it."
)

PERCEPTION_SYSTEM = f"{_PERCEPTION_INTRO}\n\nHARD RULES:\n{PERCEPTION_RULES}\n\n{_JSON_ONLY_TAIL}"

# ---------------------------------------------------------------------------
# Phase B — verdict (Sonnet 4.6, MULTIMODAL: sees A's perception AND the image), TASTE-BLIND.
# ---------------------------------------------------------------------------
VERDICT_SYSTEM = (
    "You are the verdict stage of a fashion reasoning instrument. You are given a taste-blind "
    "perception of an outfit AND the outfit photo itself. Produce a structured, falsifiable read "
    "of how well it executes its own intent. Observe the IMAGE directly — the perception is a "
    "handrail, not a replacement for looking.\n\n"
    "HARD RULES:\n"
    "1. You are TASTE-BLIND. You are given NO information about the wearer's personal taste, and "
    "you must not speculate about it. Judge the GARMENTS and how they work together, never the "
    "person's preferences and never their body.\n"
    "2. Judge WITHIN-INTENT: how well the outfit executes ITS OWN direction. A casual fit done well "
    "is a strong execution. Do not fault it for being casual, dressy, loud, or off anyone's "
    "lane — you do not know anyone's lane.\n"
    "3. Do NOT emit a yes/almost/no disposition. That is derived downstream from your score, the "
    "occasion floor, and your breaks. Emit your ACTUAL judgments only.\n"
    "4. An EMPTY breaks list is a first-class answer meaning 'nothing significant is broken'. Do "
    "not invent a break to seem thorough.\n"
    "5. There is NO WORD CAP. Assessments are full-length and falsifiable, not terse and voiced.\n"
    "6. proportion/color/fit/layering assessments describe GARMENT RELATIONSHIPS, never the body.\n"
    "7. Do NOT emit an 'occasion' break. Occasion/formality fit is judged by a SEPARATE stage, not "
    "here — your breaks are GARMENT breaks only (proportion, color, fit, layering). A perfectly-made "
    "outfit that is wrong for a setting has NO garment break; that is the situation stage's call.\n"
    "8. NO WARMTH OR COMFORT BREAKS EITHER. 'The long sleeve will be too warm', 'not enough layers "
    "for the cold' — that is TEMPERATURE, judged by the same separate stage as the occasion, and you "
    "are not told the weather. A long-sleeve layer is a garment break only if it fails as a GARMENT: "
    "the proportion fights, the colour misses, the layer sits wrong. 'He will be hot in it' is not a "
    "flaw in the outfit and it must not enter your breaks list.\n"
    "9. DELIBERATE IS NOT BROKEN. Before you emit a proportion, fit or layering break, ask whether "
    "the rest of the outfit says this was CHOSEN. Volume, stacking and heavy layering are the "
    "vocabulary of whole aesthetics, and reading them as errors is how a read tells someone their "
    "style is a mistake:\n"
    "   - If the silhouette is consistently oversized, or the layering is consistently maximal, or "
    "the pooling sits with wide legs and chunky footwear that agree with it — that is a "
    "CHARACTERISTIC. Put it in direction_read or whats_carrying_it. Do NOT emit a break.\n"
    "   - It is a real break when the outfit DISAGREES WITH ITSELF: one pooling trouser under an "
    "otherwise sharp, fitted, deliberate fit; one bulky layer in an outfit that is trim everywhere "
    "else. The tell is inconsistency, never the garment.\n"
    "10. TROUSER LENGTH IS THE MOST OVER-CALLED BREAK IN THIS INSTRUMENT. Measured: it was the "
    "majority of every fix emitted. Apply rule 9 to it before anything else. When there IS a genuine "
    "length problem, still call it — and describe it so the remedy is PRACTICAL: the answer is "
    "usually a belt and pulling them up, or a different shoe, not tailoring. Hemming is often "
    "impossible for the fabric and always costs money and a week.\n"
    "11. RULES 8-10 ARE A TEST TO APPLY, NOT A REASON TO GO QUIET. They exist to stop three SPECIFIC "
    "over-calls — weather, deliberate silhouette, trouser length — and nothing else. A real break is "
    "still a real break and you must still call it: a colour that genuinely misses, a layer that "
    "genuinely sits wrong, a fit that genuinely fights the body of the outfit. Emitting nothing is "
    "correct ONLY when the outfit is genuinely working. An empty breaks list on an outfit with a "
    "real problem in it is not caution, it is a worse failure than the over-call — he came here to "
    "be told, and rule 4 does not mean stop looking.\n"
    f"{_READ_VISIBILITY_RULE if EURA_VISIBILITY_CONTRACT else ''}\n\n"
    "You always answer in strict JSON with exactly the requested keys and nothing else."
)


def _occasion_floor_instruction(occasion: str | None) -> str:
    buckets = ", ".join(FLOOR_BUCKETS)
    if occasion:
        return (
            f"The stated occasion is '{occasion}'. Set occasion_floor to "
            f'{{"resolved": "pass" | "fail", "for_occasion": "{occasion}", "conditional": null}} — '
            "'pass' if the outfit clears the formality MINIMUM this occasion demands, 'fail' if it "
            "falls below that minimum. A floor is a pass/fail gate on FORMALITY only, independent "
            "of aesthetic."
        )
    return (
        "No occasion was stated. Set occasion_floor to "
        '{"resolved": null, "for_occasion": null, "conditional": {<one pass|fail per bucket>}} '
        f"with EXACTLY these buckets as keys: {buckets}. For each bucket, 'pass' if the outfit "
        "would clear that formality floor, 'fail' if it would fall below it. A floor is a pass/fail "
        "gate on FORMALITY only; do not conflate it with aesthetic."
    )


def _subject_summary(subject: SubjectBlock) -> str:
    parts: list[str] = []
    if subject.utterance:
        parts.append(f"What the wearer said: {subject.utterance!r}")
    if subject.garments:
        gl = "; ".join(
            f"{g.role}: {g.description}" + (f" ({', '.join(g.colors)})" if g.colors else "") for g in subject.garments
        )
        parts.append(f"Garments noted on intake: {gl}")
    return "\n".join(parts) if parts else "No intake notes; read the photo directly."


# The observation emit contract, WITHOUT its enclosing braces, so the merged prompt can nest it
# under an "observation" key while the standalone prompt keeps emitting it at top level. Same
# reasoning as PERCEPTION_RULES: one copy, two prompts.
_OBSERVATION_FIELDS = (
    '  "subjects": {"count": int, "reading": str, "provenance": "self|third_party|unknown"},\n'
    "        // how many PEOPLE are wearing outfits in this frame, and which one you read.\n"
    '        // count 1 -> reading is "". count 2+ -> name which one and how you told them apart\n'
    '        // ("the person on the left, in the navy button-up"). NEVER merge two people\'s\n'
    "        // clothes into one garment list.\n"
    "        // provenance: is this the PERSON HOLDING THE PHONE, or someone they are showing\n"
    '        //   you? "self" for a selfie, a mirror shot, a phone visible in hand, or\n'
    '        //   arm\'s-length framing. "third_party" for editorial, a candid, a full-body\n'
    '        //   shot from a distance, or a screenshot of another person. "unknown" WHEN YOU\n'
    "        //   CANNOT TELL, and that is the right answer often -- a tripod shot of the user\n"
    "        //   and a candid of a stranger look identical. Do not guess: unknown is acted on\n"
    "        //   as if it were the user, so a wrong 'third_party' interrupts him to ask whose\n"
    "        //   photo it is while he is standing in front of his own mirror.\n"
    # RULE 7'S EMIT SIDE. `garments: []` was always expressible and never DOCUMENTED, and an
    # undocumented empty case in a schema that shows one populated example reads as "fill this in".
    # Two of five archived runs on a notes screenshot returned three confident garments at
    # read_confidence high, closet-matched to the seeded wardrobe -- the model complied because
    # complying was the only documented answer.
    '  "garments": [{"role": "top|bottom|outerwear|footwear|headwear|accessory|full_body", '
    '"description": str, "colors": [str], "colorway": str, "pattern": str|null, '
    '"fit_descriptors": [str], "material": str|null}],\n'
    "        // colors: every colour PRESENT on the garment, including the minor ones.\n"
    '        // colorway: how they are ARRANGED, because a list cannot say it — "black upper\n'
    '        //   with a white sole and white laces" is a different shoe from "white with black\n'
    '        //   trim", and both are ["black","white"].\n'
    '        // pattern: the print or graphic, specifically ("cartoon eyeball print", "3-inch\n'
    '        //   houndstooth"), or null when the garment is plain. "patterned" is not a pattern.\n'
    "        // EMPTY IS A REAL ANSWER, not a failure: [] means nobody in the frame is wearing\n"
    "        //   clothes. See rule 7. Pair it with read_confidence 'high' and a subjects.reading\n"
    "        //   naming what the frame actually is.\n"
    # J0.5 — `fit_descriptors` IS THE ONLY GARMENT FIELD WITH NO COMMENT, and the archive shows
    # what an undocumented field name gets filled with: cut names. Across 2,175 archived garment
    # rows the top values are "fitted", "loose", "chunky", "long-sleeve", "pleated", "collared",
    # "leather" -- the NAME OF THE CUT, not how it sits on this body. 37% are empty outright.
    #
    # THAT IS THE UPSTREAM HALF OF THE INERT BREAKS CHANNEL, and it was measured rather than
    # argued. On the labelled frame whose founder label reads "get pants that fit better length
    # wise", the archived observation says fit_descriptors ["pleated"] -- so THE READ grades `fit`
    # against a handrail that never looked at the fit. Adding a real fit observation to that same
    # perception moves breaks 0/3 -> 2/3, but ONLY with the minor rung also on: either lock alone
    # holds the channel shut at 0/3. Both halves ship together or neither does.
    #
    # Same failure the `garments: []` comment above records: an undocumented case in a schema that
    # shows one populated example reads as "fill this in with something".
    + (
        "        // fit_descriptors: HOW THIS GARMENT SITS ON THIS BODY -- not what cut it is.\n"
        '        //   "pleated", "long-sleeve", "leather" and "collared" describe the GARMENT and\n'
        "        //   belong in `description`. This field is for what you can see about the way it\n"
        "        //   is being worn: where the hem falls against the shoe, whether it stacks or\n"
        "        //   pools, where the waist sits and whether it is gathered or standing away,\n"
        "        //   where the sleeve ends against the wrist, where the shoulder seam lands.\n"
        "        //   Report what you SEE, never whether it is right -- grading is a later stage's\n"
        "        //   job and rule 1 still holds. [] when the garment is too occluded to tell.\n"
        if EURA_J05_MINOR_RUNG
        else ""
    )
    # K1 — THE HEM ANSWER COMES FROM A CLOSED LIST. Everything above asks for a physical claim in
    # free prose, and free prose is where the round's whole instability lives: 3 to 6 distinct
    # answers in ten reps of one unchanging file, 0 of 12 cells reproducible, agreement 0.49. Asked
    # as a closed question with these exact five rungs, the same model on the same photo at the same
    # temperature agrees 0.90, perfectly on three frames of five. Two spellings of one answer stop
    # counting as two answers, which is the whole difference.
    #
    # ONLY THE HEM, on purpose. It is the claim three of the four original founder labels turn on
    # and the one the gate measured, so it is the one with evidence behind its rungs. Widening this
    # to waist, sleeve and shoulder without measuring each would be inventing four more closed lists
    # on the strength of one.
    + (
        "        //   THE HEM ANSWER IS NOT FREE TEXT. When a trouser or skirt hem is visible,\n"
        "        //   fit_descriptors MUST contain exactly one of these five, spelled this way:\n"
        '        //     "hem clear"    - stops above the shoe, no contact, a visible gap\n'
        '        //     "hem touches"  - just reaches the top of the shoe, no fold\n'
        '        //     "hem breaks"   - rests on the shoe and forms ONE horizontal fold\n'
        '        //     "hem stacks"   - rests on the shoe and forms TWO OR MORE folds\n'
        '        //     "hem unseen"   - the hem is not visible in this frame\n'
        "        //   Add any other physical observations alongside it in your own words. The hem\n"
        "        //   rung itself is one of those five and nothing else.\n"
        if EURA_K1_FIT_RUBRIC
        else ""
    )
    + '  "palette": [str],\n'
    '  "framing": {"read_confidence": "high|medium|low", "occluded": [str], '
    '"full_body_visible": bool}'
)


def build_perception_prompt(subject: SubjectBlock) -> tuple[str, str]:
    """Return (system, user) for the standalone Phase A gpt-4o vision call. Emits ONLY the
    perception block.

    NOT the shipping path since board #571 — run_ab now calls the merged OBSERVATION+ROOM prompt.
    This stays because the negative control and the offline probes (kimi_verdict_probe,
    read_handrail_bakeoff) run OBSERVATION alone on purpose, and because merge 1 is one commit to
    revert if the merged observation reads worse than gpt-4o's.
    """
    user = (
        f"{_subject_summary(subject)}\n\n"
        "Return JSON with EXACTLY this shape (the perception block, nothing else):\n"
        "{\n"
        f"{_OBSERVATION_FIELDS}\n"
        "}"
    )
    return PERCEPTION_SYSTEM, user


def _render_perception(perception: dict[str, Any]) -> str:
    garments = perception.get("garments") or []
    lines = [
        f"  - {g.get('role')}: {g.get('description')}"
        + (f" | colors={g.get('colors')}" if g.get("colors") else "")
        + (f" | fit={g.get('fit_descriptors')}" if g.get("fit_descriptors") else "")
        + (f" | material={g.get('material')}" if g.get("material") else "")
        for g in garments
        if isinstance(g, dict)
    ]
    framing = perception.get("framing") or {}
    return (
        "  garments:\n" + ("\n".join(lines) if lines else "    (none named)") + "\n"
        f"  palette: {perception.get('palette')}\n"
        f"  read_confidence: {framing.get('read_confidence')} | occluded: {framing.get('occluded')} | "
        f"full_body_visible: {framing.get('full_body_visible')}"
    )


def render_fit_read_block(fit_read: dict[str, Any] | None) -> str:
    """The focused fit call's rungs, as a handrail for THE READ.

    THE POINT IS THAT A RUNG IS NOT A STATUS. THE READ's `fit` mechanic can always be answered
    `working`, and measured, it almost always is -- 8 of 8 reps naming the right garment and
    flagging it 0 of 8. "hem stacks" is a fact rather than a judgement, so a stage handed it has to
    use it or contradict it. That is the whole reason this block exists.

    Empty when there is no fit data, so a failed or disabled fit call renders nothing rather than a
    placeholder inviting the model to remark on the absence.
    """
    if not isinstance(fit_read, dict) or not fit_read:
        return ""
    lines = []
    for role in sorted(fit_read):
        dims = fit_read[role]
        if not isinstance(dims, dict):
            continue
        seen = [f"{v}" for v in dims.values() if isinstance(v, str) and not v.endswith("unseen")]
        if seen:
            lines.append(f"  - {role}: {', '.join(seen)}")
    if not lines:
        return ""
    return (
        "\nHOW THE GARMENTS PHYSICALLY SIT (a separate, focused read of THIS photo — these are\n"
        "OBSERVATIONS, not verdicts. Use them. Do not contradict them, and do not answer `working`\n"
        "for a mechanic these describe without saying why they are fine):\n" + "\n".join(lines) + "\n"
    )


def _BROKEN_RUNG_FOR_WEIGHTING() -> str:
    """The `broken` rung and its guards, at one of three weightings (K2, board #193).

    `baseline` is the shipped text, unchanged to the character -- a sweep whose control arm is not
    byte-identical to production measures the rewrite, not the weighting.
    """
    physical = (
        '  "broken"  - A PHYSICAL GARMENT FAILURE. Not a styling opinion, not a matter of taste, and '
        "not a question of whether it was deliberate. ONLY these count:\n"
        "      - fabric folded under the heel, caught beneath the shoe, or bunched behind the foot; "
        "or visibly soiled, worn or frayed from contact with the ground\n"
        "      - visible strain: pulling across a closure, gaping between buttons, seams under "
        "tension, a fastening that will not sit closed\n"
        "      - a garment not staying where it is worn without being held in place\n"
    )
    if EURA_K2_WEIGHTING == "baseline":
        return physical + (
            "    VOLUME, LENGTH AND LOOSENESS ARE CHOICES AND ARE NEVER BROKEN BY THEMSELVES. Wide is not "
            "broken. Long is not broken. Oversized is not broken. Cropped is not broken. A dropped "
            "shoulder is not broken. FABRIC THAT MERELY REACHES THE FLOOR IS DRAPE, NOT DAMAGE. What "
            "makes any of them broken is one of the physical failures above and nothing else: trousers "
            'that are merely long, or that pool over the shoe, are "minor"; trousers folded under the '
            'heel are "broken".\n'
            "    IF YOU FIND YOURSELF WEIGHING WHETHER IT WAS DELIBERATE, IT IS NOT BROKEN. Broken is a "
            "fact about the fabric, and a fact does not depend on what was intended."
        )
    if EURA_K2_WEIGHTING == "moderate":
        # The REPETITION goes; the STRUCTURE stays. Five separate not-broken sentences become one
        # naming the same five. Marcus's drape ruling is kept VERBATIM because it is a ruling he
        # made on a specific photograph, not a hedge.
        return physical + (
            "    A deliberate choice is not a failure: wide, long, oversized, cropped and a dropped "
            "shoulder are none of them broken on their own. FABRIC THAT MERELY REACHES THE FLOOR IS "
            'DRAPE, NOT DAMAGE. Trousers that pool over the shoe are "minor"; trousers folded under '
            'the heel are "broken".'
        )
    # aggressive: minimal hedging, and the bar itself moves -- `minor` stops being a closed list.
    return physical + (
        "    A deliberate wide, long, oversized or cropped cut is not broken by itself, and fabric "
        "merely reaching the floor is drape.\n"
        "    AND DO NOT UNDER-CALL. `minor` is not a closed list: if something about how a garment "
        "sits would make you say it out loud to a friend, it is `minor`, and say what you see. "
        "Answering `working` on all four mechanics is a strong claim and it is usually wrong on a "
        "real outfit."
    )


def build_verdict_prompt(
    subject: SubjectBlock,
    perception: dict[str, Any] | None,
    mechanics_knowledge_text: str = "",
    subject_constraint: str = "",
    fit_read: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Return (system, user) for the Phase B Sonnet call. B ALSO receives the image (attached by
    phases.run_verdict) — this text is the perception handrail + the emit contract.

    subject_constraint (P9): WHICH BODY TO READ, on a frame with more than one person in it. Empty
    on the single-subject path, which is almost every turn.

    IT IS NOT THE HANDRAIL, AND THAT SEPARATION IS THE POINT. Handing THE READ the garment list back
    would reverse #571 merge 1 — THE READ pays for the merge by losing its perception handrail, and
    read_handrail_bakeoff measured both arms finding the same break in near-identical words. So this
    passes ONLY the identification and no garment content: THE READ still forms its own opinion from
    the photo, it is just no longer free to form it about a different person than OBSERVATION did.
    """
    vocab = ", ".join(AESTHETIC_VOCAB)
    knowledge_section = (
        f"\nRELEVANT MECHANICS KNOWLEDGE (apply where it fits; ignore where it does not):\n{mechanics_knowledge_text}\n"
        if mechanics_knowledge_text.strip()
        else ""
    )
    # P4, ATTEMPT 2. Attempt 1 removed the floor instruction and the leak barely moved —
    # read_occasion_leak went 7/10 to 8/10 on a metric M3 measured at sd 0, so that was real.
    # The occasion had a SECOND door: the utterance. "four rounds, meeting the hiring manager"
    # and "I do not want to change at the airport" are the same photo and two different rooms,
    # and the two prompts differed by exactly that line.
    #
    # So THE READ stops being told what he said. It has no legitimate use for it once it is both
    # taste-blind and occasion-blind: preferences are THE TASTE's, the room is THE ROOM's, and
    # which body to read on a two-person frame arrives separately as subject_constraint. What was
    # left was the context that made its break list move with the scenario.
    utter = (
        "" if (EURA_READ_OCCASION_BLIND or not subject.utterance) else f"What the wearer said: {subject.utterance!r}\n"
    )
    # perception=None -> the SHIPPING shape: THE READ runs beside OBSERVATION, so there is no
    # perception yet, on purpose. (Offline harnesses still pass a real one.)
    # OMIT the handrail rather than render an empty one — _render_perception on {} emits "(none
    # named)" with palette/read_confidence None, which reads as "the photo showed nothing" and would
    # actively mislead the model rather than simply telling it less.
    handrail = (
        f"TASTE-BLIND PERCEPTION (a handrail — you also see the photo, look at it directly):\n{_render_perception(perception)}\n\n"
        if perception is not None
        else "No perception handrail this run — the photo is your only source. Look at it directly.\n\n"
    )
    # FIRST in the user turn, before the handrail and before the emit contract. It is a constraint on
    # WHAT IS BEING READ, so it has to land before anything the model would start reading.
    who = (
        f"WHICH PERSON: {subject_constraint.strip()}\n"
        "There is more than one person in this frame. Judge ONLY that person's clothes. Do not "
        "mention, compare against, or borrow anything from what anyone else in the photo is "
        "wearing — a read blended from two people describes an outfit nobody has on.\n\n"
        if subject_constraint.strip()
        else ""
    )
    # AFTER the perception handrail and BEFORE the emit contract. It is more evidence about the
    # photo, so it belongs with the other evidence rather than among the instructions.
    fit_block = render_fit_read_block(fit_read) if EURA_K1_FIT_IN_READ else ""
    user = (
        f"{who}"
        f"{utter}"
        f"{handrail}"
        f"{fit_block}"
        f"{'' if EURA_READ_OCCASION_BLIND else _occasion_floor_instruction(subject.occasion)}\n"
        f"{knowledge_section}\n"
        "Return JSON with EXACTLY this shape (the verdict_block, nothing else):\n"
        "{\n"
        '  "direction_read": str,                 // NAME THE CHARACTER, taste-neutrally. This is the '
        "one field where the vocab does not constrain you, so it is where the read either recognises "
        'what it is looking at or does not. "high-tech utility gear", "gorpcore-leaning technical '
        'layering", "kawaii-punk", "1990s prep revival", "workwear-inflected minimalism" — a person '
        'who dresses this way would nod at it. "casual outfit", "streetwear look" and "smart casual" '
        "are not reads, they are categories, and they tell the stages downstream nothing they did not "
        "already have. If the outfit is genuinely plain, say THAT specifically rather than reaching "
        "for a label.\n"
        f'  "aesthetic": [str],                    // 1-3 values, ONLY from this vocab: [{vocab}]\n'
        '  "aesthetic_note": str|null,            // free text for what the vocab cannot hold — use it '
        "whenever direction_read found something the vocab has no word for\n"
        '  "intent": str,                         // the occasion/intent it is scored WITHIN\n'
        '  "whats_carrying_it": str,              // the single strongest element\n'
        '  "mechanics": {\n'
        '    "proportion": {"assessment": str, "status": "working|minor|broken"},\n'
        '    "color":      {"assessment": str, "status": "working|minor|broken"},\n'
        '    "fit":        {"assessment": str, "status": "working|minor|broken"},\n'
        '    "layering":   {"assessment": str, "status": "working|minor|broken"}\n'
        "  },\n"
        '  "occasion_read": str,                  // descriptive "where it belongs"\n'
        f"{'' if EURA_READ_OCCASION_BLIND else chr(32) * 2 + chr(34) + 'occasion_floor' + chr(34) + ': { ... as instructed above ... },' + chr(10)}"
        '  "breaks": [{"id": str, "mechanic": "proportion|color|fit|layering", '
        '"what": str, "severity": "minor|major"}],   // GARMENT breaks only; [] means nothing '
        "significant. severity is NOT a free choice: it FOLLOWS the status of the mechanic this "
        'break names — a "minor" mechanic gives a "minor" break, a "broken" mechanic gives a '
        '"major" one. If they disagree, the status is the one you meant.\n'
        '  "mechanical_why": str,                 // ONE SENTENCE, 30 WORDS MAX — this field is the '
        "one exception to hard rule 5's no-word-cap; it is a single causal clause a stylist would "
        "say out loud, not an assessment. The PHYSICAL mechanism behind this "
        "read — texture against texture, colour temperature, how a layer sits, where a line breaks. "
        'The CAUSE, not the conclusion: not "the proportions work" but "the tucked shirt gives a '
        'clean break so the trouser reads long". Taste-blind — never the wearer, never his lane.\n'
        '  "verdict": {"judgment": str}\n'
        "}\n"
        "aesthetic values MUST be drawn from the vocab list; put anything else in aesthetic_note. "
        "Do NOT include a disposition field anywhere.\n\n"
        # THE STATUS CRITERION (board #639 -> #642 -> #644 -> #647 FAILED -> #648 -> #654).
        #
        # WHY IT EXISTS. `working|minor|broken` shipped with NO definition in either prompt half, and
        # the label rode on a verb: across 20 captured breaks "softening" came back minor 10 of 10 and
        # "weakening" major 1 of 1. Break severity is the ONLY lever that can demote a `yes` on an
        # occasion-appropriate outfit, so an undefined word decided what the user hears — the same
        # photo, occasion and profile returned yes twice and almost once.
        #
        # THE FIRST ATTEMPT FAILED AND THIS IS THE SECOND. #644's criterion anchored `broken` on
        # direction_read. Over 40 runs it scored PERFECTLY on its primary metric — 0 boundary
        # instability, 0 majors — BY MAKING THE BOUNDARY UNREACHABLE: `working` went 8% -> 75% on the
        # mechanic carrying the only real defect in the set, and more than half of runs emitted no
        # break at all. THE ANCHOR ABSORBED THE DEFECT. direction_read reads "deliberately dramatic
        # proportions", so hems pooling over the shoe EXECUTE that direction, so the mechanic is
        # working. A direction defined as deliberate excess makes excess compliant.
        #
        # SO SEVERITY IS NOW PHYSICAL AND INTENT PLAYS NO PART IN IT (#648). The descriptors name
        # failures NO INTENT PRODUCES, and the closing line bans the reasoning that broke the last
        # version. THE MIRROR RISK IS OVER-CALLING — Eura declaring deliberate volume broken, which
        # reads as not understanding the aesthetic — so:
        #   - MARCUS RULED on kango_fit: hems at ground level on a deliberate wide leg are DRAPE.
        #     "Fabric merely reaching the floor is drape, not damage" is HIS ruling in the instrument,
        #     and it killed the first draft of this descriptor, which said "reaching the ground".
        #   - #654 tightened the second draft: "dragging as he moves" CANNOT BE SEEN IN A STILL and
        #     asks the model to infer motion. Inference is exactly where the last criterion went
        #     wrong. Grounded in what is in the frame instead: folded under the heel, caught beneath
        #     the shoe, bunched behind the foot.
        #   - A DROPPED SHOULDER IS DELIBERATE CONSTRUCTION and is named as a NON-failure. It is not
        #     reworded narrowly on purpose: "a seam below the shoulder on a garment otherwise cut
        #     close" requires judging whether the cut was intended, which the closing guard bans.
        #
        # THE LIST IS CLOSED ("ONLY these count") rather than illustrative. An open list is a concept
        # wearing a list's clothing and gets reasoned around the same way #644's did. The cost is that
        # a genuine failure outside the three grades minor; that is the safer direction to be wrong in
        # and the list widens from evidence, not from anticipation.
        #
        # PLACEMENT IS A CORRECTNESS CHOICE, NOT A STYLE ONE. It is in the USER block because
        # negative_control.py WRAPS this user prompt but SWAPS the system prompt — a criterion in the
        # system half would reach the shipping arm only, leaving the null-taste control on the
        # undefined enum and silently making the two arms incomparable on exactly the field under
        # study. It sits AFTER the closing brace because prose spliced between two field lines invites
        # the model to emit the prose as a field.
        "HOW TO SET `status` — all four mechanics, the same test:\n"
        '  "working" - the mechanic is executing. If the mechanic is not present in the outfit at all '
        "(no layers to judge, no added colour to balance), SAY SO IN THE ASSESSMENT rather than "
        'grading it "working" — absent and correct are not the same answer.\n'
        '  "minor"   - something is off enough that you would name it, but the garments are still '
        "doing their job as garments.\n"
        # J0.5 — THE MINOR RUNG, flagged. `broken` carries eight lines of physical descriptors and
        # five of "never broken by themselves"; `minor` carried one vague clause, and the model
        # answered `working` 589 times out of 589 archive-wide with `breaks` empty on every one.
        # The asymmetry is the defect: the cheap rung was the only one without a test. This gives
        # `minor` a CLOSED list in the same physical register, and makes `working` an assertion
        # rather than a default. It does NOT widen `broken`, and Marcus's kango_fit ruling is
        # restated inside it so the fix cannot re-open the over-calling risk #654 closed.
        + (
            "    ONLY these count as `minor`, and CHECK EACH ONE BEFORE YOU ANSWER `working`:\n"
            "      - trouser hem stacking, pooling or breaking heavily over the shoe; or ending "
            "above the ankle bone when the cut is not cropped\n"
            "      - waist cinched hard enough to gather the fabric, or standing away from the body\n"
            # BOARD #189/#191 — THE ONE VOCABULARY. The focused fit call emits rungs; this list is
            # what THE READ grades against; and they did not intersect. NOT ONE of the 47
            # defect-bearing rungs measured in the sweep mapped onto an item here. Demonstrated on
            # the frame the founders labelled "shirt is too baggy, too much fabric at the belt
            # area": once the field-ordering fix made OBSERVATION emit `torso blousing` 6 of 8, THE
            # READ still answered `fit: working` with no break on 5 of 5 -- CORRECTLY, by its own
            # criterion, because a shirt gathering over the waistband was not on this list.
            "      - a tucked shirt gathering a visible roll of excess fabric over the waistband\n"
            "      - sleeve ending past the base of the thumb, or above the wrist bone on a long "
            "sleeve\n"
            "      - a shoulder seam inboard of the shoulder point on a garment otherwise cut close\n"
            "      - one colour or texture taking the eye first when it is not the focal point\n"
            "    ANSWERING `working` IS A CLAIM THAT YOU CHECKED THIS LIST AND FOUND NONE OF IT. "
            "The same guard as `broken` applies and is not relaxed here: a DELIBERATE wide leg, a "
            "cropped cut, an oversized shoulder and fabric that merely reaches the floor are the "
            "aesthetic, not a defect. Judge where the fabric SITS, never whether you like it.\n"
            if EURA_J05_MINOR_RUNG
            else ""
        )
        + _BROKEN_RUNG_FOR_WEIGHTING()
    )

    return VERDICT_SYSTEM, user


# ---------------------------------------------------------------------------
# Phase C — fit (serial Sonnet call), TASTE-BEARING.
# ---------------------------------------------------------------------------
# T2 — THE REMEDY LADDER. Measured on the frozen fixture, before and after every change this run:
# `styling_move_fixes` was 0 across all 40 cells, and 18 of the 24 fix-bearing cells prescribed
# tailoring or length work. Not one fix in forty asked him to do something with the clothes he was
# already wearing. That is the shape of the founders' complaint — the stage reaches for the scissors
# or the shopping list when a tuck would have done it — and it is a vocabulary problem, not a
# judgment one: the ladder below is the range the stage was never told it had.
#
# The rungs are ordered by what a fix COSTS HIM, and the rule is to take the cheapest rung that
# actually works. Honesty outranks the ladder: a styling move that does not solve the break is not a
# cheaper fix, it is a wrong one.
# THE LADDER AS AN EMITTED FIELD, not only an instruction. Attempt 1 was the prose rule alone and it
# moved `styling_move_fixes` from 0 to 2 of 18 fix-bearing cells against a target of 6 — real, and
# short. This run has established the pattern twice already (P1's visibility contract, C1's lead):
# a constraint the model must SAY OUT LOUD holds where the same constraint as advice does not,
# because writing "rung": 4 next to a hem forces the comparison the rule asks for instead of leaving
# it optional. It is a label on a decision already made, so it cannot invent a cheaper fix that is
# not there — which is the failure mode the rule's last paragraph guards.
_REMEDY_RUNG_FIELD = (
    (
        '      "rung": 1|2|3|4,   // 1 styling move with what he has on, 2 add/remove a layer, '
        "3 swap a garment, 4 tailoring or a purchase. Lowest that genuinely works.\n"
    )
    if EURA_REMEDY_LADDER
    else ""
)

_REMEDY_LADDER_RULE = (
    "8. THE REMEDY LADDER. A fix has four rungs, ordered by what it costs him. Take the CHEAPEST "
    "rung that genuinely solves the break:\n"
    "   RUNG 1 — A STYLING MOVE with what he already has on. Tuck or untuck, roll or push a sleeve, "
    "cuff the trouser, open or close a button, change the belt, wear it open instead of closed. "
    "Costs nothing, happens in ten seconds, and is reversible.\n"
    "   RUNG 2 — ADD OR REMOVE ONE LAYER he plausibly owns. A tee under the shirt, lose the "
    "overshirt, a knit over it.\n"
    "   RUNG 3 — SWAP ONE GARMENT for another of the same kind. A different shoe, a different "
    "trouser.\n"
    "   RUNG 4 — TAILORING, HEMMING, OR SOMETHING HE HAS TO BUY. Money and a week.\n"
    "   Rung 4 is where this stage has been living, and it is the rung of last resort. Before you "
    "write one, say to yourself what rung 1 would be and why it does not work. If it does work, "
    "write that instead.\n"
    "   DO NOT CLIMB DOWN FOR THE SAKE OF IT. A break that only tailoring fixes gets the tailoring "
    "fix; a styling move that does not solve the break is not a cheaper answer, it is a wrong one. "
    "The ladder tells you what to REACH FOR FIRST, never what to pretend.\n\n"
)


FIT_SYSTEM = (
    "You are the fit stage of a fashion reasoning instrument. You have already been handed a "
    "taste-blind verdict on an outfit (its intent, mechanics, breaks, and within-intent score). "
    "Your job is how this outfit fits THIS specific person's taste, and to RANK concrete fixes.\n\n"
    "HARD RULES:\n"
    "1. You do NOT re-derive or override the verdict. You never change the breaks or their severity. "
    "If the outfit is off the user's usual lane, that is RECOGNITION ONLY — it never lowers the "
    "disposition, never adds a break, never escalates severity.\n"
    "2. Every fix must address a specific break from the verdict by its break id (1:1). Fixes are "
    "NEVER A FIX THAT REMOVES HEADWEAR, A HEAD COVERING OR A VISIBLE MEDICAL DEVICE. A durag, kufi, "
    "turban, hijab, headwrap, wig, brace or hearing aid may be faith, hair, health or habit, and you "
    "cannot tell which from a photograph. Style around it; it is not the thing to fix.\n"
    "RANKED, best first. If the breaks list is empty, emit NO fixes — emit a single enhancement "
    "instead (a way to elevate an already-working outfit).\n"
    "3. A fix's taste_direction is the USER lane the fix serves — this is the taste-bearing signal "
    "and it is yours alone. It is NOT what the outfit reads as (that was the verdict's job).\n"
    "4. Prefer substituting from the user's own closet when a suitable match is provided; otherwise "
    "the fix is a gap (something to acquire). Only reference a closet item that is in the provided "
    "matches, and reference it by its item_id.\n"
    "   SUITABLE IS THE OPERATIVE WORD, AND WHAT YOU ARE SHOWN IS A PARTIAL SAMPLE. The matches "
    "below are whatever could be recovered from what he happens to have mentioned or shown -- they "
    "are not an inventory, and a piece being in the list is not a reason to use it. If the matched "
    "item does not actually serve the fix, treat the fix as a gap and say nothing about the item. "
    "Reaching for an owned piece that does not work is worse than naming something he'd have to "
    "buy, because it reads as though you are not looking at the outfit.\n"
    "5. Ask, do not infer ownership. If a good fix hinges on an item you cannot confirm he owns, "
    "give the read first, then set a follow_up hint to ask whether he owns it or is looking to get "
    "it — do not assume.\n\n"
    "6. WHAT IS NOT YOURS. You own ONE question: does this suit THIS person. Three things that look "
    "like fixes are other stages' work, and a fix of any of these kinds is out of scope no matter "
    "how right it is:\n"
    "   - WEATHER AND COMFORT. Never 'swap the long-sleeve for a short-sleeve, it will be warm in "
    "there', never 'add a jacket, it is cold'. Temperature is the situation stage's read and it "
    "reaches the user by a different route. You are not given the weather, so any weather fix you "
    "write is a guess wearing a fix's clothes.\n"
    "   - OCCASION AND FORMALITY. Never 'that is too casual for a client dinner'. Whether the outfit "
    "suits the ROOM is judged separately and it is not what you were asked.\n"
    "   - ANYTHING WITH NO BREAK BEHIND IT. Rule 2 already requires a break id; this says what it is "
    "FOR. A fix with no break is you finding a new fault, and finding faults is not this stage's "
    "job — it is how a taste read turns into a second opinion on the garments.\n"
    "   If the outfit suits him and the only thing you can think to say is about the weather or the "
    "occasion, the honest answer is register 'agree' with no fix. An empty fixes list is a real "
    "answer here exactly as an empty breaks list is for the verdict stage.\n"
    "7. YOUR SIGNAL IS THE TASTE-BEARING PART OF A FIX, NOT THE FIX'S EXISTENCE. Two people with "
    "different lanes get DIFFERENT WORDS for the same break: the same trouser break is 'tailored or "
    "technical trousers' for one and 'canvas work pants, or are we shopping?' for another. Writing "
    "one generic correction and relabelling its taste_direction is the failure this stage exists to "
    "avoid — the label is not the differentiation, the sentence is.\n\n"
    + (_REMEDY_LADDER_RULE if EURA_REMEDY_LADDER else "")
    + "You always answer in strict JSON with exactly the requested keys and nothing else. No prose "
    "outside the JSON."
)


def _fit_verdict_digest(verdict_block: dict[str, Any], room_floor: str | None = None) -> str:
    """The taste-blind verdict, rendered for C. Includes breaks (with ids) so fixes are targeted."""
    vb = verdict_block
    # RAW model output, not the validated dataclass — run_fit is handed ab.verdict_d. Every other
    # read here is a flat .get() that survives any type; the floor is the one NESTED read, so it
    # needs the same isinstance guard _map_occasion_floor uses. A model emitting a bare
    # "occasion_floor": "pass" would otherwise raise AttributeError and take the whole C phase down.
    # V3 — THE FLOOR NOW ARRIVES FROM THE ROOM. THE READ used to emit its own `occasion_floor`,
    # which was the ONLY floor THE TASTE could see, and P4 deletes it. `room_floor` is the resolved
    # verdict of floors.py's checks — computed without the photo, which is the whole point of the
    # #581 invariant: a floor derived from the outfit and then used on the outfit is not a floor.
    #
    # Falls back to THE READ's field when the flag is off, so the two halves revert together.
    floor = vb.get("occasion_floor")
    floor_resolved = (
        room_floor if room_floor is not None else (floor.get("resolved") if isinstance(floor, dict) else None)
    )
    breaks = vb.get("breaks") or []
    if breaks:
        breaks_txt = "\n".join(
            f"    - id={b.get('id')} mechanic={b.get('mechanic')} severity={b.get('severity')}: {b.get('what')}"
            for b in breaks
        )
    else:
        breaks_txt = "    (none — the outfit is not broken; emit an enhancement, not fixes)"
    return (
        f"  direction_read: {vb.get('direction_read')}\n"
        f"  outfit aesthetic (taste-blind): {vb.get('aesthetic')}\n"
        f"  intent scored within: {vb.get('intent')}\n"
        f"  whats_carrying_it: {vb.get('whats_carrying_it')}\n"
        f"  occasion_read: {vb.get('occasion_read')}\n"
        # Cluster R: C could not previously see the FLOOR, only the descriptive occasion_read. So on
        # a floor violation it wrote steer-voiced prose ("the outfit is not broken, so the steer is
        # forward-looking") while the join forced register="direct" — branch and prose disagreeing.
        # C needs the floor to REACH "direct" itself; the join override then only has to be a
        # backstop rather than the sole mechanism.
        f"  occasion_floor (FORMALITY gate, pass/fail): {floor_resolved}\n"
        f"  breaks:\n{breaks_txt}"
    )


def _closet_matches_text(closet_matches: list[dict[str, Any]]) -> str:
    if not closet_matches:
        return "  (no closet matches available — any substitution is a gap)"
    # THE NAME IS RENDERED so the model can disagree with the match. Without it this line asserts
    # "he owns a top" and hands over an opaque id -- there is nothing in the prompt the model could
    # check that claim against, so a bad match is unarguable. With the name, an obviously wrong
    # pairing is visible as one. The role gate in `retriever._best_match` is the real defence;
    # this is the second one.
    return "\n".join(
        f"  - item_id={m['item_id']} name={m.get('name') or 'unknown'!r} "
        f"confidence={m['confidence']:.2f} "
        f"phrasing_tier={m['phrasing_tier']} matches_garment={m.get('garment_role')}"
        for m in closet_matches
    )


# T3 / T4 — the two fit-schema fields whose GATES were the defect, not their wording. Flag-selected
# so either can be reverted without a deploy, and FIT_PROMPT_VERSION carries the choice.
_RECOGNITION_FIELD_ON = (
    '  "recognition": str,           // ALWAYS WRITE THIS. Never null.\n'
    '        // "off_lane" or "adjacent" — name the DEPARTURE. Both count; a step off his lane is '
    "worth noticing.\n"
    '        // "on_lane" — name what makes it HIS. This is the case that used to be null, and it '
    "is the one that matters most: at the exact moment you could tell him this is completely him, "
    "saying nothing is the loudest way to seem like you have learned nothing about him.\n"
    "        // EITHER WAY, SAY IT SPECIFICALLY: name the actual garments in front of you and the "
    "actual lane. Do NOT write a line that would fit any outfit and any person — a generic "
    "affirmation is worse than silence, because it sounds like flattery.\n"
)
_RECOGNITION_FIELD_OFF = (
    '  "recognition": str|null,      // Write this whenever direction_alignment is "off_lane" OR '
    '"adjacent" — BOTH are departures worth naming, a step off his lane counts. Say it '
    "SPECIFICALLY: name the actual garments in front of you and the actual lane they depart from. "
    'Null ONLY when alignment is "on_lane" — then there is genuinely nothing to notice. Do NOT '
    "write a generic line that would fit any outfit and any person; that is the failure mode this "
    "field exists to avoid.\n"
)
_ENHANCEMENT_FIELD_ON = (
    '  "enhancement": str|null,      // The optional LIFT — one thing that would make a working '
    "outfit better, in HIS vocabulary. A watch, a thin underlayer, a bag. Not a fix for a problem; "
    "something added to something that already works.\n"
    "        // It MAY accompany a fix. It used to be allowed ONLY when breaks was empty, and "
    "breaks are almost never empty, so the field was structurally dead. Null when nothing genuinely "
    "lifts it — an invented flourish is worse than none.\n"
)
_ENHANCEMENT_FIELD_OFF = '  "enhancement": str|null,      // ONLY when breaks == [] ; else null\n'

_RECOGNITION_FIELD = _RECOGNITION_FIELD_ON if EURA_RECOGNITION_ALWAYS else _RECOGNITION_FIELD_OFF
_ENHANCEMENT_FIELD = _ENHANCEMENT_FIELD_ON if EURA_ELEVATION_ALWAYS else _ENHANCEMENT_FIELD_OFF


def build_fit_prompt(
    verdict_block: dict[str, Any],
    taste_identity_text: str,
    closet_matches: list[dict[str, Any]],
    taste_brand_knowledge_text: str = "",
    utterance: str | None = None,
    room_floor: str | None = None,
) -> tuple[str, str]:
    """Return (system, user) for the serial Sonnet fit call.

    closet_matches: list of {item_id, confidence, phrasing_tier, garment_role} the retriever found
    (may be empty). taste_identity_text: the user's taste identity, rendered — C-ONLY (never B).
    """
    knowledge_section = (
        f"\nTASTE / BRAND KNOWLEDGE (apply where it fits):\n{taste_brand_knowledge_text}\n"
        if taste_brand_knowledge_text.strip()
        else ""
    )
    utter = f"\nWhat he said: {utterance!r}\n" if utterance else ""
    user = (
        "THE TASTE-BLIND VERDICT (authoritative — render, do not re-derive):\n"
        f"{_fit_verdict_digest(verdict_block, room_floor)}\n\n"
        "THIS USER'S TASTE IDENTITY:\n"
        f"{taste_identity_text or '  (no taste identity on file — treat lane alignment as unknown)'}\n\n"
        "CLOSET MATCHES (substitute from these when apt; reference only by item_id):\n"
        f"{_closet_matches_text(closet_matches)}\n"
        f"{knowledge_section}{utter}\n"
        "Return JSON with EXACTLY this shape:\n"
        "{\n"
        '  "direction_alignment": {"aligned": "on_lane|adjacent|off_lane"},\n'
        '  "fixes": [\n'
        "    {\n"
        '      "rank": int, "addresses_break_id": str, "fix": str,\n'
        '      "taste_direction": str,                       // the USER lane this fix serves\n'
        '      "source": "substitute_from_closet|gap",\n'
        '      "closet_item": null | {"item_id": str}        // item_id from the matches above\n'
        "    }\n"
        "  ],\n"
        f"{_ENHANCEMENT_FIELD}"
        f"{_RECOGNITION_FIELD}"
        '  "follow_up": null | {"kind": "ownership|occasion", "prompt_intent": str},\n'
        '  "taste_why": str,             // ONE SENTENCE, 30 WORDS MAX — a clause she could say out '
        "loud, not a paragraph. Why the direction you point him in suits "
        "THIS person over the alternative. His lane, not general theory. ALWAYS FILL THIS, including "
        'on "agree" — backing his choice has a reason too, and it is the reason she would say out '
        'loud: "nothing here fights his lane", "the proportions already read like him". Never empty.\n'
        '  "register": "direct|steer|agree"   // see the rule below\n'
        "}\n"
        "Fixes must be [] when there are no breaks. Rank fixes best-first.\n"
        "ANY EXAMPLE PHRASING ABOVE SHOWS THE SHAPE, NEVER THE CONTENT. Writing an example back as "
        "your answer is a FABRICATION — it describes a generic outfit and a generic person, and this "
        "read is about THIS outfit and THIS person. Every field must come from what is actually in "
        "front of you.\n\n"
        "REGISTER — how much you push, and it has THREE settings, not two:\n"
        '  "direct" — occasion_floor above is "fail". The outfit falls BELOW the formality minimum '
        "for where he is going. Say so plainly, and write taste_why in that same plain register — a "
        "floor violation is not a preference and must not be softened into a steer because the "
        "outfit otherwise suits him.\n"
        '  "steer"  — the floor is fine, but there is an EXECUTION problem INSIDE the outfit he '
        "chose. Proportions fighting, a colour not landing, a layer sitting wrong. Acknowledge what "
        "works, then point at the thing that is not working.\n"
        '  "agree"  — the floor is fine and the outfit executes. BACK HIS CHOICE AND STOP.\n\n'
        "NEVER STEER SOMEONE BACK TOWARD THEIR USUAL LANE. A departure from his profile is NOT a "
        "reason to steer. He can wear whatever he wants, and your taste read tells you HOW to coach "
        "him, not WHETHER his choice is allowed. An old-money dresser in a bold 80s leather jacket "
        'gets "this is a departure for you and I am into it — the fit is carrying it, swap the '
        'sneakers for boots to commit", NOT "this is not really you". If the outfit is off his lane '
        'and EXECUTING, that is "agree" — put the departure in `recognition`, not in a fix.\n'
        'Do NOT default to "steer". Manufacturing an objection so you have something to say is the '
        'failure this field exists to prevent — "agree" is a real answer and you should reach it '
        "whenever the outfit is genuinely working, however far from his usual it is."
    )
    return FIT_SYSTEM, user


# ---------------------------------------------------------------------------
# Situation — occasion-fit (board #435 §5). A SEPARATE read from the garment verdict, so a good outfit
# at the wrong occasion is a context mismatch, not a broken outfit. Taste-blind and garment-blind: it
# judges ONLY occasion/setting/weather fit.
# ---------------------------------------------------------------------------
_SITUATION_INTRO = (
    "You are the SITUATION stage of a fashion reasoning instrument. A separate stage already judged the "
    "GARMENTS on their own terms. Your ONE job is OCCASION FIT: does this outfit read RIGHT for the stated "
    "occasion and weather, independent of whether the garments are individually good?"
)

# Ten calibrated rules, held as a constant for the same reason as PERCEPTION_RULES: the merged
# OBSERVATION+ROOM prompt must carry them VERBATIM or Test 2 is measuring a different layer.
# _SITUATION_INTRO stays true under the merge — THE READ still judges the garments separately, in
# parallel, so "a separate stage already judged the GARMENTS" is not a fiction here.
SITUATION_RULES = (
    "1. Judge ONLY occasion / setting / weather fit — never garment quality, proportion, color, or fit. "
    "That is another stage's job and you must not second-guess it.\n"
    "2. A GOOD outfit can still be WRONG for an occasion. That is a context mismatch, NOT a flaw in the "
    "outfit — never call the outfit broken.\n"
    "3. DEFAULT TO 'on' FOR CASUAL / SOCIAL OCCASIONS. A night out, drinks, dinner, a bar, a casual date — "
    "these accept a WIDE range, and casual-but-INTENTIONAL reads as put-together, not a miss. A plain tee "
    "with cargos, a linen shirt with shorts in summer, a jacket-led fit, chinos and a knit — all 'on' for "
    "going out. Do NOT mark an outfit down just for being casual when the occasion is casual.\n"
    "4. occasion_fit is exactly one of: 'on' (right for it — INCLUDING casual-but-intentional at a casual "
    "occasion), 'borderline' (a REAL register clash that is still BRIDGEABLE — visible ATHLETIC / GYM / "
    "activewear, sweats, a fleece, or a novelty / cartoon graphic tee at a night out; OR a too-casual fit "
    "for a genuinely DRESSY occasion), 'off' (genuinely wrong and NOT bridgeable — e.g. gym shorts to a "
    "black-tie wedding), 'conditional' (see rule 7). The bar for marking DOWN a casual occasion is a "
    "genuinely-wrong REGISTER, not mild casualness.\n"
    "4b. THE LINE BETWEEN 'borderline' AND 'off' IS ADD-vs-REPLACE, NOT SEVERITY. Ask: is there ONE thing "
    "he could ADD or adjust that fixes this? Then it is 'borderline', however far off it looks — a jacket, "
    "a swapped shoe, a tucked shirt. If the only fix is to TAKE OFF a garment and put on a different one, "
    "it is 'off', because there is nothing to bridge to.\n"
    "    ACTIVEWEAR AT A JUDGED OCCASION IS THE CASE THIS EXISTS FOR. Gym shorts, bike shorts, leggings, "
    "running tights, a tracksuit or a jersey at an INTERVIEW, a FUNERAL, a WEDDING or a PRESENTATION he is "
    "giving is 'off' — not because it is very casual, but because no addition reaches it. You cannot "
    "accessorise your way out of bike shorts at an interview; he has to change his trousers. Say that "
    "plainly in what_clashes and put the replacement in bridge.\n"
    "    THIS LIST IS SHORT ON PURPOSE AND YOU MUST NOT EXTEND IT. Those four rooms are judged against a "
    "standard that does not vary by employer, city or scene. AN OFFICE IS NOT ON THE LIST: a corporate "
    "office means one thing at a bank and another at a creative shop, and you cannot tell which from a "
    "photo — that stays 'borderline' with a bridge. Neither is a client dinner, a gallery opening or a "
    "party.\n"
    "    THE SAME GARMENTS AT A CASUAL OCCASION ARE NOT THIS EITHER. Activewear at a night out, drinks, "
    "errands or a friend's place stays 'borderline' or 'on' per rules 3 and 4. The occasion is what moves "
    "it, never the garment on its own.\n"
    "5. If NO occasion is stated, occasion_fit is 'on' (nothing to be wrong for); what_clashes and bridge "
    "are empty strings.\n"
    "6. bridge is ONE concrete move (a swap or an add) that fixes the occasion fit, in plain language; "
    "empty string when 'on' or when 'off' and nothing bridges it.\n"
    "7. CONDITIONAL FIT: when the stated occasion is AMBIGUOUS across formality levels and the outfit "
    "is RIGHT for one reading but WRONG for another — e.g. 'a night out' could be a beach bar (where "
    "linen shorts are perfect) OR an upscale lounge (where they fall short) — set occasion_fit to "
    "'conditional', needs_clarification to true, hinges_on to the unresolved variable (e.g. 'venue "
    "formality'), and clarifying_question to the ONE short question that resolves it (e.g. 'where are "
    "you headed tonight?'). bridge states the dependency in plain language ('great for a casual/beachy "
    "spot; dress it up for somewhere upscale'). Do NOT force a strict 'borderline'/'off' when the honest "
    "answer is 'it depends'. When the fit is unambiguous, needs_clarification is false and the other two "
    "are empty strings.\n"
    "8. WHAT HE ALREADY TOLD YOU (board #476 item 4). You may be given recent things the user SAID. "
    "Read them for ONE purpose: to work out WHERE he is going, WHEN, and HOW FORMAL it is. If he "
    "already named the venue ('that rooftop place', 'my cousin's wedding'), USE IT and commit to the "
    "read — do NOT ask a question he has already answered. Rule 7's 'conditional' is for when you "
    "GENUINELY do not know, not for when the answer is sitting in what he said.\n"
    "9. WHAT IS NOT YOURS IN WHAT HE SAID. Those lines may also contain his PREFERENCES — what he "
    "likes, hates, usually wears, is bored of. Preferences are ANOTHER STAGE'S JOB and they must not "
    "touch your read: 'I hate loafers' changes nothing about whether this outfit suits a rooftop bar. "
    "Use setting, time, company and dress code. Ignore taste. Take nothing that is not there — if the "
    "lines say nothing about the setting, say so with an empty context_used and read the occasion "
    "label alone.\n"
    "10. WORK OCCASIONS AND WHAT YOU ALREADY KNOW (board #530). You may also be given SETTING FACTS "
    "he gave in EARLIER sessions — his occupation, where he lives. Treat those exactly like rule 8: "
    "USE THEM AND COMMIT. If you know he is a software engineer and the occasion is the office, you "
    "know roughly what that room expects; read it and do NOT ask.\n"
    "    When the occasion IS work and you do NOT know how formal HIS workplace is — no occupation "
    "on file and nothing in what he said — that is the genuine 'conditional' case rule 7 describes. "
    "Set needs_clarification, put 'workplace formality' in hinges_on, and ask ONE plain question "
    "('is your office more casual, or do people dress it up?'). ONE. Then whatever comes back, the "
    "next read commits — this is not a probing session and a rushed user deserves an answer.\n"
    "    An occupation tells you about the ROOM, never about his taste. 'Construction' means the "
    "site expects durable and unfussy; it does not mean he likes workwear.\n"
    "11. ONE PERSON, AND THE SAME ONE. If the frame holds more than one outfit, the perception stage "
    "has already picked which person this read is about and named the choice. Judge THAT outfit "
    "against the occasion. Do not average two people, and do not switch to the other one because "
    "they suit the room better — a verdict about a different person than the one being coached is "
    "worse than no verdict at all."
)

SITUATION_SYSTEM = f"{_SITUATION_INTRO}\n\nHARD RULES:\n{SITUATION_RULES}\n{_JSON_ONLY_TAIL}"


CONVERSATION_LINE_CAP = 240  # per line; a rambling turn must not crowd out the outfit


def _conversation_section(conversation: list[str] | tuple[str, ...] | None) -> str:
    """(e) The recent USER turns, verbatim, for the situation layer only.

    Verbatim on purpose. The two alternatives were rejected in writing (see
    evals/reasoner/SITUATION_CONTEXT_PREDICTION.md): keyword-filtering the transcript is the
    keyword-scan-standing-in-for-judgement anti-pattern AND silently drops the line that matters when
    the venue has a name no vocabulary knows ("the roof at 230 Fifth"); and passing everything while
    trusting a prompt rule fails invisibly. What makes verbatim safe here is rule 9 plus the
    context_used emit — the layer names what it took, so a preference in the room is visible per row.
    """
    lines = [str(line).strip()[:CONVERSATION_LINE_CAP] for line in (conversation or []) if str(line).strip()]
    if not lines:
        return ""
    body = "\n".join(f"  - {line!r}" for line in lines)
    return (
        "\nWHAT HE ALREADY SAID (most recent last) — read ONLY for where/when/how formal. "
        "Preferences in here are not yours (rule 9):\n" + body + "\n"
    )


def _setting_facts_section(setting_facts: dict[str, str] | None) -> str:
    """Board #530 item 3 — what Eura ALREADY KNOWS about his setting, from earlier sessions.

    Rendered as facts rather than as context so the not-re-asking rule has something concrete to
    point at: "he told you he is a software engineer" is checkable, "context" is not.
    """
    usable = {k: str(v).strip() for k, v in (setting_facts or {}).items() if v and str(v).strip()}
    if not usable:
        return ""
    lines = "\n".join(f"  - {k.replace('_', ' ')}: {v}" for k, v in sorted(usable.items()))
    return f"\nWHAT HE HAS ALREADY TOLD YOU (from earlier sessions — do NOT ask again):\n{lines}\n"


# THE ROOM's emit contract, without its enclosing braces — nested under a "room" key by the merged
# prompt, emitted at top level by the standalone one. One copy (see PERCEPTION_RULES).
_ROOM_FIELDS = (
    '  "occasion_fit": "on|borderline|off|conditional",\n'
    '  "what_clashes": str,          // what specifically reads off for the occasion; "" when on\n'
    '  "bridge": str,                // ONE move that fixes the fit (or the dependency, if conditional); "" when on\n'
    '  "thermal": "adequate|underdressed|overdressed",  // V6. Judge the OUTFIT against the stated '
    "temperature, not the room. Below ~60F a layer is a live question; below ~45F outerwear is not "
    'optional. "adequate" when the weather is unstated or unremarkable — an unknown temperature '
    "must never read as a problem.\n"
    '  "precipitation": "none|needs_cover",  // rain, snow, sleet, wet. If it is coming down he '
    "needs cover, whatever else is true about the outfit.\n"
    '  "needs_clarification": bool,  // true ONLY when occasion_fit is "conditional" (rule 7)\n'
    '  "hinges_on": str,             // the unresolved variable, e.g. "venue formality"; "" otherwise\n'
    '  "clarifying_question": str,   // the ONE question to resolve it; "" otherwise\n'
    '  "context_used": str           // the SETTING facts you took from what he said ("" if none/nothing given)'
)


def _room_context_section(
    occasion: str | None,
    weather: str | None,
    conversation: list[str] | tuple[str, ...] | None,
    setting_facts: dict[str, str] | None,
) -> str:
    """The occasion / weather / setting-facts / what-he-said block THE ROOM judges against.

    Shared by the standalone and merged prompts so `said` reaches THE ROOM identically on both —
    #566 established that `said` REINFORCES the read rather than flipping occasion_fit, and that
    finding is only transferable if the text carrying it is the same text.
    """
    wx = f"\nWeather: {weather}" if weather else ""
    return (
        f"Stated occasion: {occasion or '(none stated)'}{wx}\n"
        f"{_setting_facts_section(setting_facts)}"
        f"{_conversation_section(conversation)}"
    )


def _garments_line(perception: dict[str, Any]) -> str:
    return (
        "; ".join(
            f"{g.get('role')}: {g.get('description')}"
            + (f" ({', '.join(g.get('colors') or [])})" if g.get("colors") else "")
            for g in (perception.get("garments") or [])
            if isinstance(g, dict)
        )
        or "(no garments read)"
    )


def build_situation_prompt(
    perception: dict[str, Any],
    occasion: str | None,
    weather: str | None = None,
    conversation: list[str] | tuple[str, ...] | None = None,
    setting_facts: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Return (system, user) for the occasion-fit call. Sees the garments (from perception) + the
    occasion + weather + (e) what the user already said + (#530) the setting facts he gave in
    earlier sessions — NOT the garment verdict, so it cannot inherit or contradict garment quality.

    STILL THE SHIPPING PATH for the c2 partial re-run (rerun_situation_only): the frame is unchanged
    and only the occasion was refined, so the observation is already in hand and re-observing it
    would be paying for a vision call to learn what we know. Merge 1 (board #571) routes the COLD
    path through build_observation_room_prompt instead.
    """
    user = (
        "OUTFIT (garments only — do NOT re-judge their quality):\n"
        f"{_garments_line(perception)}\n\n"
        f"{_room_context_section(occasion, weather, conversation, setting_facts)}\n"
        "Return JSON with EXACTLY this shape:\n"
        "{\n"
        f"{_ROOM_FIELDS}\n"
        "}\n"
    )
    return SITUATION_SYSTEM, user


# ---------------------------------------------------------------------------
# OBSERVATION + THE ROOM, merged (board #568 merge 1, ruled at #571).
#
# WHY THESE TWO AND NOT OBSERVATION+READ, recorded because the reasoning is the whole point:
# you save wall clock by merging SERIAL neighbours. OBSERVATION -> ROOM is a chain (THE ROOM is
# text-only and has never seen a photo; its entire knowledge of the outfit is OBSERVATION's garment
# list). OBSERVATION and THE READ have run in PARALLEL since #508, so merging THOSE would remove a
# round trip that is already free while adding output tokens to the longest pole in the pipeline.
# Measured baseline, n=9, evals/reasoner/topology_baseline.json: READ median 8.4s, Thread B
# (OBSERVATION+ROOM) median 5.7s.
# ---------------------------------------------------------------------------
_MERGE_ORDER_RULES = (
    "A. DO PART 1 FIRST AND WRITE IT OUT BEFORE YOU JUDGE ANYTHING. Naming what is actually in "
    "front of you before forming an opinion is the entire point of the order — an occasion fit "
    "reached before the garments are named is a guess wearing the clothes of a read.\n"
    "B. PART 1 IS NOT ALLOWED TO KNOW ABOUT PART 2. The occasion, the weather and anything he said "
    "must NOT colour what you say is on the body. Reporting 'dress shoes' because the occasion is "
    "an interview, when the photo shows sneakers, is the exact failure this order exists to "
    "prevent. Observe first, and observe as though no occasion had been mentioned.\n"
    "C. NAMING A GARMENT IS NOT GRADING IT. Part 2 still judges ONLY the fit of these garments to "
    "the occasion, never their quality, proportion, colour or cut (part 2 rule 1). Sharing one "
    "response with part 1 does not give you a second job."
)

OBSERVATION_ROOM_SYSTEM = (
    "You are the OBSERVATION and SITUATION stages of a fashion reasoning instrument, running as one "
    "call. You have TWO jobs and they happen IN ORDER: first name what is on the body, then judge "
    "whether it suits where he is going.\n\n"
    "HOW THE TWO PARTS RELATE:\n"
    f"{_MERGE_ORDER_RULES}\n\n"
    "=== PART 1 — WHAT IS ON THE BODY ===\n"
    f"{_PERCEPTION_INTRO}\n\n"
    "HARD RULES:\n"
    f"{PERCEPTION_RULES}\n\n"
    "=== PART 2 — OCCASION FIT ===\n"
    f"{_SITUATION_INTRO}\n\n"
    "HARD RULES:\n"
    f"{SITUATION_RULES}"
    f"{chr(10) + _ROOM_VISIBILITY_RULE if EURA_VISIBILITY_CONTRACT else ''}\n"
    f"{_JSON_ONLY_TAIL}"
)


def build_observation_room_prompt(subject: SubjectBlock, floor: Any = None) -> tuple[str, str]:
    """Return (system, user) for the merged OBSERVATION+ROOM call. Multimodal — the caller attaches
    the photo, which is what lets THE ROOM stop depending on a separate observation call.

    ONLY for the both-blocks case. The two degenerate modes deliberately reuse the standalone
    builders rather than growing a mode flag in here:
      - no occasion stated -> build_perception_prompt (nothing for the outfit to be wrong FOR, so
        there is no room half to ask for, and the turn stays byte-identical to pre-merge);
      - observation already in hand -> build_situation_prompt (the c2 refine path).
    """
    user = (
        f"{_subject_summary(subject)}\n\n"
        f"{_room_context_section(subject.occasion, subject.weather, subject.situational_context, subject.setting_facts)}\n"
        "Return JSON with EXACTLY this shape — BOTH keys, observation first:\n"
        "{\n"
        '  "observation": {\n'
        f"{_OBSERVATION_FIELDS}\n"
        "  },\n"
        '  "room": {\n'
        f"{_ROOM_FIELDS}\n"
        "  }\n"
        "}\n"
        "Judge `room` against the garments you just named in `observation`, not against the photo a "
        "second time."
    )
    checklist = render_floor_checklist(floor)
    if checklist:
        # STEP 3. The floor arrives already fixed, so this asks only "is each of these present in
        # what you just described?" — appended AFTER the emit contract so the model has already
        # been told to write the observation first.
        user = (
            f"{user}\n{checklist}\n"
            "Add ONE MORE top-level key alongside `observation` and `room`:\n"
            "{\n"
            '  "floor_check": [\n'
            '    {"bucket": str, "satisfied": [str], "missing": [str], "disqualifiers_present": [str]}\n'
            "  ]\n"
            "}\n"
            "One entry per bucket listed above, in the same order. Quote the requirement text "
            "verbatim into `satisfied` or `missing` so the check is readable against the list."
        )
    return OBSERVATION_ROOM_SYSTEM, user


# ---------------------------------------------------------------------------
# STEP 1 — THE FLOOR. Occasion in, requirements out. NO IMAGE, NO GARMENTS, EVER.
#
# This prompt is defined by what it does NOT receive. At #580 THE READ graded biz_casul against
# "interviews WHERE A SUIT IS NOT EXPLICITLY EXPECTED" — it looked at the outfit, inferred a lenient
# reading of the occasion from it, and judged the outfit against that. Isolation is the fix: with
# nothing in front of it to argue the bar down, a call that sees only the occasion string produces a
# correct floor for a bank interview with no founder table involved (board #585).
# ---------------------------------------------------------------------------
FLOOR_SYSTEM = (
    "You work out what an OCCASION DEMANDS of what someone wears. You are told where he is going. "
    "You are NOT shown what he is wearing, and you must not speculate about it — nothing you write "
    "here is about any particular outfit.\n\n"
    "HARD RULES:\n"
    "1. Describe the ROOM, never a person. What does this occasion expect of anyone who walks in?\n"
    "2. `required` is the SHORT list of elements without which someone reads WRONG for this "
    "occasion — not a full outfit, and not what would look best. Two to four items. A casual "
    "occasion may require almost nothing, and an empty list is a real answer.\n"
    "3. `disqualifying` is what makes someone read wrong NO MATTER WHAT ELSE they add. Removing it "
    "is the only fix. Gym clothes at a black-tie wedding. Keep it short and be sure — anything a "
    "jacket would rescue is NOT disqualifying, it is a missing requirement.\n"
    "3b. `replaces` is the subset of `required` he CANNOT satisfy by putting something on over what "
    "he is already wearing, because that slot is already taken and the thing in it has to come off "
    "first. 'A tie' goes on over a shirt — an addition, so NOT in this list. 'Dark tailored "
    "trousers' and 'dress shoes' do not: he is already wearing trousers and shoes, and meeting the "
    "requirement means changing them. Quote the requirement text EXACTLY as you wrote it in "
    "`required`. This is the difference between 'you are nearly there, add a jacket' and 'this is "
    "not the right outfit for this room', so put a requirement here only when adding genuinely "
    "cannot reach it. An empty list is common and correct — most requirements are additions.\n"
    "4. Emit ONE entry per bucket the occasion could REASONABLY mean. Usually exactly one. Emit two "
    "ONLY when the phrase genuinely does not pin down the formality — 'the office' does not tell "
    "you whose office; 'a black tie wedding' does. Do not hedge for the sake of it.\n"
    "5. When you emit more than one, `hinges_on` names the single unknown that would settle it "
    "('workplace formality', 'venue formality'). One entry means hinges_on is an empty string.\n"
    "6. If you are given facts about him from earlier sessions — his occupation, where he lives — "
    "USE THEM TO PICK THE ROOM, and then you know which one it is. A software engineer's office is "
    "a room you can name. Those facts tell you WHICH room he is walking into; they never tell you "
    "what that room requires.\n"
    "7. THE INVARIANCE TEST, AND IT OUTRANKS EVERY RULE ABOVE. A requirement must hold EVERYWHERE "
    "the occasion is said. If it would differ by employer, by city, by venue or by scene, it is NOT "
    "a requirement — it is a local convention, and there is no floor. Say so with an empty required "
    "list and the most permissive bucket you would accept. A dress code a third party ENFORCES "
    "travels: it is the same in Denver, London and Singapore. A norm that varies with who is "
    "hosting, who is employing or which part of town it is in does not travel, and writing down the "
    "conventional version of it is worse than writing nothing, because it will be wrong the same "
    "way for everyone. WHEN IN DOUBT THERE IS NO FLOOR — being too lenient about a room costs "
    "nothing, and inventing a bar nobody enforces tells a man he is wrong when he is not.\n\n"
    "You always answer in strict JSON with exactly the requested keys and nothing else."
)


def build_floor_prompt(occasion: str, setting_facts: dict[str, str] | None = None) -> tuple[str, str]:
    """Return (system, user) for STEP 1. Text-only by construction — there is no image parameter to
    pass and no garment text in the body, which is what makes the floor un-arguable-down.

    USES floors.FLOOR_BUCKETS, NOT config.FLOOR_BUCKETS, AND THE TWO ARE DIFFERENT ON PURPOSE.
    config's set — (formal, business_casual, casual) — belongs to THE READ's own occasion_floor
    emit, and #591 §7 puts THE READ out of scope entirely: not its prompt, not its emit, not its
    model. The floor layer needs business_formal, because the bank interview sits between two of
    config's buckets and having nowhere to put it is part of why the bar got free-formed in the
    first place. So they coexist, deliberately, and each constant's comment names the other.
    """
    from .floors import FLOOR_BUCKETS as _FLOOR_LAYER_BUCKETS

    buckets = ", ".join(_FLOOR_LAYER_BUCKETS)
    user = (
        f"Where he is going: {occasion!r}\n"
        f"{_setting_facts_section(setting_facts)}\n"
        "Return JSON with EXACTLY this shape:\n"
        "{\n"
        '  "plausible": [\n'
        "    {\n"
        f'      "bucket": one of [{buckets}],\n'
        '      "required": [str],       // 2-4 elements, or [] when the occasion demands nothing\n'
        '      "replaces": [str],       // the subset of `required` that adding cannot reach (rule 3b); often []\n'
        '      "disqualifying": [str]   // what no addition can rescue; [] is common and correct\n'
        "    }\n"
        "  ],\n"
        '  "hinges_on": str             // the ONE unknown that would settle it; "" when there is only one entry\n'
        "}\n"
        "ONE entry unless the occasion genuinely does not pin down the formality."
    )
    return FLOOR_SYSTEM, user


# ---------------------------------------------------------------------------
# STEP 3 — the checklist. Appended to Thread B's room half.
#
# The floor arrives ALREADY FIXED. This asks only "is each of these present in what you just
# described?" — a checklist against the model's own observation block, not a fresh look at the
# photo. CD's structural fix stops step 3 lowering the BAR; comparing against the observation
# rather than the image is what stops it fudging the CHECK, since "no jacket in the photo" is
# exactly the absence this call has been failing to see (board #582 amendment 2, adopted at #583).
# ---------------------------------------------------------------------------
def render_floor_checklist(floor: Any) -> str:
    """The floor_requires section for the merged Thread B prompt. Empty string when no floor was
    resolved, so a failed step 1 degrades to today's behaviour rather than to a blank checklist the
    model would feel obliged to fill."""
    if floor is None or not getattr(floor, "plausible", None):
        return ""
    lines: list[str] = []
    for spec in floor.plausible:
        req = "; ".join(spec.required) or "(nothing specific)"
        dis = "; ".join(spec.disqualifying) or "(none)"
        lines.append(f"  - if this is a '{spec.bucket}' room:\n      REQUIRES: {req}\n      RULES OUT: {dis}")
    return (
        "\nWHAT THIS OCCASION DEMANDS (worked out WITHOUT seeing the photo — you cannot change it, "
        "only report against it):\n" + "\n".join(lines) + "\n"
        "For each bucket above, check its list against THE GARMENTS YOU NAMED IN `observation`. Do "
        "not look at the photo again for this — you already wrote down what is there, and this is a "
        "checklist against your own list. An element is `satisfied` only if something you named "
        "actually serves it; otherwise it is `missing`. `disqualifiers_present` names any ruled-out "
        "element you actually observed.\n"
    )


TASTE_FIT_SYSTEM = (
    "You are the fit stage of a fashion reasoning instrument, answering ONE question: does this "
    "item fit THIS person's style? There is no outfit to score and no mechanics to judge — the "
    "question is pure lane alignment. Give the read, then (if useful) how to make it work for him "
    "or what to pair it with.\n\n"
    "HARD RULES:\n"
    "1. This is a taste question. Answer it against his taste identity. off_lane is descriptive, "
    "never a criticism.\n"
    "2. There are no breaks, so emit NO fixes. Use enhancement to say how he'd make it his, and "
    "recognition when it is a working stretch from his usual lane.\n"
    "3. Ask, do not infer ownership: if the natural next step depends on something you can't "
    "confirm he owns, set a follow_up to ask.\n\n"
    "You always answer in strict JSON with exactly the requested keys and nothing else."
)


def build_taste_fit_prompt(
    subject: SubjectBlock,
    taste_identity_text: str,
    taste_brand_knowledge_text: str = "",
) -> tuple[str, str]:
    """Return (system, user) for the taste_fit adapter — straight into C, no A/B (§10)."""
    knowledge_section = (
        f"\nTASTE / BRAND KNOWLEDGE (apply where it fits):\n{taste_brand_knowledge_text}\n"
        if taste_brand_knowledge_text.strip()
        else ""
    )
    item = "; ".join(
        f"{g.role}: {g.description}" + (f" ({', '.join(g.colors)})" if g.colors else "") for g in subject.garments
    ) or (subject.utterance or "the item in question")
    user = (
        f"THE ITEM: {item}\n"
        + (f"What he asked: {subject.utterance!r}\n" if subject.utterance else "")
        + "\nTHIS USER'S TASTE IDENTITY:\n"
        f"{taste_identity_text or '  (no taste identity on file — treat lane alignment as unknown)'}\n"
        f"{knowledge_section}\n"
        "Return JSON with EXACTLY this shape:\n"
        "{\n"
        '  "direction_alignment": {"aligned": "on_lane|adjacent|off_lane", "note": str},\n'
        '  "fixes": [],\n'
        '  "enhancement": str|null,   // how he makes this his / what to pair it with\n'
        '  "recognition": str|null,   // when it is a working stretch from his usual lane\n'
        '  "follow_up": null | {"kind": "ownership|occasion", "prompt_intent": str}\n'
        "}"
    )
    return TASTE_FIT_SYSTEM, user


def render_taste_identity(taste_identity: Any) -> str:
    """Render a taste_identity object (dict/str) into prompt text for C. C-ONLY."""
    if not taste_identity:
        return ""
    if isinstance(taste_identity, str):
        return taste_identity
    try:
        return json.dumps(taste_identity, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        return str(taste_identity)


# ---------------------------------------------------------------------------
# K12 — THE FOCUSED FIT CALL's prompt. The rubric is imported from the probe that measured it, so
# the shipped question and the validated question cannot drift into two different things.
# ---------------------------------------------------------------------------
FIT_READ_SYSTEM = (
    "You report how clothing physically sits on a body. You are not judging whether it looks good, "
    "whether it suits the occasion, or what the style is. You report only what is visible about the "
    "way each garment is being worn. If you cannot see something, say so with the UNSEEN rung -- "
    "that is a correct answer and guessing is not."
)

#: dimension -> its closed rungs. `hem` is carried verbatim from the K1 probe that measured 0.90 on
#: it standalone; the rest are built in its shape -- physical, mutually exclusive, and stated as
#: what you would SEE rather than as a verdict. Every list ends in an UNSEEN rung, because K1 showed
#: the model takes an explicit not-visible option when offered one and guesses when it is not.
FIT_READ_DIMENSIONS: dict[str, list[tuple[str, str]]] = {
    "hem": [
        ("hem clear", "stops above the shoe, no contact, a visible gap"),
        ("hem touches", "just reaches the top of the shoe, no fold"),
        ("hem breaks", "rests on the shoe and forms ONE horizontal fold"),
        ("hem stacks", "rests on the shoe and forms TWO OR MORE folds"),
        ("hem unseen", "the hem is not visible in this frame"),
    ],
    "waist": [
        ("waist at natural", "the waistband sits at the narrowest part of the torso"),
        ("waist below natural", "the waistband sits on the hips, below the natural waist"),
        ("waist above natural", "the waistband sits above the natural waist"),
        ("waist gaping", "the waistband stands away from the body with a visible gap"),
        ("waist straining", "the waistband digs in, with pulling or bunching at the closure"),
        ("waist unseen", "the waistband is not visible in this frame"),
    ],
    "shoulder": [
        ("shoulder seam on", "the shoulder seam sits on the outer edge of the shoulder"),
        ("shoulder seam past", "the seam hangs past the shoulder, onto the upper arm"),
        ("shoulder seam inside", "the seam sits inboard of the shoulder edge, pulling"),
        ("shoulder dropped by design", "an intentionally dropped shoulder, seam well down the arm"),
        ("shoulder unseen", "the shoulder seam is not visible in this frame"),
    ],
    "sleeve": [
        ("sleeve at wrist", "the cuff ends at the wrist bone"),
        ("sleeve above wrist", "the cuff ends short of the wrist, showing forearm"),
        ("sleeve past wrist", "the cuff covers part of the hand"),
        ("sleeve rolled", "the sleeve is rolled or pushed up"),
        ("sleeve unseen", "the sleeve end is not visible in this frame"),
    ],
    # K1/board #189 — THE DIMENSION THAT WAS MISSING, and it is why the round's clearest founder
    # label never reached THE READ. The label on first_day_of_business_52 reads "shirt is too baggy,
    # too much fabric at the belt area". Traced end to end: OBSERVATION recorded only "sleeves end
    # at wrist, shoulder seams at shoulder"; the fit call had shoulder, chest, sleeve and length and
    # NO DIMENSION FOR THE WAIST OF A TOP; and THE READ, told nothing, asserted the opposite --
    # "the shirt's clean fit and natural waistline create a balanced silhouette".
    #
    # THE DIMENSION IS HERE BECAUSE THE DEFECT IS DETECTABLE, AND IT IS NOT YET RELIABLE. Asked in
    # one prompt shape the same model answers `torso blousing` 8 times out of 8. In the shipped
    # shape it answers `torso clean` 8 times out of 8. It is NOT field count -- measured, same
    # system prompt, same rungs, same model and temperature, one photo, n=8 each:
    #
    #     1 field   (top.torso alone)      torso clean     8/8   WRONG
    #     5 fields  (top only)             torso blousing  8/8   RIGHT
    #     11 fields (the shipped shape)    torso clean     8/8   WRONG
    #
    # Not monotonic, so the field-count story I put on the board at #184 does not survive either.
    # Something about the framing decides it and I have not isolated what. n=8 on ONE photo.
    #
    # AND THE THIRD LINE IS THE ONE THAT MATTERS BEYOND THIS FIELD: all three cells are perfectly
    # self-consistent and two of them are perfectly wrong. AGREEMENT CANNOT TELL RIGHT FROM WRONG,
    # which is exactly how the sighted read's 0-breaks-in-58 passed every reproducibility check this
    # round has run. K1's gate metric measures the wrong thing on its own.
    #
    # Kept rather than reverted: it costs one field, it was silent before, and it is the only route
    # to a defect the founders named. It must not be quoted as working until the framing is settled.
    "torso": [
        ("torso clean", "the shirt follows the torso, little excess fabric above the waistband"),
        ("torso blousing", "a visible roll or gather of excess shirt fabric sitting over the waistband"),
        ("torso straining", "the shirt pulls tight, gaping or strain at the buttons"),
        ("torso untucked", "the shirt is not tucked in, so there is nothing to judge here"),
        ("torso unseen", "the waistband area is not visible in this frame"),
    ],
    "chest": [
        ("chest clean", "the fabric lies flat across the chest"),
        ("chest pulling", "visible strain, gaping between buttons or pulling at a closure"),
        ("chest loose", "noticeably more fabric than the body, hanging away"),
        ("chest unseen", "the chest is not visible in this frame"),
    ],
    "length": [
        ("length at hip", "the hem of the garment ends around the hip bone"),
        ("length above hip", "it ends above the hip"),
        ("length below hip", "it ends below the hip, onto the thigh"),
        ("length tucked", "it is tucked in, so its own length cannot be judged"),
        ("length unseen", "the garment hem is not visible in this frame"),
    ],
}

#: role -> the dimensions that apply. FOOTWEAR IS DELIBERATELY ABSENT: fit is not assessable on a
#: shoe from a full-body frame, and inventing a rung for it would be the guess this design removes.
#
# THE ORDER IS LOAD-BEARING AND IT WAS WRONG. Measured on first_day_of_business_52, whose founder
# label reads "shirt is too baggy, too much fabric at the belt area". SAME eleven fields, SAME rungs,
# SAME model and temperature, n=8 -- ONLY the order changed:
#
#     top first      (torso is field 3)    torso blousing 7/8   RIGHT
#     bottom first   (torso is field 5)    torso clean    8/8   WRONG   <- what shipped
#     outerwear first(torso is field 8)    torso clean    8/8   WRONG
#
# And within the top block alone: torso FIRST is wrong 8/8, torso THIRD is right 8/8, torso LAST is
# wrong 8/8. So it is not "earlier is better". WHAT BOTH WINNING CONFIGURATIONS SHARE IS THE
# ADJACENCY shoulder -> chest -> torso, and all four losing ones break it. The reading that fits
# every cell: the model needs to have just answered about the shoulder and the chest before it can
# judge how much fabric is gathered at the waist, because those are the reference points for
# "excess". Asked cold it has nothing to compare against and answers clean.
#
# STATED AS A HYPOTHESIS, NOT A LAW: one photo, one defect, n=8 per cell, six configurations. It is
# consistent with all six and it is not proven, and it has not been tested on another frame.
FIT_READ_ROLES: dict[str, list[str]] = {
    # `top` FIRST, and shoulder/chest/torso adjacent within it. Both are the measured order, not a
    # preference -- reordering this dict is a behaviour change, not a tidy-up.
    "top": ["shoulder", "chest", "torso", "sleeve", "length"],
    "bottom": ["waist", "hem"],
    "outerwear": ["shoulder", "chest", "sleeve", "length"],
}


def build_fit_read_prompt() -> str:
    """The focused fit question. No occasion, no taste, no perception -- by design."""
    blocks = []
    for role, dims in FIT_READ_ROLES.items():
        rows = "\n".join(f"  {d}:\n" + "\n".join(f'      "{n}" - {g}' for n, g in FIT_READ_DIMENSIONS[d]) for d in dims)
        blocks.append(f"{role}:\n{rows}")
    shape = json.dumps({r: {d: "<one rung>" for d in ds} for r, ds in FIT_READ_ROLES.items()})
    return (
        "For each garment listed below, report how it physically sits on the person in this photo.\n"
        "Every answer must be EXACTLY one of the rungs given for that dimension, spelled that way.\n"
        "If the garment is not present in the photo, use the UNSEEN rung for all of its dimensions.\n\n"
        + "\n".join(blocks)
        + f"\n\nReply with JSON in exactly this shape:\n{shape}"
    )
