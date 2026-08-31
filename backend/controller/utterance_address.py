"""WHO IS THIS TURN ADDRESSED TO, AND IS IT THE ANSWER OR A DESCRIPTION OF ONE?

Register entry 11. Four shipped turns in the Phase E wave carried the model's own working to the
user and **every instrument in that round scored them clean**, because length, directness,
grounding and the phrase-tic scrubs all sample the shipped string and not one of them asks who
the string is spoken to:

    photo_reversed_comparison_b  T5  "Wait, I need to re-read this. He's asking me to compare
                                      the two outfits he showed me. Let me think about what I
                                      actually saw. First outfit: ..."
    photo_reversed_comparison    T5  "He asked two questions. Answer both."
    photo_then_topic_change      T1  "Wait, let me rephrase that"
    photo_reversed_comparison_b      (local twin, same shape)

THE THIRD PERSON IS THE WORSE HALF and it is the reason this module is about ADDRESS rather than
about scratchpads. *"He asked two questions"* refers to the user in the third person, to his
face. The stylist is talking about him rather than to him. That breaks the relationship premise
more completely than any wrong fashion call in the round, and a scratchpad detector that keyed on
"Wait, I need to" would not have caught it -- the two shipped turns share no vocabulary.

WHY THIS IS A RULE AND NOT A PHRASE LIST. Constraint 2 of the round, and register entry 13, which
was booked because condition 1's guard was two regexes and missed three of its five instances.
The discriminator here is REFERENTIAL, not lexical:

    Who does the sentence's subject refer to?   The user, in the second person -- fine.
                                                The user, in the THIRD person -- a leak.
    What does the sentence point at?            The world (a garment, a colour, an occasion,
                                                the user) -- fine.
                                                The REPLY ITSELF -- a leak.

Words enter only as inputs to those two questions -- a closed class of pro-forms, and a closed
class of metalinguistic verbs -- never as the test. That is what makes *"He asked two questions.
Answer both."* and *"Wait, let me rephrase that"* fail for the SAME reason despite sharing no
vocabulary, which is the property a list cannot have.

THE ANTECEDENT SET IS COMPUTED FROM THE RUN, which is what makes the negative fixture pass by
construction rather than by exception. "He" is perfectly ordinary when there IS a third party --
`photo_third_party_*` supplies real ones, and the user saying "my friend sent me this" puts one
in evidence. The rule only fires when nothing in the artifact, the user's words or the seeded
state can be what "he" refers to, in which case the only available referent is the user.

WHAT A ZERO HERE DOES NOT PROVE. That every leak shape is covered -- only the four observed
shapes and the rule that generalises them. The count is reported with a hand-read count beside
it and the population named (R7).

WHERE THIS LIVES, AND WHY IT IS HERE RATHER THAN IN THE HARNESS. ONE RULE, TWO CALLERS:

    backend/services/llm/persona_client.py   the GATE -- re-rolls a turn that leaks
    harness/addressee.py                     the INSTRUMENT -- counts turns that leaked

If the measured rule and the enforced rule were two modules they would drift, and this round
would eventually report a clean rate for a gate that had quietly stopped catching the thing.
Same argument that puts `look_state`'s predicates here and injects them into the scorer, and the
same argument the colour vocabulary won when it was nearly copied into `format_compliance`.

THIS MODULE TAKES NO PROJECT IMPORTS, deliberately, so the harness can import it from the repo
root the way it imports `look_state`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_WORD_RE = re.compile(r"[a-z']+")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+")

#: THIRD-PERSON SINGULAR HUMAN PRO-FORMS. A closed grammatical class.
_THIRD_PERSON_RE = re.compile(r"\b(?:he|him|his|she|her|hers|himself|herself)\b", re.I)

#: SECOND PERSON -- the address the product is built on. A sentence carrying it is spoken TO the
#: user whatever else it does, so it is never a leak.
_SECOND_PERSON_RE = re.compile(r"\b(?:you|your|yours|you'?re|you'?ve|you'?ll|u|ur)\b", re.I)

#: A THIRD PARTY IN EVIDENCE. Anything that gives "he" someone to refer to other than the user.
#: Deliberately generous: a false positive here SUPPRESSES a finding, so the failure mode is
#: under-reporting a leak rather than inventing one, and under-reporting is caught by the hand
#: read while an invented leak would be argued about.
_THIRD_PARTY_RE = re.compile(
    r"\b(?:friend|mate|buddy|brother|dad|father|son|uncle|cousin|colleague|coworker"
    r"|boyfriend|husband|guy|bloke|man|dude|model|celebrity|someone|somebody|he|him|his"
    r"|she|her|they|them|their|partner|girlfriend|wife|sister|mum|mom|mother|daughter)\b",
    re.I,
)

#: METALINGUISTIC VERBS -- verbs whose object is the utterance being produced rather than
#: anything in the user's world. A closed lexical class, and one INPUT to the rule: a sentence
#: built on one of these that also points at the world is not a leak.
_META_VERB = (
    r"(?:re-?read|rephrase|reword|restate|re-?answer|answer|address|respond|reply"
    r"|think|consider|check|recall|remember|note|clarify|summarise|summarize|start"
    r"|say|write|phrase|frame|explain|cover|mention|compare|look\s+at)"
)

#: FIRST-PERSON DELIBERATION. "I need to re-read this", "let me think", "let's see".
_DELIBERATION_RE = re.compile(
    rf"\b(?:i\s+(?:need|have|should|must|'?ll|will|want)\s+to\s+{_META_VERB}"
    rf"|let\s+(?:me|'?s|us)\s+{_META_VERB}"
    rf"|i'?m\s+(?:going\s+to|gonna)\s+{_META_VERB}"
    rf"|i\s+{_META_VERB}(?:ed)?\b)",
    re.I,
)

#: A SELF-DIRECTED IMPERATIVE. A bare directive built on a metalinguistic verb. "Answer both."
#: The user is not the one who answers, so this is an instruction she is giving herself.
_SELF_IMPERATIVE_RE = re.compile(rf"^\s*{_META_VERB}\b", re.I)

#: DISCOURSE OBJECTS -- pro-forms standing for the question or the reply, rather than for
#: anything in the world.
_DISCOURSE_OBJECT_RE = re.compile(
    r"\b(?:this|that|it|both|these|those|the\s+(?:question|questions|answer|first|second)"
    r"|what\s+i\s+(?:actually\s+)?(?:saw|said|meant|have))\b",
    re.I,
)

#: WORDS THAT POINT AT THE USER'S WORLD. Not a garment lexicon -- the caller injects the read's
#: own terms. This is the residual: things a coaching sentence is about when it is about
#: anything.
_WORLD_RE = re.compile(
    r"\b(?:fit|fits|colour|color|shirt|tee|top|trouser|trousers|pant|pants|jean|jeans"
    r"|jacket|coat|boot|boots|shoe|shoes|sneaker|sneakers|blazer|hoodie|sweater|knit"
    r"|belt|watch|bag|hat|cap|sock|socks|suit|dress|short|shorts|chino|chinos|cargo|cargos"
    r"|navy|black|white|grey|gray|brown|olive|cream|tan|beige|charcoal|burgundy|khaki"
    r"|wear|wearing|works|work|looks|look|dinner|brunch|interview|date|office|casual"
    r"|proportion|proportions|texture|layer|layering|tuck|tucked|break|silhouette)\b",
    re.I,
)


def _third_party_in_evidence(said_window: Any, verdict: Any, state: Any = None) -> bool:
    """Is there anyone for a third-person pronoun to refer to besides the user?"""
    for text in said_window or []:
        if _THIRD_PARTY_RE.search(str(text or "")):
            return True
    if isinstance(verdict, dict):
        per = verdict.get("perception")
        if isinstance(per, dict):
            subjects = per.get("subjects")
            blob = str(subjects) if subjects is not None else ""
            if re.search(r"third_party|other_person|multiple", blob, re.I):
                return True
            if isinstance(subjects, (list, tuple)) and len(subjects) > 1:
                return True
    if state is not None and _THIRD_PARTY_RE.search(str(state)):
        return True
    return False


@dataclass
class AddressLeak:
    """One sentence that is not addressed to the user."""

    n: Any = None
    kind: str = ""
    sentence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"n": self.n, "kind": self.kind, "sentence": self.sentence[:200]}


def leaks_in(
    spoken: str,
    *,
    said_window: Any = (),
    verdict: Any = None,
    state: Any = None,
) -> list[AddressLeak]:
    """Every sentence in this turn that is not spoken to the user. Never raises.

    Three kinds, and they are the three ways the address can fail:

      third_person   she refers to the user as "he"
      deliberation   she narrates producing the reply
      self_directed  she instructs herself
    """
    out: list[AddressLeak] = []
    try:
        third_party = _third_party_in_evidence(said_window, verdict, state)
        for sentence in _SENTENCE_RE.split(spoken or ""):
            sentence = sentence.strip()
            if not sentence:
                continue
            second_person = bool(_SECOND_PERSON_RE.search(sentence))
            points_at_world = bool(_WORLD_RE.search(sentence))

            # THIRD PERSON ABOUT THE USER. Suppressed whenever anyone else is in evidence --
            # that is the negative fixture, and it passes by construction.
            if not third_party and _THIRD_PERSON_RE.search(sentence) and not second_person:
                out.append(AddressLeak(kind="third_person", sentence=sentence))
                continue

            # DRAFTING NARRATION. A first-person deliberation verb whose object is the reply.
            # "Let me think about what I actually saw" leaks; "I'd swap the boots" does not,
            # because it points at the world.
            if _DELIBERATION_RE.search(sentence) and not points_at_world:
                if _DISCOURSE_OBJECT_RE.search(sentence) or not second_person:
                    out.append(AddressLeak(kind="deliberation", sentence=sentence))
                    continue

            # A SELF-DIRECTED IMPERATIVE. "Answer both." The user is not the one answering, so
            # a directive on a metalinguistic verb with no second-person object is hers.
            if (
                _SELF_IMPERATIVE_RE.search(sentence)
                and not second_person
                and not points_at_world
                and _DISCOURSE_OBJECT_RE.search(sentence)
            ):
                out.append(AddressLeak(kind="self_directed", sentence=sentence))
    except Exception:  # noqa: BLE001 — an instrument must not fail the run
        return out
    return out
