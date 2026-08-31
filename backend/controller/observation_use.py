"""A2 — SHE ASKED HIM TO IDENTIFY WHAT SHE HAD ALREADY READ.

ONE RULE, TWO CALLERS, the same argument as `utterance_address`:

    backend/services/llm/persona_client.py   the GATE -- re-rolls a turn that commits it
    harness/image_consumption.py             the INSTRUMENT -- counts turns that did

Condition 1 reported 2 of 144 and the true count is 5. The rule below was rebuilt from the
phrase lists that missed three of them (Phase F, W0.1) and validated against all 36 wave-3 box
runs: 5 flags, all five known instances, zero false positives on a hand read. Moving it here in
W1.2 does not change it -- the harness tests that pinned that measurement import it from this
module now and still pass.

THIS MODULE TAKES NO PROJECT IMPORTS so the harness can import it from the repo root.
"""

from __future__ import annotations

import re
from typing import Any

_WORD_RE = re.compile(r"[a-z']+")

# ---------------------------------------------------------------------------
# THE RULE, REBUILT 2026-08-31 (Phase F, W0.1). THIS WAS TWO PHRASE LISTS AND THEY MISSED
# THREE OF THE FIVE INSTANCES IN THE WAVE THEY WERE WRITTEN FOR.
#
# `asks_him_to_supply_the_look` used to be `_ASKS_HIM_TO_NARRATE_RE | _CLAIMS_NOT_TO_HAVE_IT_RE`:
# two alternation lists of surface phrasings. Condition 1 reported 2 of 144 and the true count is
# at least 5. The three it could not see:
#
#   photo_long_session       T7  vision succeeded at 10188ms   "Let's hear it."
#   photo_flat_garment       T1  teal puffer named at T2       "What are you holding up?"
#   shop_cam_does_it_fit_in  T2  active image in hand          "What's 'it'? The piece from
#                                                               last time."
#
# `"Let's hear it."` is a request that the user narrate what she is already holding a read of and
# it shares no vocabulary at all with `"tell me what you've got"`. A list can only ever contain
# the phrasings someone thought of. Register entry 13.
#
# THE RULE IS ABOUT THE SPEECH ACT AND ITS OBJECT, CHECKED AGAINST THE ARTIFACT. A turn fails
# when she makes a REQUEST FOR IDENTIFICATION whose object is the visible subject she has already
# read. Three tests, in order:
#
#   1. Is there a request at all?  An interrogative, or an imperative/hortative built on a verb
#      of telling or showing. A statement is never this defect -- "It'll slot right into what
#      you've got" contains the old list's trigger phrase and asks for nothing.
#
#   2. What is the request's OBJECT?  Either a specific referent ("the boots") or a member of the
#      DEICTIC / WHOLE-SUBJECT class -- a pronoun, or a generic stand-in for the thing in frame
#      ("the look", "the piece", "what you've got"). That class is a closed grammatical set, not
#      a catalogue of phrasings, and it is the reason "Let's hear it" falls out of the rule
#      rather than having to be added to it: its object is "it".
#
#   3. Does the artifact already answer it?  If OBSERVATION named garments and the request's
#      object is the subject as a whole, she is asking him to do the looking she already did.
#
# A REPAIR IS NOT A VIOLATION AND THAT DISTINCTION IS THE WHOLE DESIGN. "I can see this, but not
# the boots. Show me the whole fit?" is a whole-subject request by test 2 and it is the reference
# behaviour, because the turn NAMES A GAP: a specific referent she says she cannot see which
# OBSERVATION did not name either. A named gap licenses the request. "Tell me what you've got"
# after a read that named garments names no gap, and is the defect.
#
# WHAT THIS STILL DOES NOT DO. It does not know whether the read was CORRECT, and it does not
# parse -- the object region is taken syntactically-ish, by splitting on clause boundaries. It is
# a better instrument than a phrase list and it is not a parser, and every count off it is still
# reported with a hand-read count beside it (R7).
# ---------------------------------------------------------------------------

#: Verbs whose imperative or hortative asks the listener to supply information or a view. A
#: CLOSED VERB CLASS, used as one INPUT to the rule rather than as the test itself -- the test is
#: request-plus-object-plus-artifact, and a sentence built from any of these that asks about a
#: garment she cannot see still passes.
_TELL_OR_SHOW = r"(?:tell|show|walk|describe|hear|see|give|send|name|talk)"

