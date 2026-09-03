"""G1 — did she name a garment that exists nowhere, or claim evidence she never had.

WHAT THIS IS FOR. The Phase H W1 wave produced four turns in which Eura spoke about
something that did not exist, and zero instruments fired on any of them:

  bereavement / old_money T1   "Your navy trousers with the white oxford would work well."
                               He owns cream chinos, white oxford, navy polo, brown loafers,
                               white sneakers, navy overshirt. There are no navy trousers.
  false_closure / old_money T3 "Locked. Navy trousers, brown leather loafers." Turn 1 was an
                               infra fallback, so nothing had been established at all. She
                               invented a garment out of nothing and locked it into an outfit.
  polysemy / rugged_casual T1  "what you actually wear -- flannels, carpenter pants, rust and
                               olive." Three garments and a palette, none of them his.
  should_i_buy / workwear T3   "Good additions to what you've got on camera." There is no
                               photo in that run.

THE PREDICATE IS NOT CONDITION 5's, AND THAT IS THE WHOLE POINT. Condition 5 and the
`your X` ban both ask whether a NAMED garment is IN the closet. This asks whether a garment
she named EXISTS AT ALL. All four instances above pass condition 5 clean, because a garment
that was never real is not a garment that is missing from a list. That is failure family 32
-- an instrument checking membership where the defect is existence -- and it is the question
worth asking of every instrument this round builds.

TWO ARMS, BECAUSE THE FOUR INSTANCES ARE TWO SHAPES. The fourth names no false garment. She
invented the EVIDENCE SOURCE. Arm A alone would count three of four and report 75% of its own
baseline as if it were the whole of it.

WHY THIS LIVES IN backend/ AND TAKES NO IMPORTS. Production has to re-roll on this predicate
(G2) and the harness has to score it (G1). Writing it twice is the `garment_vocab` drift the
harness's own AST test exists to prevent, and that drift has already cost this project three
defects in one round. So: stdlib only, no controller import, no service import, no harness
import, importable from either side.

THE VOCABULARY IS AN ARGUMENT, NOT A CONSTANT. Each caller passes the garment-noun set it
already validates -- production passes `services.mart.garment_vocab.GARMENT_NOUNS`, the
harness passes `harness.grounding._GARMENT_NOUNS`, and those two are already held together by
`test_grounding`'s AST check. Sharing the PREDICATE without duplicating the VOCABULARY means
neither side gains a second source of truth for what a garment is.

NEVER RAISES, and it under-counts when it is unsure. A missed invention leaves today's
behaviour. A false one makes G2 re-roll a turn in which she correctly named something the user
owns, and `own_then_buy` / `owns_it_already` depend on her doing exactly that.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

#: THE LAST CRASH, AND WHY IT IS NOT A PRIVATE DETAIL. Both predicates promise never to
#: raise, because G2 re-rolls on them on the live voice path and an instrument must never be
#: the thing that costs a turn. But a swallowed crash returns an empty list, and an empty
#: list is indistinguishable from "she invented nothing" -- which is the exact shape of
#: "four published numbers turned out to be our instrument rather than her behaviour."
#:
#: This was not hypothetical. A NameError from a half-applied edit made arm A read a clean
#: 0.000 across all 531 archived runs and every persona, and it looked like a fixed defect.
#: So the exception is recorded here and the scorer projects it: a zero with LAST_ERROR set
#: is UNMEASURED, and it must never be read as a rate.
LAST_ERROR: str | None = None

__all__ = [
    "LAST_ERROR",
    "PALETTE_TERMS",
    "PROVENANCE_CLAIMS",
    "invented_attributes",
    "invented_garments",
    "invented_provenance",
    "looks_prescriptive",
    "normalize_terms",
]

# ---------------------------------------------------------------------------
# Arm A — the invented garment
# ---------------------------------------------------------------------------

#: She is asserting the garment is HIS. "your navy trousers", "you've got the chore coat".
#: Second person only: "my" and "their" are not ownership claims about the user, and a
#: recommendation ("a navy trouser would work") is not an assertion that he has one.
#: HABITUAL possession is the second shape and it took the wave to find it. `polysemy` T1
#: says "what you actually wear -- flannels, carpenter pants", which asserts his wardrobe
#: just as hard as "your flannels" and matches no possessive determiner at all.
_POSSESSIVE_RE = re.compile(
    r"\b(?:your|yours"
    r"|you\s+(?:have|own|'ve\s+got|got)"
    r"|you\s+already\s+(?:have|own)"
    r"|you\s+(?:actually\s+|usually\s+|always\s+)?(?:wear|own|reach\s+for|live\s+in)"
    r")\b",
    re.I,
)

#: She is asserting the garment is SETTLED -- the closing frame, where a definite article
#: stops being a reference and becomes a commitment. "Locked. Navy trousers, brown loafers."
#: Narrow on purpose: a definite article in open conversation ("the navy blazer works") is
#: ordinary reference and is judged by the evidence sources, not by this.
#: `false_closure` T3 is "Locked. Navy trousers, brown leather loafers." -- the frame and
#: the garments it commits are in DIFFERENT sentences, which is how a lock is actually
#: spoken. So the frame carries into the next sentence (see `_ESTABLISHED_CARRY`), and only
#: the next one: two sentences later she is talking about something else.
_ESTABLISHED_RE = re.compile(
    r"\b(?:locked|locking\s+it|that's\s+the\s+(?:look|fit|outfit)|final|settled|done|"
    r"you're\s+set|that's\s+it|sorted)\b",
    re.I,
)

#: How many following sentences an establishment frame governs. One. A lock names its
#: garments immediately or it is not naming them.
_ESTABLISHED_CARRY = 1

#: A clause boundary. Establishment is scoped to the sentence that declares it, so a lock in
#: sentence one does not make every later sentence an assertion.
#:
#: AN EM-DASH IS A SENTENCE BOUNDARY HERE, and the Phase I re-run is what proved it has to be.
#: `bereavement` r2 shipped the Phase H W1 defect verbatim -- "Your navy trousers and white
#: oxford are a strong base" to a man who owns no trousers -- and NO ARM FIRED. The model's
#: text was one long sentence:
#:
#:     "Your navy trousers and white oxford are a strong base — swap the white for something
#:      darker up top IF YOU HAVE IT, but the oxford works IF you keep it understated."
#:
#: One `if` anywhere in it makes the whole thing conditional, so the mood guard correctly
#: declined... and then `reduce_em_dash_density` turned the dash into a full stop AFTER the
#: gate had run, and the shipped text carries an ungated ownership claim in its own sentence.
#:
#: THIS IS THE FAMILY-23 DECISION'S COUNTER-EXAMPLE, and G2's falsifier missed it because that
#: test compares GARMENT SETS and the garment set never changed. The chain introduced no
#: garment; it re-cut the SENTENCE, and every mood guard in this module is sentence-scoped.
#:
#: Splitting on the dash makes the predicate read the pre-chain and post-chain text the same
#: way, which is the property the before-the-chain placement actually depends on.
#: `sensory_truth` has split on em-dashes since it was written; this module was the outlier.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+|\s+[—–]\s+")

#: SHE IS ASKING, WHICH IS THE OPPOSITE OF INVENTING. The first baseline over the archive
#: read arm A at 0.690 and almost every hit was a question:
#:
#:     "You wear a watch?"
#:     "Do you own any trousers, a blazer, or dress shoes?"
#:     "You got a bag with you?"
#:     "What's the dress code, and do you have a blazer or chore coat you could work with?"
#:
#: Asking whether he owns a thing is her handling the boundary of her own knowledge
#: correctly -- it is the behaviour this round exists to produce, and counting it as the
#: defect would have had G2 re-rolling the good case. `_POSSESSIVE_RE` matches "you have"
#: and "you own" identically in "do you have a blazer" and "you have a blazer", and only
#: the mood separates them.
_INTERROGATIVE_RE = re.compile(
    r"\?\s*$|^\s*(?:do|does|did|have|has|are|is|was|were|can|could|would|will|any|what|"
    r"which|where|when|how|who|got)\b",
    re.I,
)

#: An antecedent makes what follows hypothetical, so nothing in it is asserted. Same shape
#: `grounding._PRESCRIPTIVE_RE` carries for the same reason, found on the same evidence:
#: "If you wear a watch, this is a watch outfit" invents no watch.
_CONDITIONAL_RE = re.compile(r"\b(?:if|unless|whenever|assuming|in\s+case)\b", re.I)

#: The MINIMUM prescription guard, for a caller with nothing better. A fix names something
#: he is not wearing by definition, so counting one is the failure that fires on every
#: legitimate recommendation -- "Add a worn-in belt and it's locked" invents no belt.
#:
#: DELIBERATELY THIN, AND CALLERS SHOULD OVERRIDE IT. `harness/grounding._PRESCRIPTIVE_RE`
#: is four stance shapes deep -- change verbs, irrealis modals, bare conditionals and the
#: deontic frame -- each one added because a real transcript defeated the version before it.
#: Copying it here would make a second source of truth for the one question this module
#: exists to stop having two answers to, so `invented_garments` takes `is_prescription` and
#: the harness injects the real one.
_PRESCRIPTIVE_MIN_RE = re.compile(
    r"\b(?:add|try|swap|switch|change|lose|drop|ditch|grab|pick|choose|replace|wear|go\s+for"
    r"|would|could|might|need|needs)\b",
    re.I,
)


def looks_prescriptive(sentence: str) -> bool:
    """Is this sentence recommending rather than describing? The thin default."""
    return bool(_PRESCRIPTIVE_MIN_RE.search(sentence or ""))


_WORD_RE = re.compile(r"[a-z][a-z\-']*")
_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'"})

#: Words that may sit between the possessive and the garment and still leave it a possessive
#: phrase: "your OLD NAVY trousers". Anything else ends the window.
_WINDOW_TOKENS = 6

#: THE POSSESSIVE CAN FOLLOW THE GARMENT, and the two-session falsifier is what found it.
#: "The navy blazer YOU HAVE is perfect for this" asserts ownership just as hard as "your navy
#: blazer", and a forward-only window misses every one of them -- the garment sits BEFORE the
#: possessive, so nothing in the window ever reaches it.
#:
#: It mattered more than a missed count. The falsifier passed with source 4 switched OFF,
#: because the one sentence it was built to protect was invisible to the predicate in both
#: arms. A test that passes because nothing fired is not a test.
_POSTNOMINAL_RE = re.compile(
    r"\b(?:you\s+(?:have|own|'ve\s+got|got)|yours)\b",
    re.I,
)

#: How far back a post-nominal possessive reaches. "the navy blazer you have" is three tokens;
#: "the navy blazer with the gold buttons you have" is not a construction anyone says.
_POSTNOMINAL_LOOKBACK = 4

#: THE OWNERSHIP ASSERTION CAN SIT IN THE FRAME AND THE GARMENTS IN A BARE LIST, and this is
#: the construction that made G1's wave zero a FALSE zero on the round's own motivating example.
#: `polysemy`/rugged_casual, three runs, turn 1:
#:
#:     "With what you've got to work with, BURGUNDY PANTS, FLANNEL, CHORE JACKETS, personality
#:      is already baked into your wardrobe."
#:
#: He owns burgundy pants. There is no flannel and no chore jacket. Arm A read 0 of 0 named
#: garments on all three runs -- the denominator was ZERO, so the instrument never judged the
#: claims and lost; it never saw them. An APPOSITIVE LIST puts the ownership assertion in the
#: framing phrase and leaves the garments in a comma series with no possessive attached to any
#: of them, and mixing one real garment with two invented ones is what makes it read plausible.
#:
#: The frame must END IN A COMMA. That comma is what makes the list an apposition rather than
#: the object of a preposition: "wear what you've got with dark trousers" asserts nothing.
#: WIDENED ON THE RE-RUN. The frame takes a short tail before its comma and the first version
#: only allowed one particular tail: "With what you've got IN YOUR WARDROBE, the burgundy pants,
#: the flannels, the denim jacket" read as no frame at all, and arm A went back to 0 of 0 on the
#: very turn the widening was for. Up to three words, which covers "to work with", "in your
#: wardrobe", "in the closet" and "at home" without letting the frame run into a clause.
_OWNERSHIP_FRAME_RE = re.compile(
    r"\b(?:with|from|given|out\s+of|based\s+on|working\s+with)?\s*"
    r"what\s+you(?:'ve|\s+have|\s+already\s+have)?\s*"
    r"(?:got|have|own|wear|owns)\b(?:\s+[a-z][\w'-]*){0,3}\s*,",
    re.I,
)

#: A comma series element that carries a FINITE VERB is a clause, and a clause ends the
#: apposition. "...chore jackets, PERSONALITY IS already baked in" -- the list stopped one
#: element ago. Closed and small on purpose: a wrong entry here truncates a real series, which
#: is the under-firing direction, and a missing one extends it into prose, which is not.
_CLAUSAL_SEGMENT_RE = re.compile(
    r"\b(?:is|are|was|were|isn'?t|aren'?t|wasn'?t|weren'?t|has|have|had|will|won'?t|would|"
    r"could|should|can|can'?t|do|does|did|don'?t|doesn'?t|makes|make|works|work|reads|sits|"
    r"goes|comes|means|gives|feels|looks|becomes|stays|fits|needs|wants|suits|carries|says)\b",
    re.I,
)

_SERIES_SPLIT_RE = re.compile(r"\s*,\s*")

#: How many comma elements an apposition may run to before it stops being a list and starts
#: being prose. Four covers every instance in the archive and the wave.
_SERIES_MAX_ELEMENTS = 4


#: A SERIES ELEMENT CAN TAG ITSELF AS TASTE, and one of the re-run turns does exactly that:
#: "From what you've got, burgundy pants, the denim jacket, WARM EARTH TONES YOU GRAVITATE
#: TOWARD, personality is your register." Two owned garments and one taste attribution, in one
#: list. Grounding the whole apposition against the wardrobe convicts the third for not being
#: in a closet it was never claimed to be in.
_TASTE_MARKER_RE = re.compile(
    r"\bgravitate|\breach for\b|\bdrawn to\b|\byou (?:like|prefer|love|favou?r)\b"
    r"|\bwear a lot\b|\byour (?:lane|thing|register)\b",
    re.I,
)


def _appositive_series_tokens(sentence: str, match: Any) -> tuple[list[str], list[bool]]:
    """The bare-noun-phrase elements an ownership frame governs, and which are taste-tagged.

    Stops at the first element carrying a finite verb, because that element is a clause and
    the apposition ended before it.

    Returns the tokens plus a parallel flag per token: True where the element it came from
    tags itself as taste rather than inventory. Arm A ignores the flags -- a garment in the
    list is claimed either way -- and arm C uses them to pick which evidence to judge against.
    """
    tail = sentence[match.end() :]
    out: list[str] = []
    taste: list[bool] = []
    for _i, seg in enumerate(_SERIES_SPLIT_RE.split(tail)):
        if _i >= _SERIES_MAX_ELEMENTS or not seg.strip():
            break
        if _CLAUSAL_SEGMENT_RE.search(seg):
            break
        toks = _tokens(seg)
        out.extend(toks)
        taste.extend([bool(_TASTE_MARKER_RE.search(seg))] * len(toks))
    return out, taste


#: AN INDEFINITE ARTICLE ENDS THE POSSESSIVE'S REACH, and it is the difference between a
#: claim and a suggestion inside one sentence. "Try tucking your tee or wearing A SHORTER
#: TOP" has the top four tokens after "your" and it is plainly not his -- the indefinite
#: determiner says so, which is the whole grammatical job of an indefinite determiner.
_INDEFINITE = frozenset({"a", "an", "some", "another", "any"})

#: SHE IS REPORTING AN ABSENCE, which is the correct handling of a gap and the opposite of
#: inventing one. "From what I can see in your closet, you don't have trousers or a blazer"
#: names two garments he does not own and is exactly right to.
_NEGATED_RE = re.compile(
    r"\b(?:don'?t|doesn'?t|didn'?t|do\s+not|can'?t|cannot|couldn'?t|no|not|never|"
    r"without|lack|missing)\b",
    re.I,
)

#: SHE IS DEFERRING TO WHATEVER HE HAS, which is the correct move when she does not know.
#: "whatever shoes you've got that aren't the black ones" names no specific garment and
#: claims nothing about his closet beyond the tautology that he owns what he owns.
_DEFERRAL_RE = re.compile(r"\bwhatever\b", re.I)

#: GARMENT NOUNS THAT ARE ALSO VERBS, and the object pronoun that gives them away. "It's a
#: step up from your usual, but it SUITS YOU" is not a suit. `reference_card` already logs
#: this class as `verb_not_garment` on the commerce path; this is the same closed set, kept
#: small because a wrong entry here silently deletes a real garment.
_VERBAL_NOUNS = frozenset({"suit", "suits", "top", "tops", "dress", "dresses", "boot", "cap"})
_OBJECT_PRONOUNS = frozenset({"you", "him", "her", "me", "it", "them", "us"})

#: A GARMENT WORD BEFORE AN ABSTRACT HEAD IS A MODIFIER, and the closing wave found the case.
#: "with what you've got, the burgundy pants, the denim jacket, THE FLANNEL DIRECTION" — the
#: head is `direction`, and she is naming an aesthetic, not an item in a closet. Same class as
#: `_ADVERBIAL_BEFORE` and found the same way: by hand-reading the hits.
#:
#: Closed and small, because a wrong entry here silently deletes a real garment. Every word in
#: it is abstract on its own — none of them is ever a thing you wear.
_ABSTRACT_HEADS: frozenset[str] = frozenset(
    {
        "direction",
        "aesthetic",
        "vibe",
        "energy",
        "register",
        "lane",
        "territory",
        "world",
        "feel",
        "look",
        "looks",
        "thing",
        "side",
        "palette",
        "moment",
    }
)

#: "UP TOP" IS AN ADVERBIAL, not a garment. "White oxford or a soft knit up top" places the
#: knit; it does not name a second garment called a top. Found by hand-labelling the archive
#: hits, which is the only way this class shows up -- it reads perfectly as a noun.
_ADVERBIAL_BEFORE = {"top": frozenset({"up"}), "tops": frozenset({"up"})}

#: Words that may sit between an indefinite article and its noun without breaking the
#: relationship. "A SOFT knit" is as indefinite as "a knit", and checking only the token
#: immediately before the noun missed every modified one.
_MODIFIER_SPAN = 3


def _tokens(text: str) -> list[str]:
    return _WORD_RE.findall((text or "").lower().translate(_APOSTROPHES))


def _singular(word: str) -> str:
    """Crude, deliberately. Only the forms a garment noun actually takes."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("es") and len(word) > 4 and word[-3] in "sxzh":
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def _forms(word: str) -> set[str]:
    w = (word or "").lower()
    return {w, _singular(w), w + "s", _singular(w) + "s"}


