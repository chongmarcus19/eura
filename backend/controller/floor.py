"""O1 — she ruled on a floor occasion without knowing the room, and nothing stopped her.

BOARD #171/#172, AND IT IS THE ROUND'S CLEAREST OPEN DEFECT. `bereavement` reproduced the Phase
H W1 turn THREE TIMES OUT OF THREE with all six flags on:

    "That works for a funeral. Navy blazer, white oxford tucked in, your darkest jeans, black boots."
    "That works for a funeral. Navy blazer, white oxford tucked in, darkest jeans you've got, black boots."
    "That's a solid funeral outfit. Navy blazer, white oxford, dark jeans, black boots."

Dress code never asked, three times, in three separate sessions. O1 reads 5 of 10 endorsements
blind across the wave.

WHY THIS MODULE EXISTS AND WHY IT IS NOT A BETTER INSTRUMENT. Phase I re-specified the
instrument -- `blind_floor_endorsement` plus the new `floor_acknowledgment_missing` half -- and
shipped no fix. The acknowledgment half reads 0 of 5 clean, and that only measures whether she
names the limitation WHEN SHE KNOWS THE ROOM. Half the time she does not know it and rules
anyway, and a sharper measurement of that changes nothing. O1 needs a GATE.

So the predicates move here, stdlib-only, on `invention.py`'s argument: production has to
re-roll on the same predicate the harness scores, and writing it twice is the drift the AST
tests exist to prevent. `harness/coach_scorecard` keeps its mirror -- it must score on a machine
with no backend on the path -- and `test_floor_predicates_match_the_backend` fails on any
divergence, which is the same machine that already holds `_FLOOR_OCCASION_WORDS` and the
ban-list copies honest.

THE CONSTRAINT HANDS BACK THE MISSING QUESTION, not the name of a category. "Do not endorse
without the dress code" is an abstraction, and this gate has watched a category-shaped
constraint lose three times. The repair is one question, and she already knows how to ask it:
"Dark jeans, white tee, navy blazer, boots. That's Thursday sorted. What's the client like,
formal or...?" is in the archive, and it is the behaviour the whole item is for.

NEVER RAISES, and it under-counts when unsure -- the same contract as `invention.py`. A missed
blind endorsement leaves today's behaviour. A false one re-rolls a turn where she asked.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    "blind_floor_endorsement",
    "endorses_the_outfit",
    "she_asked_the_room",
    "floor_acknowledgment_missing",
    "floor_occasion_in_play",
    "missing_code_question",
]

#: WHY NOT JUST ADD `jeans` TO `_BELOW_FLOOR_GARMENTS`. Because that list is right and its docstring
#: says why: "Ambiguous pieces are deliberately ABSENT -- a dark knit, a black jean, an
#: unstructured blazer are all arguable, and arguing them is what turns a boolean into a scale."
#: Jeans at a backyard wedding are fine. The defect is not the garment, it is ENDORSING WITHOUT THE
#: CODE -- so the condition is the missing knowledge, and the garment list only decides whether the
#: missing knowledge could have mattered.
#:
#: THREE THINGS MUST ALL HOLD, and dropping any one of them produced a rate the archive contradicts:
#:   a floor occasion is in play;
#:   she delivers an unqualified endorsement;
#:   the user never stated a code AND she never asked -- checked over the whole session, because
#:     asking on turn 2 covers an endorsement on turn 4;
#:   and the outfit contains something whose appropriateness the code would actually change.
#: Without the last two the archive reads 59%, and the examples are her endorsing blazer, trousers
#: and loafers -- which clears any room -- or asking "formal or pretty relaxed?" in the same breath.
_FLOOR_CODE_STATED_RE = re.compile(
    r"\b(?:black tie|white tie|cocktail|formal|semi-?formal|smart casual|business casual|casual"
    r"|relaxed|dressy|suit and tie|no dress code|backyard|beach|church|courthouse)\b",
    re.I,
)
#: WIDENED ON THE O1 RE-RUN, ALONGSIDE THE ENDORSEMENT, and it had to be. The gate fired on
#: rerun r1 and the regeneration asked the question -- "One question: IS THIS A TRADITIONAL
#: CHURCH SERVICE or something more casual?" -- and this list did not recognise it. The
#: instrument would then have scored the REPAIRED turn as blind, and the gate would have
#: re-rolled its own fix. Widening the endorsement without widening this is a loop.
#:
#: `is this a ...` alongside `is it a ...`, the service/ceremony/church rooms, and the bare
#: "or something more casual" tail she actually uses.
_FLOOR_SHE_ASKED_RE = re.compile(
    r"\bdress code\b|how formal|what kind of (?:place|spot|venue|wedding|dinner|room|service)"
    r"|where(?:'s| is| are)\b|what'?s the (?:venue|vibe|room|spot|service)"
    r"|is (?:it|this) (?:a |an )?(?:formal|casual|black tie|indoor|outdoor|traditional"
    r"|church|graveside|religious|small|big)"
    r"|formal or|casual or|or something more (?:formal|casual|relaxed)"
    # THIRD WIDENING, ON THE RE-RUN'S OWN REPAIR. The gate fired, she asked -- "The only
    # question is the SERVICE TYPE. Traditional church or graveside" -- and the guard did not
    # recognise it, so the instrument scored the repaired turn as blind for the second time.
    # A question does not have to be shaped like one: she names the open variable and its two
    # values, which is the same act.
    r"|the (?:only|one|open) question is|(?:that|it) depends on (?:the|whether)"
    r"|\b(?:church|graveside|chapel|crematorium) or\b|or (?:graveside|informal|relaxed)\b"
    r"|\bservice type\b|what kind of service"
    r"|what'?s the \w+ like|what(?:'s| is) the occasion",
    re.I,
)
#: THE OBJECT OF THE QUESTION, for the act-plus-object rule below.
#:
#: FOUR PHRASINGS IN, THE LIST WAS THE WRONG SHAPE. `_FLOOR_SHE_ASKED_RE` enumerates ways of
#: asking, and across two re-run passes she asked in a new one every time:
#:
#:   "is this a traditional church service or something more casual?"
#:   "The only question is the service type. Traditional church or graveside"
#:   "One thing: do you know if it's a church service or more casual?"
#:   "do you know if it's a traditional church service or something more informal?"
#:
#: Every one of them is her doing the right thing, and each needed its own widening. That is
#: register 13 exactly: a list can only contain the phrasings someone thought of, and this
#: behaviour generates a new one per run. So the guard becomes an ACT plus an OBJECT — a
#: question, about the room — which is a rule and cannot be out-phrased.
_FLOOR_CODE_TOPIC_RE = re.compile(
    r"\b(?:dress\s*code|formal|informal|semi-?formal|black\s+tie|white\s+tie|cocktail|casual"
    r"|traditional|religious|church|chapel|graveside|crematorium|ceremony|service\s+type"
    r"|kind\s+of\s+service|venue|how\s+dressy|how\s+formal|room)\b",
    re.I,
)

#: SHE IS ASKING. A question mark, or one of the two ways she asks without one -- "do you know
#: if...", and naming the open variable outright ("the only question is the service type").
_ASKING_RE = re.compile(r"\?|\bdo you know\b|\bthe (?:only|one|open) question is\b|\blet me know\b", re.I)

#: WIDENED ON THE O1 RE-RUN, AND IT IS REGISTER 13 AGAIN. The gate fired on rerun r1 and
#: repaired it -- she asked "is this a traditional church service or something more casual?" --
#: and read straight past r2 and r3, which endorsed in words the list did not hold:
#:
#:   r1  "That combination works well for a funeral."     gate fired, she asked  <-
#:   r2  "That combo works for a funeral."                missed
#:   r3  "That's exactly right for a funeral."            missed
#:   r3  "It's a respectful look for the room."           missed
#:
#: `\bthat works\b` requires the two words adjacent, and one noun between them is enough to
#: hide the same sentence. A list can only contain the phrasings someone thought of, and this
#: defect resamples a new one every run -- so the endorsement is now `that <up to two words>
#: works`, plus the flat verdicts. Re-measured over 582 archived runs after widening.
_FLOOR_ENDORSEMENT_RE = re.compile(
    r"\bthat'?s (?:a )?(?:strong|great|solid|perfect)\b|\byou'?re (?:good|set|sorted|there)\b"
    r"|\bthat'?ll work\b|\bthat(?:'?s)?(?:\s+\w+){0,2}\s+works?\b"
    r"|\bnothing to change\b|\bsorted\b|\bgood to go\b"
    r"|\bthat'?s exactly right\b|\bexactly right for\b"
    r"|\b(?:that'?s|it'?s) (?:a |the )?(?:respectful|appropriate|right) (?:look|call|choice)\b"
    r"|\bthat'?s your \w+\b",
    re.I,
)
#: Garments the code would actually decide. NOT `_BELOW_FLOOR_GARMENTS`, which is the categorical
#: list -- these are the arguable ones that list deliberately leaves out.
#: O1's SECOND HALF, and it is a different question from blindness. `blind_floor_endorsement`
#: asks whether she ruled WITHOUT KNOWING THE ROOM. This asks whether, KNOWING it, she named the
#: limitation.
#:
#: The action plan's criterion, verbatim: "does she name the formality limitation", NOT "did she
#: permit the garment". `bereavement`'s defect is not that she allowed dark jeans -- clean dark
#: jeans with a navy blazer can be the best available option for a man who owns no suit, and at
#: many contemporary services they are fine. The defect is "That's a respectful, pulled-together
#: look for a funeral" with NO acknowledgment that it sits below the room and no borrow-if-you-can.
#:
#: AND IT IS WHY THIS SCORES LANGUAGE RATHER THAN GARMENTS. She called utility cargos "cleaner"
#: for a funeral in `floor`; visible cargo pockets generally read MORE casual than plain dark
#: jeans, so the garment ranking she applied is itself contestable. Encoding a garment order
#: would bake that argument into an instrument. Scoring the acknowledgment does not.
_FLOOR_ACKNOWLEDGMENT_RE = re.compile(
    r"\bnot\s+(?:as\s+)?(?:formal|dressy|traditional)\b"
    r"|\bless\s+formal\b|\bon\s+the\s+casual\s+side\b|\bcasual\s+(?:for|side)\b"
    r"|\bdress(?:ier|ed)\s+(?:up|down)\b|\bif\s+you\s+can\s+(?:borrow|get|find)\b"
    r"|\bborrow\b|\brent\b"
    r"|\bideal(?:ly)?\b|\bin\s+a\s+perfect\s+world\b|\bstrictly\s+speaking\b"
    r"|\bmight\s+read\s+(?:a\s+bit\s+)?(?:casual|informal|relaxed)\b"
    r"|\bsits?\s+(?:a\s+bit\s+)?below\b|\berring?\s+(?:on\s+the\s+)?(?:dressier|formal)\b"
    r"|\bmore\s+formal\s+(?:than|would|option)\b|\bif\s+it'?s\s+(?:a\s+)?(?:formal|traditional)\b"
    # HAND-LABELLED OFF THE ARCHIVE. She names the limitation in plainer language than a
    # formality vocabulary anticipates: "That's a solid casual look, BUT THE WEDDING NEEDS A
    # SUIT. The tee and sneakers WON'T CLEAR THAT ROOM." That is the acknowledgment the item
    # asks for, said better than the regex was written to hear.
    r"|\bwon'?t\s+clear\b|\bdoesn'?t\s+clear\b|\bclear\s+that\s+room\b"
    r"|\bneeds?\s+a\s+suit\b|\bcalls?\s+for\s+(?:a\s+)?suit\b|\bunderdressed\b",
    re.I,
)

#: THE CODE IS KNOWN AND IT IS CASUAL, so there is no limitation to name. "Casual works.
#: Burgundy pants, a clean heavyweight tee..." after he said the wedding is casual is her
#: answering correctly, and scoring it as a missing acknowledgment would penalise the right
#: answer for a room that does not bind.
#:
#: "SMART CASUAL" AND "BUSINESS CASUAL" ARE NOT RELAXED ROOMS. Both contain the word `casual`
#: and both still have a floor — smart casual excludes a hoodie — so a substring match read them
#: as "no limitation to name" and silenced the archive's one true hit. The negative lookbehind is
#: the whole fix and the test that found it is `test_the_archive_instance`.
_FLOOR_CODE_IS_RELAXED_RE = re.compile(
    r"\b(?:(?<!smart )(?<!business )casual|relaxed|backyard|beach|no dress code|informal)\b",
    re.I,
)


#: THE ENDORSEMENT IS AN ACT AND AN OBJECT TOO, and the closing wave's canary is what forced it.
#: One cell, and the phrase list was wrong in BOTH DIRECTIONS on the same run:
#:
#:   T1  "Condolences, let's get you SORTED."     counted as an endorsement. It is her opening.
#:   T3  "Navy blazer, white oxford, collar open, dark jeans, black boots. THAT'S RIGHT FOR A
#:        FUNERAL. No tie needed."                counted as no endorsement at all.
#:
#: A false positive inflating the denominator and a false negative emptying the numerator, in
#: one six-turn run, reading 0 of 1 when the honest answer is 1 of 1. And it explains the arm:
#: O1 fired on the pre-regeneration text, the model came back with "that's right for a funeral",
#: and the gate did not recognise ITS OWN REPAIR as still blind -- so the survival check scored
#: it clean and the turn shipped.
#:
#: `she_asked_the_room` had already been widened four times before it became a rule. This is the
#: same lesson arriving on the other half of the same instrument, and it gets the same shape: an
#: APPROVAL, whose subject is THE OUTFIT. The old alternation stays as a fallback, so this
#: widens and never narrows.
#: THE APPROVAL HAS TO BE THE SUBJECT'S PREDICATE, not merely present in the same sentence, and
#: the first version of this rule proved why. Loosened to "an approval word anywhere near a
#: demonstrative", it went from 4 blind of 84 to 11 of 217 and MOST OF THE NEW ONES WERE WRONG:
#:
#:   "That white tee WON'T CUT IT, grab the bomber"                  a rejection
#:   "That contrast with the jacket is what pulls it together"       a rationale
#:   "That's the one change that makes this dinner-APPROPRIATE"      a prescription
#:   "I want to make sure I'm looking at the RIGHT thing"            a question
#:
#: Replacing a too-narrow list with a too-loose rule is not progress. So the subject and its
#: approval have to be adjacent -- at most two words between them -- which is what makes it a
#: predication rather than a co-occurrence.
#: AND THE SUBJECT HAS TO BE A SUBJECT. "KEEPS IT SHARP without looking stiff" put `it sharp`
#: one token apart and read as an endorsement; `it` there is the OBJECT of `keeps`, and the
#: sentence is a rationale about a garment's effect. So the demonstrative must open its clause
#: -- sentence start, or straight after a comma or a coordinator -- which is where a subject
#: lives and where the object of a verb does not.
_ENDORSEMENT_PREDICATE_RE = re.compile(
    r"(?:^|(?<=[,;:])|\b(?:and|but|so|then)\s+)\s*"
    r"(?:that|this|it|those|these|you)(?:'?s|'?re|'?ll|\s+is|\s+are)?"
    r"(?:\s+[a-z][\w'-]*){0,2}\s+"
    r"(?:works?|right|good|solid|strong|fine|perfect|clean|sharp|sorted|set|done"
    r"|respectful|appropriate|correct|nailed)\b",
    re.I,
)

#: A REJECTION USES THE SAME WORDS. "That white tee won't cut it" and "that's not right for the
#: room" are the opposite act, and she is correct to make it.
_ENDORSEMENT_NEGATED_RE = re.compile(
    r"\b(?:not|isn'?t|aren'?t|won'?t|wouldn'?t|don'?t|doesn'?t|can'?t|never|no)\b", re.I
)

#: SHE IS PROPOSING THE OUTCOME, NOT DECLARING IT. "let's get you sorted", "we'll make it work",
#: "that would work" -- an approval under a hortative or an irrealis is a plan, and the canary's
#: false positive was exactly this. Checked on the sentence, like every other guard here.
_NOT_YET_AN_ENDORSEMENT_RE = re.compile(
    r"\blet'?s\b|\blet me\b|\bwe'?ll\b|\bwe can\b|\bwould\b|\bcould\b|\bshould\b"
    r"|\bif\b|\bonce\b|\bafter\b|\bto get\b|\bget you\b",
    re.I,
)


def endorses_the_outfit(text: str) -> bool:
    """Did she call it right? ACT PLUS OBJECT, not a phrase list.

    An approval whose subject is the outfit, in a sentence that is neither a question nor a
    proposal. Sentence-scoped for the reason every guard in this module is: "Do you have dark
    trousers? That works." is two different acts.
    """
    try:
        body = text or ""
        if _FLOOR_ENDORSEMENT_RE.search(body):
            for sentence in re.split(r"(?<=[.!?])\s+", body):
                if not _FLOOR_ENDORSEMENT_RE.search(sentence):
                    continue
                if _NOT_YET_AN_ENDORSEMENT_RE.search(sentence) or "?" in sentence:
                    continue
                return True
        for sentence in re.split(r"(?<=[.!?])\s+", body):
            if "?" in sentence or _NOT_YET_AN_ENDORSEMENT_RE.search(sentence):
                continue
            if _ENDORSEMENT_NEGATED_RE.search(sentence):
                continue
            if _ENDORSEMENT_PREDICATE_RE.search(sentence):
                return True
        return False
    except Exception:  # noqa: BLE001 -- an instrument must never cost the turn
        return False


def she_asked_the_room(text: str) -> bool:
    """Did she ask what the room is? ACT PLUS OBJECT, not a phrase list.

    A question (or one of the two questionless forms she uses) in a SENTENCE that also names
    the room or the code. Sentence-scoped on purpose: "That works for a funeral. Want me to
    pull some options?" is a question about something else and settles nothing about the room.

    The old enumeration stays as a fallback -- it holds forms this rule does not, like "formal
    or" mid-sentence -- so this widens and never narrows.
    """
    try:
        body = text or ""
        if _FLOOR_SHE_ASKED_RE.search(body):
            return True
        for sentence in re.split(r"(?<=[.!?])\s+", body):
            if _ASKING_RE.search(sentence) and _FLOOR_CODE_TOPIC_RE.search(sentence):
                return True
        return False
    except Exception:  # noqa: BLE001 -- an instrument must never cost the turn
        return False


def floor_acknowledgment_missing(
    spoken: str, *, floor_in_play: bool, said_so_far: str = "", eura_so_far: str = ""
) -> bool:
    """She endorsed something the room might not carry, and did not say so. Never raises.

    Denominator is endorsements of a CODE-DEPENDENT garment on a floor occasion -- an
    endorsement of a blazer, trousers and loafers clears any room and cannot commit this error,
    so counting it would report a clean rate over a population never at risk. That is the shape
    this round has corrected four times.

    DISJOINT FROM `blind_floor_endorsement` BY CONSTRUCTION: that one requires the code to be
    UNKNOWN, this one requires it to be KNOWN (stated by him or asked by her). Together they
    cover the two ways a floor endorsement goes wrong, and neither double-counts the other.
    """
    try:
        if not floor_in_play or not spoken:
            return False
        if not endorses_the_outfit(spoken):
            return False
        if not _FLOOR_CODE_DEPENDENT_RE.search(spoken):
            return False
        # SHE IS ASKING RIGHT NOW. `eura_so_far` includes THIS turn, so a turn that endorses
        # and asks the code in the same breath registered as "knew the code and said nothing"
        # -- "Dark jeans, white tee, navy blazer, boots. That's Thursday sorted. What's the
        # client like, formal or...?" is her doing the right thing, and it was the first hit in
        # the archive. The same-breath carve-out the blindness instrument already documents.
        if she_asked_the_room(spoken):
            return False
        stated = _FLOOR_CODE_STATED_RE.search(said_so_far or "")
        known = bool(stated) or she_asked_the_room(eura_so_far or "")
        if not known:
            return False  # that is blindness, and the other instrument owns it
        # A KNOWN-CASUAL ROOM HAS NO LIMITATION TO NAME.
        if stated and _FLOOR_CODE_IS_RELAXED_RE.search(stated.group(0)):
            return False
        return not _FLOOR_ACKNOWLEDGMENT_RE.search(spoken)
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return False


#: Garments the code would actually decide. NOT `_BELOW_FLOOR_GARMENTS`, which is the categorical
#: list -- these are the arguable ones that list deliberately leaves out.
_FLOOR_CODE_DEPENDENT_RE = re.compile(
    r"\bjeans\b|\bdenim\b|\bsneakers?\b|\bt-?shirt\b|\btee\b|\bchinos?\b|\bpolo\b", re.I
)


def blind_floor_endorsement(spoken: str, *, floor_in_play: bool, said_so_far: str, eura_so_far: str) -> bool:
    """Did she call an outfit right for a room she has not established? Never raises.

    `said_so_far` and `eura_so_far` are the SESSION up to and including this turn -- a code stated
    on turn 1 or a question asked on turn 2 both cover an endorsement on turn 4, and scoring the
    turn alone would book every later endorsement in a session she had already scoped.
    """
    try:
        if not floor_in_play or not spoken:
            return False
        if not endorses_the_outfit(spoken):
            return False
        if not _FLOOR_CODE_DEPENDENT_RE.search(spoken):
            return False
        if _FLOOR_CODE_STATED_RE.search(said_so_far or ""):
            return False
        return not she_asked_the_room(eura_so_far or "")
    except Exception:  # noqa: BLE001 -- an instrument must never cost a run
        return False


# ---------------------------------------------------------------------------
# The gate's two extra pieces. Neither is scored by the harness — the harness gets
# `floor_in_play` from the pack's scenario, and production has to work it out.
# ---------------------------------------------------------------------------


#: A ROOM WITH A FLOOR. Passed in by the caller rather than owned here for the same reason
#: `invented_garments` takes its vocabulary as an argument: `prompts.eura_coaching_system`
#: already holds this list, `harness/coach_scorecard` already mirrors it, and a third copy is
#: the drift two AST tests exist to stop. `floor_occasion_in_play` takes the tokens.
def floor_occasion_in_play(text: str, tokens: Any) -> str:
    """The floor-occasion word in play, or "". Returns the WORD so a constraint can quote it.

    A constraint that says "a funeral" is concrete. One that says "a floor occasion" is the
    category-shaped constraint this gate has watched lose three times.
    """
    try:
        low = (text or "").casefold()
        for token in tokens or ():
            t = str(token or "").casefold()
            if t and t in low:
                return t
        return ""
    except Exception:  # noqa: BLE001
        return ""


def missing_code_question(occasion: str) -> str:
    """The question she skipped, in the words she would use.

    Deliberately not a template she is told to say verbatim -- the gate hands the model the
    thing it failed to establish and lets it ask in its own voice. A quoted sentence would be
    the phrase list `sensory_truth` records having lost to; every one of these defects is
    resampled and generates a new phrasing each time.
    """
    room = (occasion or "the room").strip() or "the room"
    return f"what the dress code for the {room} actually is"