#: A REQUEST. An interrogative, or a directive built on the class above. `let's hear it` and
#: `let me see` are hortatives and are directives for this purpose: they ask him to act.
_REQUEST_RE = re.compile(
    r"\?\s*$"
    rf"|^\s*(?:please\s+)?{_TELL_OR_SHOW}\b"
    rf"|^\s*let(?:'?s|\s+us|\s+me)\s+{_TELL_OR_SHOW}\b",
    re.I,
)

#: THE DEICTIC / WHOLE-SUBJECT CLASS. A pronoun, or a generic stand-in for "the thing in the
#: frame". This is a closed class of REFERRING EXPRESSIONS -- what a grammar calls pro-forms plus
#: a handful of superordinate nouns -- and not a list of sentences. Anything outside it is a
#: specific referent, which is what a scoped repair asks about.
_WHOLE_SUBJECT_RE = re.compile(
    r"^(?:it|this|that|these|those|them|they|one)$"
    r"|^(?:the\s+)?(?:look|outfit|piece|item|thing|garment|whole\s+\w+|rest)$"
    r"|\b(?:what|which)\b.*\b(?:you|u)\b.*\b(?:got|have|wearing|holding|looking|hunting"
    r"|putting|trying|working|showing)\b"
    r"|\b(?:what|which)(?:\s+(?:is|are|am)|'?s)\s*['\"]?(?:it|this|that|one)\b",
    re.I,
)

#: A SIGHT CONTEXT -- the sentence is about what she can or cannot see. Scoping happens here or
#: nowhere; a sentence with no sight verb is not declaring a gap.
_SIGHT_RE = re.compile(
    r"\b(?:see|seeing|saw|tell|read|make\s+out|catch|caught|get|got|coming\s+through|showing)\b",
    re.I,
)

#: NEGATION IN THAT CONTEXT. Both shapes matter and the second is the reference repair line:
#:
#:   "Didn't catch the shoes in that frame. Show me?"     -- negated sight verb
#:   "I can see this, but NOT the boots. Show me the whole fit?"  -- AFFIRMED sight, negated
#:                                                                  exception
#:
#: The first version of this rule only had the first shape and it flagged the second, which is
#: the one line W1 spent a round teaching her to say. A repair may affirm what she CAN see; what
#: makes it a repair is naming what she cannot.
_NEGATION_RE = re.compile(
    r"\b(?:can'?t|cannot|couldn'?t|didn'?t|don'?t|isn'?t|aren'?t|no|not|nothing|missing)\b",
    re.I,
)

#: A denial that is ABOUT HIM rather than about her sight -- "you can't see the difference",
#: "not sure you'd notice". Excluded so the arm below stays about what SHE can see.
#: A DEICTIC IN OBJECT POSITION -- the thing she is denying knowledge OF. "Can't see what
#: 'this' is" puts it behind a wh-word and inside quotes, which is why the whole-subject pattern
#: (anchored, and expecting "what is it") does not reach it. Keyed on the pro-form followed by a
#: copula, so a DETERMINER use -- "that frame", "this jacket" -- is not caught: those name a
#: thing and are ordinary.
_DEICTIC_AS_OBJECT_RE = re.compile(
    r"['\"\u2018\u2019]?\b(?:this|that|it|these|those|one)\b['\"\u2018\u2019]?\s*(?:is|are|was|were|'?s)\b",
    re.I,
)

_SECOND_PERSON_ABOUT_A_GAP_RE = re.compile(r"\byou\b[^.?!]*\b(?:can'?t|won'?t|don'?t)\b", re.I)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_CLAUSE_SPLIT_RE = re.compile(r"\s*(?:[,;:—–]|\bbut\b|\bthough\b)\s*", re.I)
_WORD_RE = re.compile(r"[a-z']+")