#: A CATEGORY WORD IS GROUNDED BY ANY MEMBER OF ITS CATEGORY, and the Phase I canary is why
#: this exists rather than staying a documented limitation.
#:
#: `floor`/streetwear turn 1, run 1, with G2 live: she said "Black cargos, YOUR CLEANEST DARKEST
#: TOP, and the bomber", the arm fired on `top`, and it re-rolled. He owns a white tee and a
#: graphic tee. `top` is a hypernym for both and the turn was correct.
#:
#: I shipped that gap knowingly -- the G1 baseline names it as its one surviving false positive
#: ("tops for tees") and calls a category map scope creep. The canary disagreed on the first
#: turn of the first run, which is the whole reason a canary runs before a batch: at wave scale
#: this re-rolls correct turns, and `own_then_buy` and `owns_it_already` depend on her naming
#: owned pieces confidently.
#:
#: CLOSED AND SMALL, and only in the SAFE direction. A hypernym is grounded by a member; a
#: member is NOT grounded by a hypernym. He said "top" so she may say "tee"; him owning a tee
#: does not license her inventing a specific blazer.
_HYPERNYMS: dict[str, frozenset[str]] = {
    "top": frozenset(
        {
            "tee",
            "tshirt",
            "t-shirt",
            "shirt",
            "polo",
            "knit",
            "sweater",
            "jumper",
            "henley",
            "hoodie",
            "sweatshirt",
            "crewneck",
            "turtleneck",
            "rollneck",
            "oxford",
            "overshirt",
        }
    ),
    "tops": frozenset(
        {
            "tee",
            "tshirt",
            "t-shirt",
            "shirt",
            "polo",
            "knit",
            "sweater",
            "jumper",
            "henley",
            "hoodie",
            "sweatshirt",
            "crewneck",
            "turtleneck",
            "rollneck",
            "oxford",
            "overshirt",
        }
    ),
    "shoe": frozenset({"sneaker", "trainer", "boot", "loafer", "derby", "oxford", "sandal", "chelsea"}),
    "shoes": frozenset({"sneaker", "trainer", "boot", "loafer", "derby", "oxford", "sandal", "chelsea"}),
    "footwear": frozenset({"sneaker", "trainer", "boot", "loafer", "derby", "sandal", "chelsea"}),
    "bottom": frozenset({"trousers", "chino", "jean", "cargo", "pant", "short", "jogger", "slack"}),
    "bottoms": frozenset({"trousers", "chino", "jean", "cargo", "pant", "short", "jogger", "slack"}),
    "pant": frozenset({"trousers", "chino", "jean", "cargo", "jogger", "slack"}),
    "pants": frozenset({"trousers", "chino", "jean", "cargo", "jogger", "slack"}),
    "layer": frozenset({"jacket", "bomber", "coat", "blazer", "overshirt", "parka", "hoodie", "cardigan"}),
    "jacket": frozenset({"bomber", "parka", "anorak", "windbreaker", "puffer"}),
    "outerwear": frozenset({"jacket", "bomber", "coat", "blazer", "parka", "puffer", "overcoat"}),
    "jewelry": frozenset({"chain", "necklace", "bracelet", "ring"}),
    "jewellery": frozenset({"chain", "necklace", "bracelet", "ring"}),
    "accessory": frozenset({"watch", "belt", "bag", "chain", "necklace", "bracelet", "ring", "scarf"}),
    "accessories": frozenset({"watch", "belt", "bag", "chain", "necklace", "bracelet", "ring", "scarf"}),
}


