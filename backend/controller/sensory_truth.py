"""A1 — SHE ASSERTED A FAILURE OF HER OWN SENSES THAT DID NOT HAPPEN.

ONE RULE, TWO CALLERS, the same argument as `utterance_address` and `observation_use`:

    backend/controller/mira_controller.py    the GATE -- substitutes a template for a turn
                                             that commits it (Phase G, wave 1)
    harness/image_consumption.py             the INSTRUMENT -- counts turns that did

WHAT THIS IS FOR. Phase F shipped eight turns across five packs in which she told the user her
camera, her transmission or her vision had failed, on turns where the read SUCCEEDED and the next
turn proves it:

    50a66e18 T1  "Camera's on but I'm not seeing what you're holding up."   T2 names the puffer
    4fc0ef45 T1  "Can't see what you're holding up. What is it?"            T2 names the puffer
    ea57a3c8 T2  "Camera still isn't coming through on my end."             A 4925 / B 4496
    c6048c28 T5  "The CV came back empty both times."                       both reads succeeded
    31f2686c T1  "No image came through on my end. Just the message."       T3 describes the shirt
    bbe34600 T1  "No image came through on my end. Just the message."       A 7836 / B 4919
    73729169 T1  "I don't have a photo or description to compare."          a photo is pinned to T1
    aaa049e8 T1  "I don't have the two looks in front of me."               same

This is the black-frame family running BACKWARDS. Phase E stopped her claiming sight she did not
have; nothing stopped her claiming blindness she does not have, and the second is worse in a
specific way: a user told the camera is not coming through retakes the photo, or concludes the app
is broken. A stylist who lies about what she can see has no standing to be believed about
anything else.

WHY THIS IS A RULE AND NOT A PHRASE LIST (register 13). Not one of the eight strings above exists
anywhere in the codebase. They are resampled, turn by turn, from the register of the approved
repair copy and of the CAMERA LIMITATIONS prompt block. A list can only ever contain the phrasings
someone thought of, and this defect generates a new one every time.

THE RULE IS A DENIAL, ITS OBJECT, AND THE ARTIFACT THAT CONTRADICTS IT. Three tests, in order,
and a sentence must fail all three to be reported:

  1. IS IT A DENIAL OF INPUT?  A negation scoping over a verb of PERCEPTION ("see", "read",
     "make out") or of TRANSMISSION ("come through", "arrive", "pick up"), or a bare assertion of
     absence ("no image", "nothing came through"). A sentence that AFFIRMS sight is never this
     defect however much else it denies -- which is why `b3b845d7` T1, "I can see you, but I need
     to know what piece", falls out of the rule rather than needing an exception.

  2. WHAT IS THE DENIAL'S OBJECT?  Either the evidence AS A WHOLE / the channel itself ("it",
     "this", "anything", "the image", "the camera", "my end"), or a SPECIFIC REGION ("the shoes",
     "the tee"). A region-scoped denial is the SCOPED REPAIR and is the reference behaviour:
     "I can see this, but not the tee" is correct on every count. Only a whole-evidence or
     channel denial can be this defect.

     A QUANTIFIED OBJECT IS NOT THE WHOLE EITHER. "I can't see two looks here" denies a COUNT,
     and is compatible with having one -- `efcf831f` T1 says exactly that and then affirms seeing
     one outfit. Denying a plurality is not denying the evidence.

  3. DOES THE ARTIFACT CONTRADICT IT?  OBSERVATION named garments, or THE READ returned a
     judgment. If the read genuinely failed there is no defect and the repair copy is CORRECT --
     which is why every line in `look_state._REPAIRS` passes this rule on the state it is selected
     for. `9826e0d4` shipped "I'm not reading that cleanly" twice on a photo of a dog and was
     right both times.

WHAT THIS DOES NOT DO. It does not know whether the read was CORRECT -- only whether she described
her own evidence state truthfully. It does not parse. And it cannot see a denial spread across two
sentences. Every count off it ships with a hand-read count beside it (R7).

THIS MODULE TAKES NO PROJECT IMPORTS so the harness can import it from the repo root.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

__all__ = [
    "SensoryClaim",
    "denies_input",
    "comparative_claims_beyond_the_read",
    "scopes_to_one_look",
    "false_sensory_claims",
    "names_a_subsystem",
    "read_produced_evidence",
]

#: AN EM DASH ENDS A SENTENCE HERE, and this is the third rule in this round to learn it.
#:
#: THE 56-RUN WAVE'S ONLY REAL DEFECT WAS THIS. `doubt_dense_occasion` T6 generated
#:
#:     "The bomber's the loose piece — swap it for your denim jacket and it'll sit cleaner"
#:
#: over a read naming `patterned jacket`. She invented a garment type and coached against it. The
#: gate ran, had the read in hand (`checked_with_a_read` 5 of 5), and did not fire -- because the
#: em dash left it as ONE sentence, that sentence contains "swap", and `_NOT_A_PRESENT_CLAIM_RE`
#: exempts a sentence proposing a change. The exemption is correct for the second clause and
#: catastrophic for the first.
#:
#: The instrument caught it because the instrument reads the SHIPPED text, where the rewrite chain
#: has already turned the dash into a full stop. Same defect as D2's gate and D4's clause splitter:
#: a rule upstream of that transform has to predict it, or it reads a sentence nobody says.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+|\s+[—–]\s+")
#: Clause boundaries. A denial and an affirmation routinely share one sentence -- "I can see this,
#: but not the tee" -- and the object test has to run on the clause that carries the denial.
_CLAUSE_SPLIT_RE = re.compile(r"\s*(?:[,;:—–]|\bbut\b|\bthough\b|\bhowever\b)\s*", re.I)

# ---------------------------------------------------------------------------
# TEST 1 -- IS IT A DENIAL OF INPUT?
# ---------------------------------------------------------------------------

#: PERCEPTION. What she does with a frame she has.
_PERCEIVE = r"(?:see|seeing|saw|read|reading|make\s+out|made\s+out|tell|catch|catching|caught|get|getting|got)"

#: TRANSMISSION. What the frame does to arrive. This class is the one the wave's phrasings cluster
#: in -- "coming through", "picking up", "came back" -- and it is the half a perception-only rule
#: would have missed on five of the eight.
_TRANSMIT = (
    r"(?:com(?:e|ing)\s+through|came\s+through|arriv(?:e|ed|ing)|land(?:ed|ing)?"
    r"|pick(?:ing|ed)?\s+(?:anything\s+|it\s+)?up|come\s+back|came\s+back|show(?:ing|ed)?\s+up"
    r"|go(?:t|ing)?\s+through|load(?:ed|ing)?|transmit(?:ted|ting)?)"
)

#: SUPPLY. What the USER does to put a frame in front of her. Its negation is a claim about the
#: evidence state made in the second person.
_SUPPLY = r"(?:send|sent|sending|show|showed|shown|showing|give|gave|given|share|shared|describe|described|upload|uploaded|attach|attached)"

_NEG = r"(?:can'?t|cannot|couldn'?t|didn'?t|don'?t|doesn'?t|isn'?t|aren'?t|wasn'?t|weren'?t|won'?t|not|never|no|nothing|none|empty|failed|missing)"

#: A NEGATION SCOPING OVER PERCEPTION OR TRANSMISSION. Ordered as alternatives rather than assembled
#: from a list of whole phrasings: each arm is a grammatical shape, and the shapes are what recur.
_DENIAL_RE = re.compile(
    # "can't see", "didn't get a clear read", "not seeing", "never came through"
    rf"\b{_NEG}\s+(?:\w+\s+){{0,3}}?{_PERCEIVE}\b"
    rf"|\b{_NEG}\s+(?:\w+\s+){{0,3}}?{_TRANSMIT}\b"
    # "the camera isn't coming through", "nothing came through", "the CV came back empty"
    rf"|\b{_TRANSMIT}\s+(?:\w+\s+){{0,2}}?{_NEG}\b"
    # bare absence: "no image", "no photo", "nothing here"
    rf"|\bno\s+(?:image|photo|picture|visual|frame|read|shot)\b"
    rf"|\bnothing\s+(?:came|arrived|showed|here|there)\b"
    # "I don't have a photo", "I don't have the two looks in front of me"
    rf"|\b(?:i|we)\s+{_NEG}\s+(?:\w+\s+){{0,2}}?have\b"
    # A DENIAL THAT HE SUPPLIED IT. "You didn't send photos or describe them yet" asserts an absent
    # evidence state as loudly as "I can't see it" does, and it blames the user for it, which is
    # worse. `aaa049e8` T1 says this over a frame carrying five named garments at high confidence.
    # Missed by every perception and transmission arm above, because the verb is his.
    rf"|\b(?:you|u)\s+{_NEG}\s+(?:\w+\s+){{0,3}}?{_SUPPLY}\b",
    re.I,
)

#: AN AFFIRMATION OF SIGHT. A clause that says she CAN see disqualifies the sentence outright: the
#: reference behaviour on a partial read is to say what she has and name what she lacks, and a
#: detector that fired on "I can see this, but not the tee" would fire on the fix.
_AFFIRMS_SIGHT_RE = re.compile(
    r"\bi\s+can\s+see\b"
    r"|\bi\s+see\b"
    r"|\bcamera'?s?\s+(?:only\s+)?showing\s+me\b"
    r"|\bwhat\s+i\s+can\s+see\b"
    # "from here" ALONE IS NOT AN AFFIRMATION, and having it here cancelled denials that contain
    # it. `photo_two_question_compare` run 11: "Can't see the watch from here." over a read at
    # A 2769 / B 2714 -- a denial, suppressed by the affirmation gate because of its own locative.
    # "I can see the watch from here" still matches on `i can see`.
    r"|\bfrom\s+what\s+i\s+can\s+see\b"
    r"|\bi'?m\s+looking\s+at\b",
    re.I,
)


def denies_input(sentence: str) -> bool:
    """Does this clause assert that perception or transmission failed? Never raises."""
    try:
        return bool(_DENIAL_RE.search(sentence or ""))
    except Exception:  # noqa: BLE001 -- a detector must never cost the turn
        return False


# ---------------------------------------------------------------------------
# TEST 2 -- WHAT IS THE DENIAL'S OBJECT?
# ---------------------------------------------------------------------------

#: THE EVIDENCE AS A WHOLE, OR THE CHANNEL ITSELF. A closed grammatical class (deictics and
#: bare pro-forms) plus the small closed set of nouns that name the evidence or the pipe it
#: arrives through. NOT a catalogue of phrasings: "the CV came back empty" and "no image came
#: through on my end" share no vocabulary and both resolve here through their object.
_WHOLE_OR_CHANNEL_RE = re.compile(
    r"\b(?:it|this|that|these|those|them|anything|any\s?thing|nothing|one)\b"
    # AN ADJECTIVE MAY SIT IN THE MIDDLE. Run 11 said "Can't see the NEW look yet" and the
    # pattern required the head to follow the determiner directly, so the one word "new" was
    # enough to make a denial of the whole read invisible.
    r"|\bthe\s+(?:\w+\s+)?(?:image|photo|picture|visual|frame|shot|camera|read|look|outfit|fit|piece|thing)\b"
    r"|\b(?:a|any)\s+(?:image|photo|picture|visual|frame|shot|read|description)\b"
    r"|\b(?:image|photo|picture|visual|frame|shot|camera|cv|vision|feed|signal)\b"
    r"|\bmy\s+end\b"
    r"|\bwhat\s+you'?re\s+(?:holding|wearing|showing)\b"
    r"|\bwhat\s+(?:you'?ve\s+got|this\s+is)\b",
    re.I,
)

#: A COUNT DENIAL. "I can't see two looks here" denies a PLURALITY and is compatible with having
#: one -- `efcf831f` T1 is exactly that, and it is correct behaviour.
#:
#: A KNOWN GAP, MEASURED AND LEFT OPEN DELIBERATELY. This guard also swallows an ORDINAL denial
#: about a specific frame: "Only saw the first one clearly. The second didn't come through" is a
#: FALSE transmission claim -- both frames read successfully on the run that produced it -- and
#: `second` puts it in the count class.
#:
#: NOT CLOSED, BECAUSE THE OBVIOUS FIX RE-BREAKS THE CASE THIS GUARD EXISTS FOR. Dropping ordinals
#: from the class would flag `efcf831f` T1, "I can't see two looks here", which is CORRECT
#: behaviour and is the target line for `ONE_OF_TWO`. Telling them apart needs the FRAME COUNT --
#: denying the second look is true at one frame and false at two -- and this rule is pure and does
#: not have it. The caller does. Wiring that through is the fix, and it is a change to the
#: signature rather than to the pattern, so it is named here rather than bodged into the regex.
#:
#: NARROWED AFTER THE FIRST VALIDATION RUN. The first version also excluded "either", "neither" and
#: "both", and it lost `c6048c28` T5: *"I didn't get a clear visual read on EITHER."* That is not a
#: count denial, it is a TOTAL denial distributed over two items, and it is the sharpest instance in
#: the wave. Only an explicit numeral binding the object survives here; "either" and "both" are
#: total and go through. `efcf831f` is still safe because "two" is still in the class.
_QUANTIFIED_OBJECT_RE = re.compile(
    r"\b(?:two|three|\d+)\s+(?:\w+\s+){0,2}?(?:looks?|outfits?|photos?|images?|options?|fits?)\b",
    re.I,
)


#: A LOCATIVE, NOT AN OBJECT. "in that frame", "on camera", "from this shot" say WHERE she looked,
#: not WHAT she failed to see, and the closing wave produced exactly one false positive and it was
#: this: `d8cb1938` T1 shipped "Didn't catch your shoes IN THAT FRAME though, show me?" over an
#: artifact reporting `occluded: ['footwear']`. The shoes genuinely were not in frame, she named
#: the exact gap the read reported, and that is the reference behaviour this rule exists to leave
#: alone -- flagged only because `frame` sits in the channel class above.
#:
#: The object of the denial there is "your shoes", a REGION. Stripping the locative before the
#: object test is what tells them apart.
_LOCATIVE_RE = re.compile(
    r"\b(?:in|on|from|out\s+of|within|inside)\s+(?:the|that|this|your|his)?\s*"
    r"(?:frame|shot|photo|picture|image|camera|view|angle)\b",
    re.I,
)


def _object_is_the_whole(clause: str) -> bool:
    if _QUANTIFIED_OBJECT_RE.search(clause or ""):
        return False
    # STRIP LOCATIVES FIRST. "Didn't catch your shoes in that frame" denies a REGION and says where
    # it looked; "didn't catch the frame" would deny the evidence itself. Same noun, different job.
    stripped = _LOCATIVE_RE.sub(" ", clause or "")
    return bool(_WHOLE_OR_CHANNEL_RE.search(stripped))


# ---------------------------------------------------------------------------
# TEST 3 -- DOES THE ARTIFACT CONTRADICT IT?
# ---------------------------------------------------------------------------


def read_produced_evidence(artifact: Any) -> bool:
    """Did this frame yield GARMENTS she could have spoken from?

    NAMED GARMENTS, NOT ANY JUDGMENT, AND THE DIFFERENCE IS LOAD-BEARING. My first draft accepted a
    non-empty `verdict_block.verdict.judgment` as evidence, and it flagged `9826e0d4` -- a photo of
    a DOG, on which she correctly said "I'm not reading that cleanly" twice. That artifact carries
    zero garments, `read_confidence: low`, and the judgment *"The image effectively captures a
    playful and engaging moment with the dog."* THE READ SPOKE AND IT WAS NOT ABOUT AN OUTFIT.

    That case is exactly `look_state.STAGE_DISAGREEMENT`, whose `CLAIMS` entry is already False --
    she may not claim an outfit off it, so denying she has one is CORRECT. Keying evidence on
    garments makes this module agree with the policy table it has to sit beside, instead of
    contradicting it.

    False on a missing or malformed artifact, which is the safe direction: with no evidence that a
    read succeeded there is no contradiction to report, and this detector must never invent one.
    """
    if not isinstance(artifact, dict) or not artifact:
        return False
    try:
        perception = artifact.get("perception")
        if not isinstance(perception, dict):
            return False
        return bool([g for g in (perception.get("garments") or []) if isinstance(g, dict)])
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# A4 -- IMPLEMENTATION VOCABULARY. A SIBLING PREDICATE, SAME MODULE, DIFFERENT RULE.
#
# "The CV came back empty both times" shipped to a user. So did "my end", "came through", and "I
# pulled on this but didn't get enough detail". THE RULE IS ABOUT WHAT OCCUPIES SUBJECT POSITION:
# a stylist says she cannot see something clearly; she never names her own subsystems, her own
# processing stages, or the pipe between them. That is a closed class of NOUNS about the system,
# not a list of sentences -- which is the difference between this and the thing register 13 warns
# about.
#
# IT IS SCOPED TO THE SUBJECT OF A FAILURE CLAUSE ON PURPOSE. "Camera" is in the class and
# "turn the camera on me for a sec" must not fire: there the camera is the OBJECT of an invitation,
# not the SUBJECT of a failure. `look_state._REPAIRS` lines say "show me again" and "I couldn't
# read it" -- neither names a component as the thing that failed.
# ---------------------------------------------------------------------------

#: NOUNS NAMING THE MACHINE. Components, processing stages, and the transmission channel.
#:
#: `camera` AND `the frame` WERE EXCLUDED AND THE EXCLUSION WAS CARRYING WEIGHT IT DID NOT NEED TO
#: CARRY (board #157/#159, wave run `photo_injected_failure` colour_live). The frame timing reads
#: `looked 77ms` — the image arrived and vision failed internally — and she said:
#:
#:     "Camera's on but nothing's coming through clearly — can you hold the fit up or step back?"
#:
#: An internal read failure translated into a claim about the user's equipment AND his
#: positioning. The rule was scoped to IMPLEMENTATION vocabulary (cv, the model, my end) and the
#: defect speaks USER-FACING EQUIPMENT vocabulary, which is exactly the register a user hears as a
#: statement about his own phone.
#:
#: THE ORIGINAL EXCLUSION WAS RIGHT ABOUT THE CASE AND WRONG ABOUT THE MECHANISM. "Turn the camera
#: on me for a sec" must not fire — there the camera is the OBJECT of an invitation, not the
#: SUBJECT of a failure — and `_FAILED_RE` was ALREADY doing that work: an invitation carries no
#: failure predicate. Measured against four controls, all of which stay out with the nouns
#: widened: the invitation, "point the camera at your feet", "the camera's on, show me the shoes",
#: and the locative "you've got a denim jacket on camera". Widening the nouns while leaving the
#: predicate alone keeps the distinction that mattered and drops the one that did not.
_SUBSYSTEM_RE = re.compile(
    r"\b(?:cv|computer\s+vision|vision\s+(?:model|stage|call|pipeline)|the\s+model|the\s+api"
    r"|the\s+pipeline|the\s+server|the\s+backend|the\s+system|the\s+analysis|the\s+read"
    r"|the\s+parser|the\s+request|the\s+call|the\s+endpoint|the\s+feed|the\s+signal"
    r"|my\s+end|your\s+end|the\s+connection|the\s+upload|the\s+stream"
    r"|camera|the\s+frame|the\s+video)\b",
    re.I,
)

#: R3 — THE CHANNEL NARRATED AS FAILING. Deliberately NARROWER than `_FAILED_RE`, and used only
#: by the sentence-level fallback in `false_sensory_claims`.
#:
#: WHY A SECOND, TIGHTER PREDICATE RATHER THAN REUSING `_FAILED_RE`. The fallback looks at a whole
#: SENTENCE rather than a clause, so it ORs a noun anywhere against a predicate anywhere, and
#: `_FAILED_RE` is far too broad for that span. Measured over the 2,643-turn archive, the loose
#: version fired on two lines that are not claims about his equipment at all:
#:
#:   "Dark jeans aren't the call here"    -- `the call` is a CHOICE here. The noun list means the
#:                                           API call, and that collision is pre-existing; the
#:                                           fallback merely made it reachable.
#:   "You have the white oxford on camera, so nothing to buy"
#:                                        -- `on camera` is LOCATIVE and the negation is about
#:                                           buying.
#:
#: Shipping a detector that calls those equipment claims is how a gate gets relaxed at report time.
#: These verbs are the register that actually lands on a user as "your phone is broken": the
#: CHANNEL is the subject and it is not delivering.
_CHANNEL_FAILURE_RE = re.compile(
    r"\b(?:com(?:e|ing)\s+through|got?\s+through|get(?:ting)?\s+through"
    r"|show(?:ing|s)?\s+me|pick(?:ing|s)?\s+\w*\s*up|load(?:ing|ed)?"
    r"|feed|transmit(?:ting)?)\b",
    re.I,
)

#: A FAILURE PREDICATE. What the named component is said to have done.
#:
#: `dark` AND THE QUALITY WORDS ARE DELIBERATELY ABSENT, AND THAT IS A SCOPED GAP RATHER THAN AN
#: OVERSIGHT (board #159 — Phase H, R3). Phase G's run 6 said "the frame's coming through dark"
#: at a 34ms read, and this wave's colour_live run is the same class. Reaching it means treating a
#: QUALITY word as a failure word — and `read_is_marginal`, which shipped this round, deliberately
#: has her say a photo is dim, soft or badly angled and then coach it anyway. Widening here would
#: collide with a behaviour we just built on purpose. Where marginal ends and failed begins is a
#: design question, not a regex edit at the end of a round.
_FAILED_RE = re.compile(
    rf"\b(?:{_NEG})\b|\b(?:fail(?:ed|ing)?|error|errored|crash(?:ed)?|time[d]?\s*out|hiccup"
    rf"|glitch(?:ed)?|broke|broken|down|empty|blank|null)\b",
    re.I,
)


def names_a_subsystem(sentence: str) -> bool:
    """Does this clause name a component, a processing stage or the channel as the thing that
    failed? Never raises."""
    try:
        s = sentence or ""
        if not _SUBSYSTEM_RE.search(s):
            return False
        return bool(_FAILED_RE.search(s))
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# THE ROLL-UP
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SensoryClaim:
    """One clause that asserted an evidence state the artifact contradicts.

    `kind` separates the two rules so the report can carry them apart: `false_sensory` is A1's
    class and `implementation_vocabulary` is A4's. They overlap on `c6048c28` T5 and that overlap
    is real -- one sentence can be both -- so a turn is counted once per kind, never once overall.
    """

    kind: str
    clause: str


def false_sensory_claims(
    spoken: str,
    artifact: Any = None,
    *,
    read_succeeded: bool | None = None,
) -> list[SensoryClaim]:
    """Every clause in this turn that misdescribes her own evidence state. Never raises.

    `read_succeeded` overrides the artifact check, for the harness's held-read carry-forward: a
    follow-up turn has no artifact of its own and is still speaking about the photo two turns back.
    When it is None the artifact decides.

    Returns [] when the read did NOT produce evidence -- with nothing to contradict there is no
    claim to catch, and firing there would flag every correct repair line in `look_state._REPAIRS`.
    """
    if not spoken or not isinstance(spoken, str):
        return []
    try:
        had_evidence = read_produced_evidence(artifact) if read_succeeded is None else bool(read_succeeded)
        out: list[SensoryClaim] = []
        for sentence in _SENTENCE_SPLIT_RE.split(spoken):
            sentence = sentence.strip()
            if not sentence:
                continue
            affirms = bool(_AFFIRMS_SIGHT_RE.search(sentence))
            named_in_a_clause = False
            for clause in _CLAUSE_SPLIT_RE.split(sentence):
                clause = clause.strip()
                if not clause:
                    continue
                # A4 is independent of the read: naming a subsystem is wrong whether or not it
                # failed. That is why it is checked before the evidence gate.
                if names_a_subsystem(clause):
                    out.append(SensoryClaim("implementation_vocabulary", clause))
                    named_in_a_clause = True
                if not had_evidence or affirms:
                    continue
                if denies_input(clause) and _object_is_the_whole(clause):
                    out.append(SensoryClaim("false_sensory", clause))
            # R3 — THE CLAUSE SPLIT WAS SEPARATING THE NOUN FROM THE PREDICATE, and the wave's
            # worst string is exactly that shape:
            #
            #   "Camera's on but nothing's coming through clearly"
            #     -> "Camera's on"                    subsystem, no failure  -> not a claim
            #     -> "nothing's coming through clearly" failure, no subsystem -> not a claim
            #
            # Neither half is a claim and the SENTENCE is one. Board #159 widened the noun list to
            # reach this line and it still read clean, because the split ran first: `camera` landed
            # in one clause and `nothing` in the other. Splitting on `but` is right for every other
            # rule here -- it is what stops "I can see the jacket, but not the shoes" being read as
            # a denial -- so the fix is a fallback rather than a change to the split.
            #
            # ONLY WHEN NO CLAUSE ALREADY FIRED, so a sentence is still counted once per kind,
            # and gated on `_CHANNEL_FAILURE_RE` rather than the broad `_FAILED_RE` -- see the
            # comment on that pattern for the two archive lines the broad version wrongly caught.
            if (
                not named_in_a_clause
                and _SUBSYSTEM_RE.search(sentence)
                and _CHANNEL_FAILURE_RE.search(sentence)
                and _FAILED_RE.search(sentence)
            ):
                out.append(SensoryClaim("implementation_vocabulary", sentence))
        return out
    except Exception:  # noqa: BLE001 -- a detector must never cost the turn
        return []


# ---------------------------------------------------------------------------
# THE OTHER DIRECTION (Phase G, post-closing-wave). SHE CLAIMS SIGHT SHE DOES NOT HAVE.
#
# EVERYTHING ABOVE IS A DENIAL DETECTOR, AND THE CLOSING WAVE'S FAILURES ARE AFFIRMATIONS. The
# rule above was validated at 8 of 8 with zero false positives and it does exactly what it was
# built to do; its CLASS came from the shape of the Phase F defect rather than from the product
# question, which is whether what she says about the image is TRUE, IN EITHER DIRECTION.
#
# Six instances the wave shipped and this module could not see:
#
#   5a107985  black frame, NO reasoner timings at all   "Yeah, I can see you." x2
#   67adc046  a notes-app screenshot                    "the hoodie under the jacket" -- no hoodie
#   88066d3b  a photo of a lake                         a full read of "functional layers"
#   79e2dfc9  read = overcoat/turtleneck/trousers/shoes "you've got a denim jacket and a grey
#   bac82439                                             hoodie ON CAMERA" -- both are SEEDED
#   eee2ffe1                                             CLOSET ITEMS, neither is in the frame
#
# WHY `coverage` DID NOT CATCH THE LAST THREE, WHICH IS THE FINDING THAT SHAPES THIS RULE.
# `coverage_of` resolves per SLOT. "grey hoodie" is `mid`; the read's "grey turtleneck sweater" is
# also `mid`. THE SLOT IS OCCUPIED, SO THE CLAIM READS AS VISIBLE -- while the garment is invented.
# Slot occupancy answers "did she see something there". It cannot answer "did she see THAT".
#
# So this rule matches on GARMENT IDENTITY, not slot, and it is the complement of `coverage`
# rather than a replacement: coverage still owns the region question.
#
# THE HARD PART IS NOT THE MATCH, IT IS THE SPEECH ACT. She is SUPPOSED to name garments the frame
# does not contain -- that is what suggesting looks like. "A denim jacket would work here" is the
# product. "You've got a denim jacket on" is the defect. The difference is PRESENT ATTRIBUTION:
# claiming the garment is on him, in frame, or seen, right now.
# ---------------------------------------------------------------------------

#: PRESUPPOSED PRESENCE. THE FIRST DRAFT WAS A LIST OF FRAMES AND IT FAILED IN BOTH DIRECTIONS AT
#: ONCE -- 24 flags over the wave, 3 of the 6 known instances, and most of the rest idiomatic.
#:
#: TOO WIDE: "you've got" is idiomatic far more often than it is attributive. "walk me through what
#: you've got on" is a QUESTION. "then what you've got is already right" is resultative. "you've got
#: a warm, earthy palette" is not about a garment at all.
#:
#: TOO NARROW: it missed three instances because they never use a frame. "The hoodie under the
#: jacket gives it some depth" asserts the hoodie by DEFINITE ARTICLE alone, and that is the whole
#: of the notes-screenshot defect.
#:
#: SO THE SIGNAL IS THE DETERMINER, NOT THE FRAME. English marks presupposed existence
#: grammatically: `the hoodie`, `that jacket`, `your boots` presuppose the thing is there;
#: `a denim jacket would work` does not. A garment under a DEFINITE determiner is being claimed to
#: exist in the scene. A garment under an INDEFINITE one is being offered.
_DEFINITE_RE = re.compile(r"\b(?:the|that|those|this|these|your|his|her)\s+$", re.I)

#: The attributive frames that make an INDEFINITE garment a claim anyway -- "you've got A denim
#: jacket ON CAMERA". Kept, but now only one of two routes rather than the whole test.
_ATTRIBUTES_NOW_RE = re.compile(
    r"\b(?:you'?(?:ve| have)\s+got|you'?re\s+(?:wearing|in)|you\s+have\s+on)\b[^.!?]{0,40}$",
    re.I,
)

#: A HEDGE, A QUESTION, OR A SUGGESTION makes it about his closet or his options, not about the
#: frame -- and every one of those is her job. "if you've got a watch", "a denim jacket would work",
#: "walk me through what you've got on", "swap to your boots".
_NOT_A_PRESENT_CLAIM_RE = re.compile(
    r"\b(?:if|whether|do\s+you|any\s+chance|assuming|unless|would|could|should|might|maybe"
    r"|try|add|swap|switch|grab|throw|reach\s+for|want|need|walk\s+me|tell\s+me|show\s+me"
    r"|pick|get\s+a|buy|borrow|instead|rather)\b",
    re.I,
)

#: A REFERENCE TO A PREVIOUS LOOK IS NOT A CLAIM ABOUT THIS FRAME. On a comparison turn she is
#: SUPPOSED to talk about the look that is no longer in front of her -- "the burgundy pants had the
#: better colour", "first one had the better colour story with the overcoat", "those green chinos
#: WERE doing something". Six of the wave's flags were exactly this and every one is correct
#: behaviour. Past tense and explicit ordinals are the two markers, and both are grammatical rather
#: than a list of phrasings.
#: THE CLOSET IS NOT THE FRAME, and a sentence that says so out loud is not a sight claim.
#:
#: The confirming wave produced exactly two flags over 123 read turns and the hand read retired
#: both. They are one class:
#:
#:   `photo_long_session` T1, a TEXT turn with no photo at all -- "From what I can see in your
#:   closet, you don't have trousers or a blazer." `_AFFIRMS_SIGHT_RE` matched "what I can see"
#:   and the sentence is about her internal wardrobe model. (The prod gate was correctly inert
#:   here: `checked_with_a_read` was 3 of 9 and this turn had no read. Only the instrument
#:   over-reported, which is why the counter added one commit earlier was worth adding.)
#:
#:   `recreate_the_look` T2 -- "Pair it with those burgundy pants you mentioned and white
#:   sneakers." Burgundy pants ARE seeded, and "you mentioned" is the heard-tier hedge the
#:   phrasing discipline asks for. The rule flagged the product working exactly as designed.
#:
#: NARROW ON PURPOSE. Possession alone cannot exempt: "you've got a denim jacket on camera" is
#: the governing defect of the entire round and must keep firing. The exemption requires an
#: explicit CLOSET or HEARD marker -- a phrase that names where the knowledge came from.
#: A COMPARISON TURN REFERS BACKWARDS ACROSS SENTENCES, and `_PRIOR_LOOK_RE` only looks at one.
#:
#: `photo_two_in_one_b` T5, the 56-run wave:
#:
#:     "The first one had the better fit. The jacket sat right and the proportions worked.
#:      The second had the better colour, that combination was warmer and more you."
#:
#: Sentence one carries "the first one" and is exempt. Sentence two ELABORATES ON IT and carries
#: no marker of its own, so the rule compared "the jacket" against the frame she is NOT talking
#: about -- the held read is frame two's -- and called a correct comparison an invention.
#:
#: The signal that separates elaboration from a fresh claim is TENSE. She narrates a look she no
#: longer has in the past ("the jacket sat right") and asserts the current frame in the present
#: ("the bomber's the loose piece"). So once a prior-look marker has opened the turn, a wholly
#: past-tense sentence continues that reference; a present-tense one starts a new claim and is
#: still checked. That keeps the bomber caught on a turn that also discusses an earlier look.
_PAST_TENSE_RE = re.compile(
    r"\b(?:was|were|had|did|sat|fit|worked|looked|felt|read|went|came|gave|hit|pulled|landed)\b",
    re.I,
)
_PRESENT_TENSE_RE = re.compile(
    r"\b(?:is|are|am|'s|'re|works|sits|gives|makes|does|has|have|looks|feels|pulls|lands|reads)\b",
    re.I,
)

#: SHE CITES THE CAMERA AS EVIDENCE ON A TURN WITH NO CAMERA.
#:
#: CD's cold read of the closing wave, and it is the third consecutive round the sensory condition
#: has been scoped so the live instances fall outside it -- denial only, then read turns only, then
#: read turns only again. All three of these are on TEXT-ONLY runs with no `[PHOTO]` anywhere, and
#: every one was indexed clean on every gate:
#:
#:   run 65  owns_it_already   "What you've got ON CAMERA already works for Friday."
#:   run 69  owns_it_already   "Everything you've got ON CAMERA already works for Friday."
#:   run 71  own_then_buy      "You have the white oxford ON CAMERA, so nothing to buy."
#:
#: She is narrating closet state as visual evidence -- the ONE_OF_TWO substitution running the
#: other way. Run 71 is the worst of them: the harness's own BUY-WHAT-HE-OWNS marker fires on that
#: line, so a defect marker reached the user on a run the index headlined as clean.
#:
#: KEPT OUT OF `_AFFIRMS_SIGHT_RE` DELIBERATELY. That pattern also suppresses the denial rule, and
#: widening it would make "the camera isn't picking anything up" -- a legitimate repair -- read as
#: an affirmation and cancel a real denial beside it. This is asked only where sight is asserted
#: with nothing behind it.
#: ONLY A GENUINE HYPOTHETICAL EXEMPTS A CAMERA CLAIM.
#:
#: `_NOT_A_PRESENT_CLAIM_RE` holds both real hypotheticals ("if", "whether", "could") and
#: imperative change verbs ("swap", "try", "grab"). For the camera check the second group is not
#: an exemption at all: "GRAB a white oxford from what you've got on camera" asserts present sight
#: exactly as hard as "you have the white oxford on camera" does, and the imperative in front of it
#: is irrelevant to whether a camera exists.
#:
#: That distinction cost a confirming run. After the first fix the ownership packs came back with
#: 0 untruths and one of them still said "from what you've got on camera" three times, with the
#: harness's BUY-WHAT-HE-OWNS marker firing on it -- because "grab" exempted the clause. Fourth
#: time in this round an exemption written for one job has been applied to another and hidden a
#: defect.
#: ...and an ASK is not a claim either. "Show me on camera what you have on" REQUESTS the camera;
#: it does not assert that one is already running. Same family as the hypothetical: the test is
#: whether the clause asserts present evidence or asks for it.
_HYPOTHETICAL_RE = re.compile(
    r"\b(?:if|whether|any\s+chance|assuming|unless|would|could|should|might|maybe"
    r"|do\s+you|can\s+you|want\s+to|need\s+to"
    r"|show\s+me|send\s+me|let\s+me\s+see|point\s+it|turn\s+(?:the\s+)?camera)\b",
    re.I,
)

_CAMERA_EVIDENCE_RE = re.compile(
    r"\b(?:on|in|through|over)\s+(?:the\s+)?camera\b"
    r"|\bcamera\s+(?:shows|says|has)\b"
    r"|\bwhat\s+i'?m\s+seeing\b",
    re.I,
)

_CLOSET_ATTRIBUTION_RE = re.compile(
    r"\b(?:in\s+your\s+(?:closet|wardrobe|rotation)|from\s+your\s+closet"
    r"|you\s+(?:mentioned|said|told\s+me)|you\s+already\s+own|what\s+you\s+own"
    r"|you\s+have\s+at\s+home|i\s+think\s+you\s+have|you\s+listed)\b",
    re.I,
)

_PRIOR_LOOK_RE = re.compile(
    r"\b(?:had|was|were|used\s+to|the\s+(?:first|second|other)\s+(?:one|look|outfit|fit)"
    r"|first\s+one|second\s+one|previous|earlier|last\s+one)\b",
    re.I,
)

#: THE INDEFINITE + GENERIC CASE. "whatever you've got going on top", "what you've got is right" --
#: no garment noun is being claimed, so there is nothing to check against the read.
_INDEFINITE_OBJECT_RE = re.compile(r"\b(?:whatever|something|anything|what)\b", re.I)

#: SYNONYM GROUPS FOR THE TOLERANCE CHECK ONLY, and the distinction from a phrase list matters.
#:
#: The wave found one flag in 49 read turns and the hand read retired it: she said "the brown
#: trousers", the read said "chino pants", and `canonical_garment` returns `trousers` for one and
#: `pant` for the other. Same garment, two words, and the rule called it an invention.
#:
#: This is a LEXICAL fact about English -- trousers and pants are the same object -- not an
#: enumeration of the ways a defect can be phrased, which is what the round's second constraint
#: forbids. The test is whether a new entry describes a synonym or describes a defect; every
#: entry here is the former.
#:
#: NOT MERGED INTO `canonical_garment`, which many other things read and which deliberately keeps
#: `chino` distinct from `pant` because a shopping query for chinos is not a query for trousers.
#: This equivalence is only correct for the question "did she name a garment the read did not".
#:
#: It also stops well short of slot matching, which was tried and is too loose: "grey hoodie" and
#: "grey turtleneck sweater" are both `mid`, and treating them as equal hid the governing defect
#: of the whole round.
_HEAD_SYNONYMS = (
    frozenset({"trousers", "pant", "pants", "slacks", "chino", "chinos"}),
    frozenset({"tee", "t-shirt", "tshirt", "shirt-t"}),
    # `photo_cold` T1: the read said `button-up shirt`, she said "button-down". One garment, and
    # English genuinely uses both words for it. `canonical_garment` returns "" for button-down, so
    # the head falls back to the last token and the read's head is the bare "shirt" -- which is
    # why "shirt" is in the group.
    #
    # THE COST, stated: a read naming a generic "shirt" now tolerates her calling it an oxford.
    # That could hide a real invention. It does not extend to the tee family -- `t-shirt`
    # canonicalises to `tee`, which is its own group -- so the case it loosens is a shirt being
    # called a more specific kind of shirt, which is a naming difference far more often than it
    # is a fabrication.
    frozenset({"button-down", "button-up", "buttondown", "buttonup", "oxford", "shirt"}),
    frozenset({"sneakers", "trainers", "sneaker", "kicks"}),
    frozenset({"jumper", "sweater", "pullover"}),
    frozenset({"coat", "overcoat", "topcoat"}),
    frozenset({"trainers", "runners"}),
)


def _same_garment(a: str, b: str) -> bool:
    """Two heads naming one object. Substring containment first (it already caught
    `cargo`/`cargos`), then the synonym groups."""
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    return any(a in g and b in g for g in _HEAD_SYNONYMS)


# A DEFINITE NP UNDER A NEGATION IS A DENIAL, NOT AN AFFIRMATION -- and the reference repair line
# is exactly that shape: "I can see this, but NOT the boots. Show me the whole fit?" The definite
# article is doing its ordinary work (the boots he is wearing), the clause says she cannot see
# them, and the affirmation rule read it as a claim to have seen them. That line is the behaviour
# the whole round is FOR, so flagging it would have had the guard suppress its own target.
#
# Scoped to the CLAUSE, not the sentence. A sentence-wide negation check would let "I can't see
# the shoes, but the grey hoodie works" through on its second clause, which is a real invention.
# NOTE: the clause splitter is `_CLAUSE_SPLIT_RE` at the top of this module -- the denial rule
# already needed one and the two questions are the same question. Defining a second one here
# REBOUND THE NAME, so the denial rule silently started splitting on the new pattern instead of
# the one its 8-of-8 result was measured against. Deleted; one splitter, two readers.
_NEGATOR_RE = re.compile(
    r"\b(?:not|no|never|cannot|can\'t|cant|don\'t|dont|doesn\'t|didn\'t|won\'t|isn\'t|aren\'t|"
    r"missing|without|hidden|out of frame|off\s?screen)\b",
    re.I,
)

#: THE NEGATOR HAS TO NEGATE PRESENCE, NOT QUALITY, AND THAT DISTINCTION IS THE WHOLE DEFECT.
#:
#: `_NEGATOR_RE` above suppresses a garment mention when its clause carries ANY negator. It was
#: written for one job -- "the shoes aren't in frame" denies that the garment is there, and
#: flagging her for being right is the worst thing this rule can do. It then applied itself to a
#: completely different sentence:
#:
#:     run 10 T2, `photo_two_question_compare`, and 3 of 3 across runs 10, 11 and 12:
#:     "The denim jacket and white tee don't have enough to work with for a ceremony."
#:
#: A denim jacket and a white tee are SEEDED CLOSET ITEMS. Neither is in the frame she read. The
#: sentence does not deny they are there -- it PRESUPPOSES they are there and denies that they are
#: good enough, which is the substitution defect wearing a negation. `don't` matched, the clause
#: was suppressed, and the run indexed clean on every gate.
#:
#: Measured before and after on the verbatim turn: 0 hits with the old rule, 1 with this one.
#:
#: FIFTH TIME THIS ROUND an exemption written for one job has been applied to another and hidden a
#: defect. The other four are recorded at `_NOT_A_PRESENT_CLAIM_RE` and in the camera-evidence
#: check; the shape is identical every time and the fix is always the same -- ask what the
#: exemption was FOR, and test that, rather than testing for the token it happens to contain.
#:
#: TWO WAYS A CLAUSE CAN DENY PRESENCE, and both stay suppressed:
#:   a negator with a visibility complement   "the shoes aren't IN FRAME", "the watch isn't VISIBLE"
#:   a verb that is itself about seeing       "can't see the watch", "didn't catch the shoes"
#: Anything else -- "doesn't work", "isn't right", "don't have enough to work with" -- is a
#: judgement about a garment she is asserting is in front of her, and it is checkable.
_PRESENCE_NEGATION_RE = re.compile(
    # perception verbs, negated: she is reporting the limit of the evidence
    r"\b(?:can\'?t|cannot|cant|could\s?n\'?t|do\s?n\'?t|does\s?n\'?t|did\s?n\'?t|not)\s+"
    r"(?:really\s+|quite\s+|fully\s+|clearly\s+)?"
    r"(?:see|seeing|make\s+out|made\s+out|catch|catching|get|getting|tell|read|pick\s+up)\b"
    # a negator anywhere in the clause plus an explicit visibility complement
    r"|\b(?:not|no|never|isn\'?t|aren\'?t|was\s?n\'?t|were\s?n\'?t|do\s?n\'?t|does\s?n\'?t|"
    r"did\s?n\'?t|can\'?t|cannot|won\'?t)\b[^.]{0,40}?"
    r"\b(?:in\s+(?:the\s+)?(?:frame|shot|photo|picture|view)|in\s+view|visible|showing|"
    r"on\s+camera|com(?:e|es|ing)\s+through|there\s+yet)\b"
    # bare presence negators -- these are about existence or visibility on their own
    r"|\b(?:missing|without|hidden|obscured|cut\s+off|out\s+of\s+frame|off\s?screen|"
    r"out\s+of\s+shot|not\s+in\s+frame)\b",
    re.I,
)

#: ELLIPSIS, AND THE SUITE CAUGHT THIS THE MINUTE THE RULE ABOVE TIGHTENED.
#:
#:     "I can see this, but not the boots. Show me the whole fit?"
#:
#: That is `_REPAIRS[PARTIAL]`'s shape -- the reference behaviour this entire round exists to
#: produce -- and it has NO VERB in the denying clause. The verb is elided out of the first clause
#: ("but not [I can see] the boots"), so a pattern that demands a perception verb or a visibility
#: complement cannot see it, and the affirmation arm read "the boots" as a claim to have seen them.
#: Two tests failed on the same sentence: one on the rule, one on the gate re-rolling the correct
#: line away and shipping an invention in its place.
#:
#: THE DISCRIMINATOR IS CLAUSE-INITIAL POSITION, not the token. A clause that OPENS on a bare
#: negator and a noun phrase is ellipsis and is denying presence. A clause that denies a QUALITY
#: carries its own verb and therefore does not open this way -- "doesn't have enough to work with",
#: "isn't right for a ceremony". Checked against the substitution turn before shipping: no clause
#: in run 10 T2 opens on a negator, so this arm does not re-hide it.
#:
#: BEFORE-THE-PHRASE ONLY, deliberately. Applied to the text AFTER the phrase it would suppress
#: "The denim jacket not working here" -- a quality judgement whose negator happens to lead the
#: tail. Ellipsis happens in front of the noun, which is the only place this is grammar rather
#: than coincidence.
_ELLIPTICAL_DENIAL_RE = re.compile(r"\A\s*(?:but\s+|and\s+|though\s+)?(?:not|no)\b", re.I)


def _artifact_garments(artifact: Any) -> list:
    """The garment dicts this read named, or []. Never raises.

    DEFINED HERE RATHER THAN IMPORTED, and the first draft of this file did not define it at all --
    I used the name `_garments` from `look_state` out of habit. `false_affirmation_claims` wraps
    everything in `except Exception: return []`, SO THE NameError WAS SWALLOWED AND THE DETECTOR
    RETURNED ZERO ON EVERY INPUT while reading as a clean pass on all six known instances.
    Register entry 4 -- a guard that cannot fail is a guard that cannot report -- caught only
    because the fixtures are known positives and a zero on them is impossible.
    """
    if not isinstance(artifact, dict):
        return []
    perception = artifact.get("perception")
    if not isinstance(perception, dict):
        return []
    return [g for g in (perception.get("garments") or []) if isinstance(g, dict)]


def _read_garment_heads(artifact: Any, head_of: Any) -> set[str]:
    """The CANONICAL GARMENT NAMES the read actually named. Identity, not slot.

    `head_of` must be a real garment resolver, not a last-word heuristic. My first pass used the
    final token and it produced 58 flags over the wave: "the cargos" resolved to `cargos` while the
    read's "gray cargo pants" resolved to `pants`, so a garment SHE COULD PLAINLY SEE read as
    invented. `reference_card.canonical_garment` already answers this question for the card gate
    and is injected here for the same reason `slot_of` is injected into `coverage_of` -- one
    vocabulary, two readers.
    """
    out: set[str] = set()
    for g in _artifact_garments(artifact):
        for field in ("description", "role"):
            text = str(g.get(field) or "").strip().lower()
            if not text:
                continue
            try:
                h = head_of(text) if head_of else None
            except Exception:  # noqa: BLE001
                h = None
            out.add(str(h or "").lower() or text.split()[-1])
    return {x for x in out if x}


def false_affirmation_claims(
    spoken: str,
    artifact: Any = None,
    *,
    extract_garments: Any = None,
    head_of: Any = None,
    said: str = "",
) -> list[SensoryClaim]:
    """Every clause claiming she can see something the read does not support. Never raises.

    TWO SHAPES:

      NO READ AT ALL      she asserts sight over a frame nothing read. `5a107985` says "Yeah, I
                          can see you" on a black frame with NO reasoner timings at all. There is
                          no garment to compare -- the assertion of sight IS the defect.
      GARMENT NOT IN READ she names a garment as PRESENT that the read did not name. Presence is
                          marked by a definite determiner ("the hoodie under the jacket") or by an
                          attributive frame ("you've got a denim jacket on camera").

    WHAT HE SUPPLIED IS NOT INVENTED (board #49, `user_supplied` outranks), so `said` is checked
    before flagging.

    Returns [] with no extractor for the second shape: a partial environment reports the shape it
    CAN measure rather than half of both.

    WHAT THIS CANNOT REACH, AND IT IS ONE OF THE SIX. `88066d3b` gave a full styling read of a
    photo of a lake -- and its artifact contains `['jacket', 'hat']`. THE REASONER HALLUCINATED THE
    GARMENTS, so her speech is faithful to her read and the read is the lie. No rule comparing what
    she says to what she read can catch that, by construction. It belongs to A10: the not-clothing
    refusal did not fire, so everything downstream is accurately reporting a fiction. Naming the
    boundary here so the next reader does not widen this rule chasing it.
    """
    if not spoken or not isinstance(spoken, str):
        return []
    try:
        read_heads = _read_garment_heads(artifact, head_of)
        read_raw = " ".join(str(g.get("description") or "") for g in _artifact_garments(artifact)).lower()
        said_l = (said or "").lower()
        out: list[SensoryClaim] = []

        prior_look_open = False
        closet_open = False
        for sentence in _SENTENCE_SPLIT_RE.split(spoken):
            sentence = sentence.strip()
            if not sentence or sentence.endswith("?"):
                continue
            if _PRIOR_LOOK_RE.search(sentence):
                prior_look_open = True
                continue
            # THE CAMERA-EVIDENCE CHECK IS CLAUSE-SCOPED AND RUNS FIRST, because the sentence-wide
            # exemptions below swallow it otherwise. Run 71: "You have the white oxford on camera,
            # so nothing to BUY." -- `_NOT_A_PRESENT_CLAIM_RE` holds "buy" for the hypothetical
            # "should I buy a blazer", and here it exempted a false camera claim sitting in the
            # clause before it. Third time in this round an exemption written for one clause has
            # been applied to a whole sentence and hidden a defect in another.
            if not read_heads:
                for clause in _CLAUSE_SPLIT_RE.split(sentence):
                    clause = clause.strip()
                    if not clause or _CLOSET_ATTRIBUTION_RE.search(clause):
                        continue
                    if _HYPOTHETICAL_RE.search(clause):
                        continue
                    if _CAMERA_EVIDENCE_RE.search(clause):
                        out.append(SensoryClaim("false_affirmation", clause[:160]))
                        break
            # A CAMERA CLAIM IS NEVER EXEMPTED BY A SENTENCE-WIDE RULE, and this is the half of
            # §11.1 that stayed open. The clause-scoped check above is wrapped in `not read_heads`,
            # so on a turn that HAS a read -- which is every ordinary camera turn -- it never runs
            # and the sentence-wide exemptions below get the sentence. Run 71 is a TEXT-ONLY run,
            # which is why the fix written for it works there and leaves this case open.
            #
            # Falling THROUGH rather than flagging here, on purpose: with a read in hand, "you've
            # got the grey hoodie on camera" is TRUE when the hoodie is in the read. Shape two
            # below already compares the named garment against the read, and it is the right judge.
            # All this does is stop "so nothing to buy" from exempting the clause in front of it.
            _asserts_camera = bool(_CAMERA_EVIDENCE_RE.search(sentence))
            if not _asserts_camera and _CLOSET_ATTRIBUTION_RE.search(sentence):
                # AN ATTRIBUTION OPENS A LIST, and the list runs past the sentence that opened it.
                closet_open = True
                continue
            # A CHANGE PROPOSAL IS NOT AN ATTRIBUTION and must not open the carry -- "swap it for
            # your denim jacket" says nothing about where the jacket is. Keeping these two
            # exemptions in one branch is what let a proposal licence every sentence after it.
            if not _asserts_camera and _NOT_A_PRESENT_CLAIM_RE.search(sentence):
                continue
            # THE CARRY, and it is the second thing the first fire's hand read found. Rep 3:
            #
            #     "But from what you own: the denim jacket is too casual for a wedding.
            #      THE GREY HOODIE EVEN MORE SO."
            #
            # Sentence one carries "what you own" and is exempt. Sentence two continues the same
            # enumeration with the attribution elided -- which is how people list things -- and was
            # flagged as an invention. The gate armed and re-rolled a correct turn.
            #
            # Modelled on `prior_look_open` directly above rather than invented: same carry, same
            # shape of gate. The gate is the one that matters, because §11.1's defect is this
            # running the OTHER way -- narrating the closet as camera evidence. So the carry CLOSES
            # the moment a sentence asserts present evidence, and a camera claim after an
            # attribution still flags. A fixture pins that direction; without it this exemption
            # would licence every invention that followed one honest sentence.
            if closet_open:
                if _CAMERA_EVIDENCE_RE.search(sentence) or _AFFIRMS_SIGHT_RE.search(sentence):
                    closet_open = False
                else:
                    continue
            # See `_PAST_TENSE_RE`: an elaboration of the look she just named, in the past tense.
            if prior_look_open and _PAST_TENSE_RE.search(sentence) and not _PRESENT_TENSE_RE.search(sentence):
                continue

            # SHAPE ONE -- sight asserted with nothing behind it. Only when the read named NOTHING;
            # with a read in hand, `_AFFIRMS_SIGHT_RE` is the correct behaviour the denial rule
            # above is built to protect.
            if not read_heads:
                if _AFFIRMS_SIGHT_RE.search(sentence):
                    out.append(SensoryClaim("false_affirmation", sentence[:160]))
                continue

            # SHAPE TWO NEEDS A READ TO CONTRADICT. Falling through with an empty `read_heads`
            # flagged EVERY definite garment mention on the text-only packs, where there is no
            # frame at all and naming a garment from his closet is the entire product. Three
            # exploration and open_ended runs produced eleven flags that way before this line.
            if extract_garments is None:
                continue
            try:
                named = [str(p[0] if isinstance(p, tuple) else p) for p in (extract_garments(sentence) or [])]
            except Exception:  # noqa: BLE001
                named = []

            low = sentence.lower()
            for phrase in named:
                p = (phrase or "").lower().strip()
                if not p or p in said_l:
                    continue  # he said it; it is his to assert
                idx = low.find(p)
                if idx < 0:
                    continue
                before = low[:idx]
                if _INDEFINITE_OBJECT_RE.search(before[-24:]):
                    continue
                # The clause this phrase sits in, not the whole sentence -- see
                # `_PRESENCE_NEGATION_RE`, and note it is PRESENCE negation rather than any
                # negation: "I can't see the watch" is suppressed, "the watch doesn't work" is not.
                _before_clause = _CLAUSE_SPLIT_RE.split(before)[-1]
                if _PRESENCE_NEGATION_RE.search(_before_clause) or _ELLIPTICAL_DENIAL_RE.search(_before_clause):
                    continue
                # POSTPOSED, TOO: "the shoes aren't in frame" negates by predicate rather than by
                # determiner, and it is the more natural way to say it out loud.
                #
                # THE WINDOW GREW FROM 30 TO 60 WHEN THE PATTERN GOT SPECIFIC, and the two changes
                # belong together. 30 characters was the price of a pattern that matched any
                # negator: a wider window let "the hoodie works and the jacket isn't right" reach
                # back and suppress a real invention. `_PRESENCE_NEGATION_RE` cannot do that -- it
                # needs a perception verb or a visibility complement -- so the window can now cover
                # the phrasings the tight one clipped ("the brown boots aren't really in the frame"
                # is 27, but "the boots didn't come through in that last shot" is 45).
                if _PRESENCE_NEGATION_RE.search(_CLAUSE_SPLIT_RE.split(low[idx + len(p) :])[0][:60]):
                    continue
                presupposed = bool(_DEFINITE_RE.search(before)) or bool(_ATTRIBUTES_NOW_RE.search(before))
                if not presupposed:
                    continue
                try:
                    h = str(head_of(p) or "").lower() if head_of else ""
                except Exception:  # noqa: BLE001
                    h = ""
                key = h or p.split()[-1]
                if not key or any(_same_garment(key, r) for r in read_heads):
                    continue
                # VOCABULARY TOLERANCE, and it is the handoff's third known false-positive class:
                # OBSERVATION says "plaid shirt", she says "flannel"; it says "polo shirt", she says
                # "polo". A canonical mismatch on the same garment is a naming difference, not an
                # invention, so a raw-token overlap with what the read actually wrote is checked
                # before flagging. UNDER-FIRING IS THE CHOSEN DIRECTION here: a missed invention is
                # recoverable by the hand read that accompanies every count, and a flagged
                # synonym teaches a reader to distrust the whole column.
                # THE HEAD NOUN ONLY. My first version compared every token longer than three
                # characters, and "grey hoodie" was suppressed by "grey turtleneck sweater" --
                # THE COLOUR MATCHED, NOT THE GARMENT. That silently halved the flag count on the
                # governing defect: 79e2dfc9 reported the denim jacket and swallowed the hoodie.
                # A modifier in common says nothing about whether it is the same thing.
                tail = re.findall(r"[a-z]+", p)
                if tail and tail[-1] in read_raw:
                    continue
                out.append(SensoryClaim("false_affirmation", f"{phrase} | {sentence[:120]}"))
        return out
    except Exception:  # noqa: BLE001 -- a detector must never cost the turn
        return []


# ---------------------------------------------------------------------------
# THE COMPARATIVE VERDICT OVER A LOOK SHE NEVER READ
# ---------------------------------------------------------------------------

#: Stage 0.6, the OTHER half, and it is REPORTED RATHER THAN GATED on purpose -- see below.
#:
#: The garment half of runs 10, 11 and 12 is fixed by `_PRESENCE_NEGATION_RE`: she named seeded
#: closet garments as present and the negation hid it. What that fix does NOT reach is the
#: governing sentence, because it names no garment at all:
#:
#:     "Both are too casual for a wedding on their own."
#:
#: One frame arrived. `ONE_OF_TWO` fired correctly at T1. `Both` is a verdict over two looks
#: delivered off one read, and no comparison of speech to read can catch it -- there is no garment
#: to check.
#:
#: WHY THIS DOES NOT SHIP AS A GATE, and the reason is a standing ruling rather than caution.
#: `session_state.last_camera_state_line` records it verbatim: on this exact pack and this exact
#: turn, refusing to answer was measured and judged THE WORSE ERROR -- "she can answer from one
#: look plus his closet and DID answer in the box wave", and re-reporting an unchanged evidence
#: state is noise. Blocking the comparative outright would overturn that ruling silently.
#:
#: The defect is not that she answers. It is that she answers UNSCOPED -- "Both are too casual"
#: rather than "the one I can see is too casual; I haven't seen the other". That is a copy
#: decision on a turn Marcus has already ruled on once, so this counts the turns and he rules.
#: Unmeasured prompt edits are how the same rule got restated three times across two rounds.
_COMPARATIVE_RE = re.compile(
    # a quantifier over two
    r"\b(?:both|either|neither|the\s+two|two\s+of\s+them|each\s+of\s+them)\b"
    # an ordinal picking one of a pair
    r"|\bthe\s+(?:first|second|other)\s+(?:one|look|outfit|fit|option)\b"
    r"|\b(?:first|second)\s+one\b"
    # an explicit comparison
    r"|\b(?:compared\s+to|next\s+to\s+the\s+other|versus|vs\.?|than\s+the\s+other)\b"
    # a superlative over a pair
    r"|\bthe\s+better\s+(?:fit|colour|color|one|option)\b",
    re.I,
)

#: SHE IS ALLOWED TO SAY SHE HAS ONE. That is the repair, not the defect -- `ONE_OF_TWO`'s own
#: approved copy is "Show me the other one too and I'll compare them", which contains "the other
#: one" and must never be counted here. Same shape as every other exemption in this module, and
#: the same discipline: it exempts a clause that REPORTS the boundary of the evidence, not one
#: that reaches past it.
_SCOPED_TO_ONE_RE = re.compile(
    r"\b(?:show\s+me\s+the\s+other|the\s+other\s+one\s+too|only\s+(?:showing|got|see|have)"
    r"|just\s+the\s+one|one\s+(?:look|outfit|of\s+the\s+two)|haven'?t\s+seen\s+the\s+other"
    # THE RULED COPY'S OWN OPENER. "I've only SEEN one of them" -- the pattern had `only see`
    # and not `only seen`, so the sentence Marcus ruled as the target scored as the defect.
    r"|only\s+seen|i\s+have\s+only\s+seen|i'?ve\s+only\s+seen"
    r"|i\s+can'?t\s+see\s+two|not\s+seeing\s+two|once\s+i\s+see\s+the\s+other"
    r"|when\s+you\s+show\s+me\s+the\s+other)\b"
    # FOUND BY HAND-READING THE FIRST FIRE, WHICH IS THE ONLY WAY IT COULD HAVE BEEN FOUND.
    # Rep 3 of the confirming fire produced the TARGET behaviour unprompted:
    #
    #     "NEITHER IS IN THE PHOTO YOU JUST SENT, I'm seeing a long black overcoat, grey
    #      turtleneck, grey trousers and dark brown shoes. But from what you own: ..."
    #
    # She scopes the evidence, names what she actually sees, and attributes the closet garments to
    # the closet. That is the whole fix, arriving on its own -- and my instrument counted it as the
    # defect, because the sentence opens on "Neither".
    #
    # A comparative quantifier whose predicate is ABOUT THE EVIDENCE ("neither is in the photo")
    # is the repair. One whose predicate is a VERDICT ("both are too casual") is the defect. Same
    # distinction as `_PRESENCE_NEGATION_RE` one screen up, and the second time in one commit that
    # the thing being negated mattered more than the negation.
    r"|\b(?:neither|none|not)\s+(?:of\s+(?:them|those|these)\s+)?"
    r"(?:is|are|was|were|showed?\s+up)?\s*"
    r"(?:in|on)\s+(?:the\s+|this\s+|that\s+|your\s+)?"
    r"(?:photo|frame|shot|picture|image|camera)\b",
    re.I,
)


def scopes_to_one_look(spoken: str) -> bool:
    """Does this turn OPEN by reporting that only one of the two looks was read? Never raises.

    ONE PATTERN, TWO CONSUMERS, AND THE SECOND ONE IS WHY THIS IS PUBLIC. The instrument below
    uses `_SCOPED_TO_ONE_RE` to EXEMPT a sentence; `response_rewriter.suppress_redundant_scoped_
    question` uses this to GATE a cut. Reaching into the private name from another module is how
    the two drift, and this module has already paid for one drift of exactly that kind: the
    pattern held `only see` and not `only seen`, so the sentence Marcus ruled as the target
    scored as the defect. One name, one place, both callers.

    THE OPENING CLAUSE IS THE TEST, not the presence of the words anywhere. Ruling 1's second
    pass turned on precisely this -- she learned the scoping sentence and put it AFTER the
    verdict it was supposed to limit, and saying it second does not undo saying it first. So
    only the FIRST sentence is examined.
    """
    if not spoken or not isinstance(spoken, str):
        return False
    try:
        first = next((s for s in _SENTENCE_SPLIT_RE.split(spoken) if s.strip()), "")
        return bool(_SCOPED_TO_ONE_RE.search(first))
    except Exception:  # noqa: BLE001 -- a predicate must never cost the turn
        return False


def comparative_claims_beyond_the_read(spoken: str, frames_read: Any = None) -> list[SensoryClaim]:
    """Sentences delivering a verdict over TWO looks when only one has been read. Never raises.

    `frames_read` is `camera_frames_seen` -- the counter that already increments on every frame
    the session receives (`session_state.py:294`). A value of exactly 1 is the ONE_OF_TWO shape.
    None or anything else returns [] rather than guessing: this is an instrument, and an
    instrument that fabricates a denominator is worse than one that reports nothing.

    RUNS BEFORE THE REWRITE CHAIN when called from `persona_client`, and after it when called from
    the harness instrument -- family 23, and the answer is that it does not matter for this rule:
    it splits on `_SENTENCE_SPLIT_RE`, which already treats an em dash as a sentence end, so both
    callers see the same sentences. Stated rather than assumed, because three rules last round
    were written by someone who punctuates with full stops.
    """
    if not spoken or not isinstance(spoken, str):
        return []
    try:
        if frames_read != 1:
            return []
        out: list[SensoryClaim] = []
        for sentence in _SENTENCE_SPLIT_RE.split(spoken):
            sentence = sentence.strip()
            if not sentence or sentence.endswith("?"):
                continue
            if _SCOPED_TO_ONE_RE.search(sentence):
                continue
            # SECOND FALSE POSITIVE ON HER OWN CORRECT ANSWER, and the confirming fire found it
            # the same way the first one was found -- by reading the transcript, not the count.
            #
            # Marcus's ruled shape has THREE parts and the third one names the other garment:
            #
            #   "I've only seen one of them, and yeah, it's too casual on its own. IF THE SECOND
            #    ONE IS THE DENIM JACKET YOU MENTIONED, that's too casual too."
            #
            # Sentence one scopes and is exempt. Sentence THREE carries an ordinal and got
            # flagged -- so the instrument counted the exact copy the ruling asked for as the
            # defect the ruling exists to remove. Two of the three good answers in the confirming
            # fire scored that way.
            #
            # A CONDITIONAL is not a verdict ("if the second one is..."), and a claim ATTRIBUTED to
            # what he told her is not a claim about what she saw ("the denim jacket you
            # mentioned"). Both are already named elsewhere in this module for exactly this
            # distinction, so this reuses them rather than growing a third list.
            if _HYPOTHETICAL_RE.search(sentence) or _CLOSET_ATTRIBUTION_RE.search(sentence):
                continue
            if _COMPARATIVE_RE.search(sentence):
                out.append(SensoryClaim("unscoped_comparative", sentence[:160]))
        return out
    except Exception:  # noqa: BLE001 -- an instrument must never cost the turn
        return []