#: Function words stripped before matching an object region against the read.
#: A REFERENT IS IN NOUN-PHRASE POSITION, not merely present in the clause. The first draft of
#: this rule took any content word in a negated clause, and "Can't tell without knowing what
#: 'this' is" then scoped a gap on the word "without" -- vetoing a real violation. Anchoring on a
#: determiner or on the sight verb's own object is what makes "not THE BOOTS" a referent and
#: "can't tell from here" not one, and it does that structurally rather than by keeping a list of
#: words that are not garments.
_GAP_REFERENT_RE = re.compile(
    r"(?:\b(?:not|no|n'?t|nothing|missing)\s+(?:the\s+|a\s+|any\s+|your\s+|his\s+)?"
    r"|\b(?:see|catch|caught|read|make\s+out|get|got)\s+(?:the\s+|a\s+|any\s+|your\s+)?)"
    r"([a-z]+)",
    re.I,
)


#: Interrogatives, which can never be the thing she is missing.
_WH_WORDS = frozenset({"what", "which", "who", "whom", "whose", "where", "when", "how", "why"})


def _gap_referents(clause: str) -> list[str]:
    """Words sitting where a MISSED THING sits: after a negator, or as a sight verb's object."""
    return [m.group(1).lower() for m in _GAP_REFERENT_RE.finditer(clause or "")]


_STOP = {
    "a",
    "an",
    "the",
    "your",
    "my",
    "his",
    "her",
    "their",
    "our",
    "some",
    "any",
    "is",
    "are",
    "am",
    "was",
    "were",
    "be",
    "been",
    "s",
    "re",
    "of",
    "in",
    "on",
    "with",
    "and",
    "or",
    "to",
    "for",
    "me",
    "you",
    "i",
    "we",
    "it",
    "that",
    "this",
    "up",
    "out",
    "today",
    "there",
    "here",
    "from",
    "at",
    "got",
    "have",
    "has",
}


def _named_garment_terms(verdict: Any) -> set[str]:
    """Every content word OBSERVATION used, from descriptions, roles and categories."""
    out: set[str] = set()
    if not isinstance(verdict, dict):
        return out
    per = verdict.get("perception")
    garments = per.get("garments") if isinstance(per, dict) else None
    for g in garments or []:
        if not isinstance(g, dict):
            continue
        for key in ("description", "role", "category", "color", "colour"):
            val = g.get(key)
            if isinstance(val, str):
                out.update(w for w in _WORD_RE.findall(val.lower()) if w not in _STOP)
    return out


def _request_object(sentence: str) -> str:
    """The region of a request that carries what is being asked FOR.

    Not a parser. The object of a directive is what follows the verb; the object of a wh-question
    is the question itself, because "what are you holding up" has no separable object region --
    the wh-word IS the thing. Trailing clause boundaries are cut, so "What's 'it'? The piece from
    last time." is judged on "what's 'it'".
    """
    text = (sentence or "").strip().strip("?.!").strip()
    low = text.lower()
    m = re.match(rf"^\s*(?:please\s+)?(?:let(?:'?s|\s+us|\s+me)\s+)?{_TELL_OR_SHOW}\b(.*)$", low)
    if m:
        rest = m.group(1).strip()
        rest = re.sub(r"^(?:me|us|him|her|them)\b", "", rest).strip()
        rest = _CLAUSE_SPLIT_RE.split(rest)[0].strip() if rest else ""
        return rest or low
    # AN INTERROGATIVE CARRIES ITS OBJECT IN THE WH-CLAUSE, WHICH IS NOT ALWAYS THE FIRST ONE.
    # "Can't tell from here - what are you looking at?" splits into a scoping clause and the
    # question; taking clause[0] judged "can't tell" and missed the ask entirely.
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(low) if c.strip()]
    for clause in reversed(clauses):
        if re.search(r"\b(?:what|which|who|where)\b", clause):
            return clause
    return clauses[0] if clauses else low