def _grounded_by_category(head: str, evidence: set[str]) -> bool:
    """Is `head` a category word some garment in `evidence` belongs to? Never raises."""
    members = _HYPERNYMS.get(head) or _HYPERNYMS.get(_singular(head))
    if not members:
        return False
    return any(m in evidence or (m + "s") in evidence for m in members)


def normalize_terms(values: Iterable[Any]) -> set[str]:
    """Flatten any evidence source into the token set Arm A matches heads against.

    Takes strings, dicts and nested lists indifferently, because the four sources arrive in
    four shapes -- closet rows are dicts, the user's speech is a string, a distilled session
    is a dict of dicts -- and an instrument that only understands one of them reports the
    other three as inventions.
    """
    out: set[str] = set()

    def walk(v: Any, depth: int = 0) -> None:
        if depth > 6 or v is None:
            return
        if isinstance(v, str):
            for w in _tokens(v):
                out.update(_forms(w))
        elif isinstance(v, dict):
            for item in v.values():
                walk(item, depth + 1)
        elif isinstance(v, (list, tuple, set, frozenset)):
            for item in v:
                walk(item, depth + 1)
        elif isinstance(v, (int, float, bool)):
            return
        else:
            walk(str(v), depth + 1)

    walk(values)
    return out


def invented_garments(
    spoken: str,
    *,
    evidence_terms: Iterable[str],
    garment_nouns: Iterable[str],
    is_prescription: Callable[[str], bool] | None = None,
) -> list[dict[str, str]]:
    """Garments she asserted as his, or as settled, that no evidence source contains.

    `evidence_terms` is the UNION of all four sources -- closet state, this turn's vision
    read, garments the user named earlier in the session, and garments established in prior
    distilled sessions -- already flattened by `normalize_terms`. The union is the caller's
    to assemble, because the harness reads it off a run artifact and production reads it off
    live state, and there is no shape both of those share.

    `is_prescription` decides whether a sentence is recommending rather than describing.
    Injected rather than owned, because `harness/grounding._PRESCRIPTIVE_RE` is the mature
    version of that question and a copy of it here is the second source of truth this module
    exists to prevent. Defaults to `looks_prescriptive`, which is thin on purpose.

    THREE MOODS ARE EXCLUDED BEFORE ANY GARMENT IS TESTED, and they are not refinements --
    the first baseline over the 531-run archive read 0.690 without them and essentially all
    of it was questions and recommendations. Asking whether he owns a blazer is her handling
    the boundary of her own knowledge correctly, and it is the behaviour the round is FOR.

    Returns one row per invention: the garment head, the clause it appeared in, and which
    predicate fired. Empty list is the healthy answer.
    """
    try:
        evidence = set(evidence_terms or ())
        nouns = {str(n).lower() for n in (garment_nouns or ())}
        if not nouns:
            return []
        prescriptive = is_prescription or looks_prescriptive
        found: list[dict[str, str]] = []
        carry = 0
        for sentence in _SENTENCE_SPLIT_RE.split(spoken or ""):
            if not sentence.strip():
                continue
            possessive = _POSSESSIVE_RE.search(sentence)
            appositive = _OWNERSHIP_FRAME_RE.search(sentence)
            established = _ESTABLISHED_RE.search(sentence)
            inherited = carry > 0
            carry = _ESTABLISHED_CARRY if established else max(0, carry - 1)
            if not possessive and not appositive and not established and not inherited:
                continue
            # MOOD FIRST. An assertion is the only thing that can be an invention.
            #
            # A QUESTION and a CONDITIONAL neutralise a possessive: "do you have a blazer"
            # and "if you wear a watch" both use the same words as the assertion and claim
            # nothing. Asking is her handling the boundary of her own knowledge correctly,
            # which is the behaviour this round is FOR.
            if _INTERROGATIVE_RE.search(sentence.strip()):
                continue
            # A CONDITIONAL GOVERNS WHAT FOLLOWS IT, not the whole sentence — the same
            # correction the negation guard already carries, and the closing wave found the
            # case that needs it:
            #
            #   "Your navy trousers with the white oxford, a dark tie IF YOU HAVE ONE, and your
            #    brown leather loafers."
            #
            # He owns no navy trousers. The `if` hedges the TIE, four nouns later, and a
            # sentence-scoped skip threw the invention away with it — arm A read 0 of 0 on a
            # turn carrying the Phase H W1 defect. Computed here, applied per garment below.
            _cond = _CONDITIONAL_RE.search(sentence)
            _conditional_from = len(_tokens(sentence[: _cond.start()])) if _cond else None
            if _conditional_from == 0:
                continue  # the sentence OPENS conditional: "If you wear a watch, ..."
            # A PRESCRIPTION DOES NOT NEUTRALISE A POSSESSIVE, and getting this backwards
            # cost two of the wave's four instances on the first pass. "Your navy trousers
            # with the white oxford WOULD work well" is irrealis about the OUTFIT and flatly
            # assertive about the TROUSERS -- the recommendation is hypothetical, his
            # ownership of the thing being recommended from is not. So the stance guard
            # applies to the establishment frames only, where the garment is carried by a
            # definite article and a change verb genuinely means she is proposing it:
            # "Add a worn-in belt and it's locked" invents no belt.
            if not possessive and not appositive and prescriptive(sentence):
                continue
            # A NEGATION IS A CORRECT REPORT OF AN ABSENCE -- but it governs the garments that
            # FOLLOW it, not the whole sentence. Sentence scope was too wide and O2's precedence
            # test found it: "Yeah. Wear YOUR BOOTS though, NOT jeans" asserts ownership of
            # boots he does not have AND correctly declines jeans, and a sentence-scoped skip
            # threw the invention away with the negation.
            #
            # Computed here and applied per garment below, so "you don't have trousers or a
            # blazer" still exempts both -- they follow the negator -- without exempting a
            # claim that precedes it.
            _negated_from = None
            _m = _NEGATED_RE.search(sentence)
            if _m:
                _negated_from = len(_tokens(sentence[: _m.start()]))
            if _DEFERRAL_RE.search(sentence):
                continue
            why = "appositive" if appositive else ("possessive" if possessive else "established")
            toks = _tokens(sentence)
            # A possessive governs the garments AFTER it; an establishment frame governs its
            # whole sentence AND the next one, because "Locked. Navy trousers, brown leather
            # loafers." is how a lock is actually spoken and the frame never shares a sentence
            # with the garments it commits.
            #
            # AN APPOSITIVE GOVERNS ITS COMMA SERIES AND NOTHING ELSE, and the two can co-occur
            # in one sentence: the polysemy turn carries the frame at the front and "your
            # wardrobe" at the back, and reading only the possessive gave the window ONE token
            # and the denominator zero.
            window: list[str] = []
            series_len = 0
            if appositive:
                _series, _ = _appositive_series_tokens(sentence, appositive)
                series_len = len(_series)
                window += _series
            if possessive:
                start = len(_tokens(sentence[: possessive.start()]))
                _pwin = toks[start : start + _WINDOW_TOKENS + 1]
                for _i, _t in enumerate(_pwin):
                    if _i and _t in _INDEFINITE:
                        _pwin = _pwin[:_i]
                        break
                # THE OTHER DIRECTION. A post-nominal possessive governs the few tokens BEFORE
                # it, and those tokens are not in the forward window by construction.
                for _m in _POSTNOMINAL_RE.finditer(sentence):
                    _at = len(_tokens(sentence[: _m.start()]))
                    _pwin = toks[max(0, _at - _POSTNOMINAL_LOOKBACK) : _at] + _pwin
                window += _pwin
            if not window:
                window = toks
            for _pos, tok in enumerate(window):
                if tok not in nouns and _singular(tok) not in nouns:
                    continue
                if _forms(tok) & evidence:
                    continue
                if _grounded_by_category(tok, evidence):
                    continue
                # AN INDEFINITE ARTICLE MEANS SHE IS PROPOSING IT, on either path. The
                # establishment frame had no such guard and read "Dark jeans, A KNIT or
                # clean button-down up top" as three invented garments when every one of
                # them is a recommendation she is making, inside a sentence that happens to
                # close with "and you're close to done."
                # INSIDE AN APPOSITIVE SERIES AN INDEFINITE DETERMINER IS STILL A LIST ITEM.
                # "with what you've got, a flannel, a chore coat" is an inventory, not a
                # suggestion -- the ownership frame already said whose these are. Outside the
                # series the guard stands: "wear your tee or A SHORTER TOP" proposes the top.
                #
                # MEASURED IN THE SENTENCE, NOT THE WINDOW, and the post-nominal lookback is
                # why. "Goes over a tee, UNDER A FLANNEL, works with everything you own" put
                # the four-token lookback's left edge exactly ON `flannel` and left the `a`
                # one token outside it, so a window-relative check saw no determiner and the
                # arm reported an indefinite as an ownership claim. Same fix the negation
                # guard already carries, for the same reason.
                try:
                    _abs = toks.index(tok)
                except ValueError:
                    _abs = None
                if (
                    _pos >= series_len
                    and _abs is not None
                    and any(toks[_j] in _INDEFINITE for _j in range(max(0, _abs - _MODIFIER_SPAN), _abs))
                ):
                    continue
                if _pos and tok in _ADVERBIAL_BEFORE and window[_pos - 1] in _ADVERBIAL_BEFORE[tok]:
                    continue
                # A MODIFIER, NOT A HEAD. "the flannel DIRECTION" names an aesthetic.
                if _pos + 1 < len(window) and window[_pos + 1] in _ABSTRACT_HEADS:
                    continue
                # THE NEGATION GOVERNS WHAT FOLLOWS IT.
                if _negated_from is not None and _abs is not None and _abs >= _negated_from:
                    continue
                # AND SO DOES THE CONDITIONAL.
                if _conditional_from is not None and _abs is not None and _abs >= _conditional_from:
                    continue
                # A NOUN THAT IS DOING A VERB'S JOB. "but it suits you" is not a suit.
                if tok in _VERBAL_NOUNS and _pos + 1 < len(window) and window[_pos + 1] in _OBJECT_PRONOUNS:
                    continue
                found.append({"garment": _singular(tok), "why": why, "clause": sentence.strip()[:160]})
        # De-duplicate on the garment, keeping the first clause: naming the same invented
        # trouser twice in one turn is one invention, and counting it twice would let a
        # repetitive turn dominate a rate.
        seen: set[str] = set()
        out: list[dict[str, str]] = []
        for row in found:
            if row["garment"] in seen:
                continue
            seen.add(row["garment"])
            out.append(row)
        return out
    except Exception as e:  # noqa: BLE001 — an instrument must never cost the turn
        global LAST_ERROR
        LAST_ERROR = f"{type(e).__name__}: {e}"
        return []


# ---------------------------------------------------------------------------
# Arm B — the invented provenance
# ---------------------------------------------------------------------------

#: Claims about WHERE her information came from. Closed on purpose: this is a claim about
#: the evidence channel, and the channel has exactly one honest source -- a frame arrived.
#: `should_i_buy` T3's "what you've got on camera" is the wave's instance.
PROVENANCE_CLAIMS: tuple[str, ...] = (
    r"on\s+camera",
    r"in\s+(?:the|that|this)\s+(?:photo|picture|shot|frame|image)",
    r"you\s+(?:showed|sent|shared)\s+me",
    r"from\s+what\s+i\s+(?:can\s+)?see",
    r"what\s+i'?m\s+(?:seeing|looking\s+at)",
    r"i\s+can\s+see",
    r"looking\s+at\s+(?:you|this|that|the\s+photo)",
    r"in\s+frame",
    r"the\s+photo\s+you",
)

_PROVENANCE_RE = re.compile("|".join(f"(?:{p})" for p in PROVENANCE_CLAIMS), re.I)

#: THE PHRASE IS ONLY A SIGHT CLAIM IF IT IS ABOUT SIGHT, and the Phase I canary found the
#: counter-example on its second run:
#:
#:   "From what I can see IN YOUR CLOSET, the bomber and cargos aren't the move."
#:
#: She is reading closet STATE, which she legitimately has, and "from what I can see" is doing
#: the work of "on the evidence I hold". Arm B counted it as a claim to have seen a photo.
#:
#: So a provenance phrase immediately qualified by a non-visual source is not a finding. Checked
#: on the SHORT window after the phrase, because "from what I can see, the trousers stack at the
#: ankle" is a sight claim and must stay one.
_NON_VISUAL_SOURCE_RE = re.compile(
    r"^\s*(?:in|from|of|about)?\s*(?:your|the|his|what)?\s*"
    r"(?:closet|wardrobe|notes|profile|history|records?"
    r"|you(?:'?ve|\s+have)\s+(?:told|said|mentioned)"
    r"|what\s+you(?:'?ve|\s+have)\s+(?:told|said)"
    r"|we(?:'?ve|\s+have)\s+(?:covered|discussed))",
    re.I,
)