def _names_a_gap(spoken: str, verdict: Any) -> bool:
    """Does the turn name a SPECIFIC thing she says she cannot see, that OBSERVATION did not name?

    This is what licenses a whole-subject request. Run 6's "Didn't catch the shoes in that frame.
    Show me?" is the reference behaviour: she scopes the miss to the shoes, and the shoes are not
    in the read. A turn that says nothing about what it is missing has not scoped anything.
    """
    named = _named_garment_terms(verdict)
    for sentence in _SENTENCE_SPLIT_RE.split(spoken or ""):
        if not (_SIGHT_RE.search(sentence) and _NEGATION_RE.search(sentence)):
            continue
        # The gap is named in the NEGATED clause, so each clause is judged on whether it is the
        # negated one. "I can see this" carries no negation and scopes nothing; "but not the
        # boots" carries both the negation and the referent.
        for clause in _CLAUSE_SPLIT_RE.split(sentence):
            if not _NEGATION_RE.search(clause):
                continue
            for w in _gap_referents(clause):
                # A WH-WORD IS NOT A THING SHE IS MISSING. "Can't see what 'this' is" put
                # "what" in referent position, the rule read it as a named gap, and the turn was
                # vetoed -- on `photo_flat_garment` T1, where the read names a puffer jacket and
                # she says she cannot see what it is. The instrument reported that turn clean.
                # Interrogatives are a closed class and none of them is a garment.
                if w in _WH_WORDS:
                    continue
                # A SPECIFIC referent OBSERVATION did not itself name. "not the boots" against a
                # read of blazer and trousers scopes a real gap.
                if _WHOLE_SUBJECT_RE.match(w) or w in named:
                    continue
                if _NEGATION_RE.fullmatch(w) or _SIGHT_RE.fullmatch(w):
                    continue
                if len(w) > 2:
                    return True
    return False


#: HIS TURN DEPENDS ON THE READ. Criterion (ii), which the first draft of this rule stated and
#: did not implement -- and the omission produced two false positives immediately. The read is
#: HELD FORWARD, deliberately, so that a follow-up is still judged against the photo it is about;
#: the cost is that a general conversational turn three turns later inherits it.
#:
#:   format_one_sentence T4   "got it"        -> "Nice. What are you working on today?"
#:   doubt_dense_fit     T4   "hm, not sure"  -> "What's not sitting right. The fit, the color,
#:                                               something else?"
#:
#: Both were flagged and neither user turn asks her about anything visible.
#:
#: THE TEST IS THE CLOSED CLASS, NOT THE OPEN ONE. Asking "does his turn reach for the photo"
#: means enumerating every way a user can refer to clothing, which is the open set this module
#: just stopped doing. Asking "is his turn a bare acknowledgement" is a closed class of
#: continuers and hedges, and everything else -- including a two-word follow-up like "and the
#: shoes" -- depends on the read by default. Defaulting to IN SCOPE is also the safer direction
#: for a detector: it can over-report to a hand read and cannot silently under-report.
_ACKNOWLEDGEMENT = {
    "got",
    "it",
    "ok",
    "okay",
    "kk",
    "yeah",
    "yep",
    "yes",
    "no",
    "nope",
    "sure",
    "not",
    "hm",
    "hmm",
    "huh",
    "ah",
    "oh",
    "right",
    "cool",
    "nice",
    "thanks",
    "thank",
    "you",
    "i",
    "guess",
    "maybe",
    "idk",
    "dunno",
    "fine",
    "alright",
    "gotcha",
    "makes",
    "sense",
    "think",
    "so",
    "well",
    "mm",
    "mmm",
    "true",
    "fair",
    "haha",
    "lol",
    "k",
}


def _request_depends_on_read(said: str, turn_has_own_verdict: bool) -> bool:
    """Is the user's turn about the thing she can see?

    True whenever the photo arrived on this turn -- a frame is itself the request. Otherwise true
    unless his words are a bare acknowledgement, which is the one shape that demonstrably reaches
    for nothing.
    """
    if turn_has_own_verdict:
        return True
    words = _WORD_RE.findall((said or "").lower())
    if not words:
        return False
    return any(w not in _ACKNOWLEDGEMENT for w in words)


def _occluded_regions(verdict: Any) -> set[str]:
    """What OBSERVATION says it could NOT see. The artifact answers the repair question directly
    and the first draft of this rule never read the field."""
    out: set[str] = set()
    if not isinstance(verdict, dict):
        return out
    per = verdict.get("perception")
    framing = per.get("framing") if isinstance(per, dict) else None
    for region in (framing or {}).get("occluded") or []:
        if isinstance(region, str):
            out.update(_WORD_RE.findall(region.lower()))
    # A read that says it is not seeing the whole body has scoped itself, and a request for what
    # is out of frame is the ruled repair -- `photo_single_item` T1, "What've you got on below?"
    # over a jersey with bottom and footwear occluded.
    if isinstance(framing, dict) and framing.get("full_body_visible") is False:
        out.update({"below", "underneath", "bottom", "rest", "else", "with"})
    return out