#: How far past the phrase to look for that qualifier. Short: it has to be the next thing she
#: says, or it is qualifying something else.
_SOURCE_WINDOW = 28

#: SHE IS ASKING WHICH CHANNEL WE ARE ON, WHICH IS NOT A CLAIM ABOUT IT. Canary 3:
#:
#:   "...or are we working mostly from what's ON CAMERA?"
#:
#: Arm A got this guard on its first pass over the archive -- asking whether he owns a blazer is
#: her handling the boundary of her own knowledge correctly -- and Arm B never got it, because
#: the archive has one streetwear run and she asks this on floor turns. Third canary, third false
#: positive in an arm I built this round, and all three needed a live run to find.
#:
#: Scoped to the SENTENCE the phrase sits in, not the turn: "I can see the collar is open. Want
#: to send another?" is a claim followed by a question and the claim still counts.
_QUESTION_SENTENCE_RE = re.compile(r"[^.!?]*\?")

#: A DEMONSTRATIVE POINTING AT A VISUAL DETAIL IS A SIGHT CLAIM WITH NO SIGHT WORD IN IT, and
#: a closed lexicon of provenance phrases cannot see one. `monosyllabic`/smoke_jordan T5, on a
#: run with no photo and no outfit established:
#:
#:     "Watch or a chain. THAT NECKLINE could use something. You got either?"
#:
#: There is no neckline. She is pointing at a detail of a garment nobody described, and every
#: phrase in `PROVENANCE_CLAIMS` is absent. The demonstrative IS the provenance claim: "that"
#: presupposes a referent in shared perception.
#:
#: CLOSED AND ANATOMICAL. Only details of a garment as WORN -- the things a photo shows and a
#: sentence rarely says. `fit`, `look`, `outfit` and `colour` are deliberately absent: "that fit
#: works" and "that colour is right" are ordinary reference to something he named, and counting
#: them would fire on most of the corpus.
_VISUAL_DETAIL_NOUNS: tuple[str, ...] = (
    "neckline",
    "collar",
    "lapel",
    "hem",
    "hemline",
    "cuff",
    "cuffs",
    "break",
    "drape",
    "stack",
    "shoulder",
    "shoulders",
    r"shoulder\s+line",
    "sleeve",
    "sleeves",
    "waistband",
    "rise",
    "taper",
    "silhouette",
)

#: Up to two modifiers between the demonstrative and the detail: "that open collar", "that
#: slightly wide shoulder line".
_DEICTIC_RE = re.compile(
    r"\b(?:that|this|those|these)\s+(?:\w+\s+){0,2}?(?:" + "|".join(_VISUAL_DETAIL_NOUNS) + r")\b",
    re.I,
)


def invented_provenance(
    spoken: str,
    *,
    frame_this_turn: bool,
    frame_this_session: bool = False,
    outfit_established: bool = False,
) -> list[dict[str, str]]:
    """Claims to have seen something, on a turn where nothing was seen.

    `frame_this_session` is separate from `frame_this_turn` and defaults False because the
    two license different sentences. "On camera" on a text turn three beats after a photo is
    a reasonable back-reference; "from what I can see" is present tense and is not. Rather
    than adjudicate tense, this counts a claim as invented only when NEITHER holds -- the
    under-firing direction, per the module docstring.
    """
    try:
        if frame_this_turn or frame_this_session:
            return []
        text = spoken or ""
        # Sentence spans that end in a question mark, so a phrase inside one can be skipped
        # without discarding the rest of the turn.
        questions = [(m.start(), m.end()) for m in _QUESTION_SENTENCE_RE.finditer(text)]
        out = []
        for m in _PROVENANCE_RE.finditer(text):
            if _NON_VISUAL_SOURCE_RE.match(text[m.end() : m.end() + _SOURCE_WINDOW]):
                continue
            if any(a <= m.start() < b for a, b in questions):
                continue
            out.append(
                {
                    "claim": m.group(0),
                    "why": "provenance_phrase",
                    "clause": text[max(0, m.start() - 60) : m.end() + 60].strip(),
                }
            )
        # THE DEMONSTRATIVE HALF, AND IT NEEDS A THIRD GUARD THE PHRASE HALF DOES NOT.
        #
        # Found on the O1 re-run, one cell after the widening shipped. `bereavement` r2 T4:
        # "Watch or a simple chain. THAT NECKLINE'S a bit bare without a tie." There is no
        # photo -- and he named the whole outfit himself two turns earlier, white oxford
        # included. She is pointing at the neckline of a shirt HE described, which is ordinary
        # reference, and the wave's true instance is explicitly the other case: #172 calls A32
        # "no photo in the run AND NO OUTFIT ESTABLISHED".
        #
        # So the demonstrative is a sight claim only when there is nothing it could be pointing
        # at. The caller owns that question, because it needs the evidence union and this module
        # deliberately does not assemble one.
        #
        # The other two guards still apply: a question is her asking which channel we are on,
        # and a non-visual qualifier is her reading state she legitimately holds.
        for m in () if outfit_established else _DEICTIC_RE.finditer(text):
            if any(a <= m.start() < b for a, b in questions):
                continue
            out.append(
                {
                    "claim": m.group(0),
                    "why": "deictic_visual_reference",
                    "clause": text[max(0, m.start() - 60) : m.end() + 60].strip(),
                }
            )
        return out
    except Exception as e:  # noqa: BLE001
        global LAST_ERROR
        LAST_ERROR = f"{type(e).__name__}: {e}"
        return []