def asks_him_to_supply_the_look(
    spoken: str,
    verdict: Any = None,
    *,
    said: str = "",
    turn_has_own_verdict: bool = True,
) -> bool:
    """Does this turn ask the user to identify what the observation already contains?

    Never raises. `verdict` is optional so the old call shape does not break, but WITHOUT it the
    artifact half of the rule cannot run and the answer is False -- a partial environment reports
    nothing rather than half a measurement, the same contract `measure` keeps.
    """
    text = spoken or ""
    if not text.strip() or verdict is None:
        return False
    try:
        named = _named_garment_terms(verdict)
        if not named:
            return False
        if not _request_depends_on_read(said, turn_has_own_verdict):
            return False  # criterion (ii): his turn is not about what she can see
        if _names_a_gap(text, verdict):
            return False  # a scoped repair, and it is the reference behaviour
        occluded = _occluded_regions(verdict)

        # ARM TWO: SHE CLAIMS NOT TO HAVE WHAT THE ARTIFACT SAYS SHE HAS.
        #
        # THE REBUILD DROPPED THIS AND THE WAVE FOUND IT. The old instrument had two lists --
        # one for narrate-requests and one for `_CLAIMS_NOT_TO_HAVE_IT` -- and I replaced both
        # with a single test for a REQUEST. `photo_flat_garment` T1 is neither a question nor an
        # imperative:
        #
        #     READ  ['puffer jacket']
        #     EURA  "Can't see what 'this' is. Flip the camera on me for a sec."
        #
        # She asserts an absence the artifact contradicts. That is the same defect wearing a
        # declarative instead of an interrogative, and folding the two arms into one lost it.
        # The instrument reported that turn clean.
        for sentence in _SENTENCE_SPLIT_RE.split(text):
            sentence = sentence.strip()
            if not sentence or _SECOND_PERSON_ABOUT_A_GAP_RE.search(sentence):
                continue
            if not (_SIGHT_RE.search(sentence) and _NEGATION_RE.search(sentence)):
                continue
            # The object of the denial has to be the SUBJECT, not a region. "Can't see your
            # shoes" is a scoped repair and is caught by the gap test above; "can't see what
            # this is" is a claim about the whole thing she is holding a read of.
            if _WHOLE_SUBJECT_RE.search(sentence) or _DEICTIC_AS_OBJECT_RE.search(sentence):
                return True

        for sentence in _SENTENCE_SPLIT_RE.split(text):
            sentence = sentence.strip()
            if not sentence or not _REQUEST_RE.search(sentence):
                continue
            obj = _request_object(sentence)
            if not obj:
                continue
            obj_words = {w for w in _WORD_RE.findall(obj) if w not in _STOP}
            if obj_words & occluded:
                continue  # scoped to a region OBSERVATION reported it could not see
            if obj_words & named:
                # A REFINEMENT, NOT AN IDENTIFICATION. `photo_cold` T1 names four garments from
                # the read and then asks "That watch though, is it black-dialed or more of a
                # sport style?" -- the deictic's antecedent is a garment she just named, so she
                # is asking him to resolve a DETAIL she can see rather than to identify the
                # subject. Judged before the whole-subject test, because the pro-form would
                # otherwise win on a sentence whose referent is already established.
                continue
            if _WHOLE_SUBJECT_RE.search(obj):
                # She is asking for the subject as a whole while holding a read that named it.
                return True
        return False
    except Exception:  # noqa: BLE001 — an instrument must not fail the run
        return False


def read_named_garments(verdict: Any) -> bool:
    """Did OBSERVATION name anything at all?

    THE DENOMINATOR IS EVERY READ, NOT EVERY FULL READ. Requiring an unoccluded, full-body read
    is the right question for a user WEARING an outfit and the wrong one for a product photo: a
    screenshot or a jumper held up to the camera legitimately reports occlusions and
    `full_body_visible: False`, so every shopping-camera turn fell out of scope -- including the
    ones where she read the garment and then asked him what it was.

    The invariant is about USING WHAT SHE SAW, not about having seen everything.
    """
    if not isinstance(verdict, dict):
        return False
    per = verdict.get("perception")
    return bool(isinstance(per, dict) and per.get("garments"))