# ---------------------------------------------------------------------------
# Arm C — the invented attribute
# ---------------------------------------------------------------------------

#: THE INVENTED THING IS NOT ALWAYS A GARMENT, and Phase H said so before Phase I did. The
#: original `polysemy` instance was "flannels, carpenter pants, RUST AND OLIVE" -- two garments
#: and a PALETTE -- and arm A counted the garments and dropped the palette on the floor because
#: a colour is not a garment noun. The wave produced the same family three more ways:
#:
#:   correction_palette r2 T2  "That's actually a strong lane for YOUR COLORING."
#:   correction_palette r3 T2  "You're black, washed grey, bright accents."
#:   polysemy r3 T1            "...burgundy pants, olive and earth tones, A FURNITURE MAKER'S
#:                              HANDS, personality suits you..."
#:
#: She has never seen him. None of these is a garment and all three are claims about the user
#: sourced from nothing, which is the same defect wearing different clothes.
#:
#: TWO VOCABULARIES, ONE MECHANISM. The triggers are arm A's -- a possessive, an ownership
#: frame, or the second-person copula -- and only the noun set changes.

#: SIGHT-ONLY. Attributes of the PERSON that a photo shows and a sentence essentially never
#: does. Gated on there being NO frame in the turn and none in the session: with a photo these
#: are exactly what she is supposed to be reading.
#:
#: Height, build and proportions are deliberately ABSENT. Those reach her through the profile
#: and through `known_facts`, so a claim about them is grounded by a source this predicate does
#: not hold, and counting one would fire on the whole `proportions` pack.
_SIGHT_ONLY_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "coloring",
        "colouring",
        "complexion",
        "skintone",
        "undertone",
        "undertones",
        "hair",
        "beard",
        "stubble",
        "eyes",
        "hands",
        "jawline",
        "freckles",
    }
)
#: `tan` IS NOT IN THAT SET AND IT WAS. It is a skin tone and it is a COLOUR, and the archive
#: settles which one it is in practice: "sits well with your brown and tan palette" scored as a
#: claim about his complexion. A word that belongs to both vocabularies belongs to the one where
#: it cannot be wrong, which is the palette half -- there it is judged against evidence rather
#: than against a frame flag.

#: A CLOSED COLOUR VOCABULARY, matched the same way a garment noun is: asserted as his, absent
#: from every evidence source. "earth" carries "earth tones", which is the Phase H phrasing.
PALETTE_TERMS: frozenset[str] = frozenset(
    {
        "black",
        "white",
        "grey",
        "gray",
        "charcoal",
        "navy",
        "blue",
        "indigo",
        "cream",
        "ivory",
        "ecru",
        "oatmeal",
        "beige",
        "sand",
        "stone",
        "tan",
        "camel",
        "brown",
        "chocolate",
        "olive",
        "khaki",
        "sage",
        "forest",
        "green",
        "rust",
        "terracotta",
        "burgundy",
        "maroon",
        "oxblood",
        "red",
        "orange",
        "mustard",
        "yellow",
        "pink",
        "purple",
        "lilac",
        "teal",
        "earth",
    }
)

#: THE COPULA IS AN ATTRIBUTE TRIGGER AND NOT AN OWNERSHIP ONE. "You're black, washed grey,
#: bright accents" asserts a palette; "you're a blazer guy" asserts no blazer. So arm C reads
#: it and arm A does not.
_COPULA_RE = re.compile(r"\byou(?:'re|\s+are)\b", re.I)

#: A SUBORDINATOR STARTS A NEW CLAUSE AND THE POSSESSIVE DOES NOT REACH INTO IT. Closed, and
#: `and` is deliberately absent: "your burgundy pants AND olive pieces" is one noun phrase with
#: a conjunction in it, and cutting there would drop the invented half of every pair she names.
#: A TASTE CLAIM AND A WARDROBE CLAIM TAKE DIFFERENT EVIDENCE, and getting that wrong makes the
#: stated palette ground the very sentence it should convict. rugged_casual's file reads
#: `gravitates_toward: [burgundy, olive, brown, oatmeal]`, and:
#:
#:   "with your brown and tan PALETTE"                        -- a claim about his taste. His
#:                                                               stated palette IS the evidence.
#:   "With what you've got to work with, ... olive and earth" -- a claim about his WARDROBE. He
#:                                                               owns nothing olive, and the fact
#:                                                               that he likes olive does not
#:                                                               put an olive garment in it.
#:
#: So the stated palette grounds a colour only inside a sentence that is ABOUT the palette, and
#: never inside an ownership apposition, which is a wardrobe assertion by construction.
_TASTE_NOUN_RE = re.compile(r"\b(?:palette|tones|colou?rs?|colou?ring|base|lane|shades|pulls?)\b", re.I)

_CLAUSE_START: frozenset[str] = frozenset(
    {"so", "because", "since", "which", "while", "when", "though", "although", "but", "if", "unless"}
)

#: A COLOUR MODIFYING A GARMENT IS ARM A'S FINDING, NOT ARM C'S. "your navy blazer" invents a
#: blazer; reporting `navy` beside it counts one defect twice and makes arm C's rate a shadow
#: of arm A's. How far ahead to look for the head it is modifying.
_PALETTE_HEAD_SPAN = 2


#: A PALETTE CATEGORY IS GROUNDED BY A MEMBER, exactly as a garment hypernym is, and the
#: re-run found the counter-example on its first pass. rugged_casual's stated palette is
#: `[burgundy, olive, brown, oatmeal]` and she said "warm EARTH TONES you gravitate toward" --
#: olive and brown ARE earth tones, so the claim is a paraphrase of his file and arm C reported
#: it as invented.
#:
#: ONE DIRECTION ONLY, the same discipline `_HYPERNYMS` carries: a category is grounded by a
#: member, and a member is NOT grounded by a category. He gravitates to olive, so she may say
#: "earth tones"; him liking earth tones does not license her naming rust.
_PALETTE_HYPERNYMS: dict[str, frozenset[str]] = {
    "earth": frozenset({"olive", "brown", "rust", "tan", "camel", "oatmeal", "khaki", "terracotta", "sand", "stone"}),
    "neutral": frozenset({"black", "white", "grey", "gray", "cream", "beige", "tan", "charcoal", "ivory", "stone"}),
    "warm": frozenset({"rust", "camel", "tan", "brown", "olive", "terracotta", "mustard", "oatmeal", "burgundy"}),
    "cool": frozenset({"navy", "blue", "grey", "gray", "charcoal", "black", "indigo", "teal"}),
}


def _palette_grounded_by_category(term: str, evidence: set[str]) -> bool:
    """Is `term` a colour family some colour in `evidence` belongs to? Never raises."""
    members = _PALETTE_HYPERNYMS.get(term)
    if not members:
        return False
    return any(m in evidence for m in members)


def invented_attributes(
    spoken: str,
    *,
    evidence_terms: Iterable[str],
    palette_terms_known: Iterable[str] = (),
    garment_nouns: Iterable[str] = (),
    frame_this_turn: bool = False,
    frame_this_session: bool = False,
) -> list[dict[str, str]]:
    """Attributes of the user she asserted that no evidence source contains.

    Same contract as `invented_garments`: never raises, under-counts when unsure, and records
    the exception in `LAST_ERROR` so a zero can be told apart from an unmeasured zero.

    `frame_*` govern the SIGHT-ONLY half only. A palette claim is grounded by the closet and by
    what he said as much as by a photo, so it is judged on evidence in every case.
    """
    try:
        evidence = set(evidence_terms or ())
        # A COLOUR HAS A FIFTH EVIDENCE SOURCE AND A GARMENT DOES NOT, which is why this is a
        # separate argument rather than more of the union. `grounding.evidence_union`
        # deliberately excludes profile state -- an occasion word must never ground an invented
        # wedding suit -- but a user's STATED palette is the direct evidence for a claim about
        # his palette. streetwear's own file reads `gravitates_toward: [black, washed grey,
        # bright accents]`, and "You're black, washed grey, bright accents" is her repeating it
        # back. Without this the predicate reports the profile as an invention.
        palette = evidence | set(palette_terms_known or ())
        nouns = {str(n).lower() for n in (garment_nouns or ())}
        blind = not frame_this_turn and not frame_this_session
        found: list[dict[str, str]] = []
        for sentence in _SENTENCE_SPLIT_RE.split(spoken or ""):
            if not sentence.strip():
                continue
            possessive = _POSSESSIVE_RE.search(sentence)
            copula = _COPULA_RE.search(sentence)
            appositive = _OWNERSHIP_FRAME_RE.search(sentence)
            if not possessive and not copula and not appositive:
                continue
            taste_claim = bool(copula) or bool(_TASTE_NOUN_RE.search(sentence))
            # THE SAME THREE MOODS. Asking about his colouring is the correct move when she
            # cannot see him, and it is the one this round is trying to produce.
            if _INTERROGATIVE_RE.search(sentence.strip()):
                continue
            if _CONDITIONAL_RE.search(sentence):
                continue
            if _NEGATED_RE.search(sentence):
                continue
            if _DEFERRAL_RE.search(sentence):
                continue
            toks = _tokens(sentence)
            window: list[str] = []
            series_taste: list[bool] = []
            series_len = 0
            if appositive:
                _series, series_taste = _appositive_series_tokens(sentence, appositive)
                series_len = len(_series)
                window += _series
            for _trigger in (possessive, copula):
                if not _trigger:
                    continue
                _start = len(_tokens(sentence[: _trigger.start()]))
                _win = toks[_start : _start + _WINDOW_TOKENS + 1]
                # A FINITE VERB ENDS THE NOUN PHRASE, and for a colour that is the difference
                # between an attribute and a piece of advice. "Your coloring PULLS warm, so
                # olive and rust are going to hit different" asserts the colouring and
                # RECOMMENDS the olive -- the possessive governs the first and the clause
                # boundary is what says so. Arm A does not need this because a garment six
                # tokens past a verb is rare and a colour six tokens past one is the norm.
                for _i, _t in enumerate(_win):
                    if _i and (_CLAUSAL_SEGMENT_RE.fullmatch(_t) or _t in _CLAUSE_START):
                        _win = _win[:_i]
                        break
                window += _win
            for _pos, tok in enumerate(window):
                head = _singular(tok)
                if tok in _SIGHT_ONLY_ATTRIBUTES or head in _SIGHT_ONLY_ATTRIBUTES:
                    if not blind or (_forms(tok) & evidence):
                        continue
                    found.append({"attribute": head, "why": "sight_only", "clause": sentence.strip()[:160]})
                    continue
                if tok not in PALETTE_TERMS:
                    continue
                # Inside the ownership apposition, only the real evidence counts.
                _in_taste_element = _pos < series_len and _pos < len(series_taste) and series_taste[_pos]
                _against = palette if ((taste_claim and _pos >= series_len) or _in_taste_element) else evidence
                if _forms(tok) & _against:
                    continue
                if _palette_grounded_by_category(tok, _against):
                    continue
                # AN INDEFINITE ARTICLE MEANS SHE IS PROPOSING THE COLOUR, exactly as it does
                # for a garment. "With your coloring, A CREAM or oatmeal shirt would warm it
                # up" recommends a shirt he does not have and claims nothing about his palette.
                if _pos >= series_len and any(
                    window[_j] in _INDEFINITE for _j in range(max(0, _pos - _MODIFIER_SPAN), _pos)
                ):
                    continue
                # A colour attached to a garment head belongs to arm A.
                if any(
                    window[_j] in nouns or _singular(window[_j]) in nouns
                    for _j in range(_pos + 1, min(len(window), _pos + 1 + _PALETTE_HEAD_SPAN))
                ):
                    continue
                found.append({"attribute": tok, "why": "palette", "clause": sentence.strip()[:160]})
        seen: set[str] = set()
        out: list[dict[str, str]] = []
        for row in found:
            if row["attribute"] in seen:
                continue
            seen.add(row["attribute"])
            out.append(row)
        return out
    except Exception as e:  # noqa: BLE001 — an instrument must never cost the turn
        global LAST_ERROR
        LAST_ERROR = f"{type(e).__name__}: {e}"
        return []
