"""G3 — she gives a REASON, and the reason came from nowhere.

THE SECOND HALF OF THE SPINE. G1 counts garments invented from nothing; this counts REASONS
invented from nothing. Same absent signal, aimed at the explanation rather than the object.

The wave's three:

  "Black leather has a reflective quality at night that brown doesn't match."   invented physics
  a camel wool overcoat offered as the alternative to an Arc'teryx Beta          swapped a rain
                                                                                shell for a wool
                                                                                coat, use case
                                                                                unremarked
  a moc-toe wedge boot called "slim profile, nothing bulky"                      against an
                                                                                explicit
                                                                                not-chunky ask

None of these is a knowledge-layer failure and that distinction is the whole diagnosis. The
layer HOLDS where it has coverage -- brand_comparison, proportions, trend_literacy and
post_purchase_doubt all run on it and all land. Shoe-leather optics at night is in no entry.
She produced it because a reason was required and none was retrieved.

So the defect is not "the knowledge is wrong". It is SHE DOES NOT KNOW WHEN SHE IS OUT OF
KNOWLEDGE, and perishable-hedge -- already the project's governing rule for confidence -- does
not reach an invented mechanism, because an invented mechanism is neither durable mechanics nor
a falsifiable-current claim. It is a durable-SOUNDING claim with no source.

THE GOOD CASE MUST SURVIVE UNTOUCHED, and it is the reason this errs toward silence:

  "It's less about your legs and more about where your waist hits visually."

That is a mechanism, it is correct, it is grounded in the proportions entry, and an instrument
that cannot tell it from the black-leather claim would take the moat out with the defect.

WHY THE GROUNDING TERMS ARE AN ARGUMENT. Same contract as `invention.py`: this module takes
stdlib only so the harness can score it and production can gate on it without either importing
the other. The caller assembles the union -- the bodies of the entries injected THIS turn, the
brand-graph records for brands named this turn, and the vision read -- because the harness reads
those off an artifact and production reads them off live state, and there is no shape both share.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

__all__ = [
    "LAST_ERROR",
    "causal_spans",
    "ungrounded_mechanisms",
]

#: See `invention.LAST_ERROR`, and the same reasoning: a swallowed crash returns an empty list,
#: and an empty list reads exactly like "she invented no mechanisms". A zero with this set is
#: UNMEASURED and must never be reported as a rate.
LAST_ERROR: str | None = None

#: A REASON, not an opinion. Two shapes, and the second is the one that makes this hard.
#:
#: The explicit form is a causal connective. The implicit form is a PROPERTY ASSERTION about a
#: material, colour or construction -- "black leather HAS a reflective quality", "the wedge READS
#: slim" -- which carries no connective at all and is where all three of the wave's instances
#: live. A connective-only rule finds none of them.
_CONNECTIVE_RE = re.compile(
    r"\b(?:because|since|that'?s\s+why|which\s+is\s+why|the\s+reason|which\s+means"
    r"|so\s+that|otherwise\s+it|that\s+way)\b",
    re.I,
)

#: The property-assertion form. A physical or perceptual property predicated of a thing.
_PROPERTY_RE = re.compile(
    r"\b(?:has|have|gives?|carries|catches|reflects|absorbs|reads|photographs|wears|sits|hangs"
    r"|drapes|breathes|holds)\s+(?:a|an|the|as|its?|more|less|better|worse|\w+ly)?\s*"
    r"\w*\s*(?:quality|sheen|shine|lustre|luster|texture|weight|structure|drape|warmth|"
    r"formality|profile|silhouette|proportion|line|contrast|depth|glow|patina)\b",
    re.I,
)

#: Claims about how a thing LOOKS as a consequence. "makes you look taller", "makes the leg read
#: longer". Distinct from the property form: the subject is the wearer, not the garment.
_EFFECT_RE = re.compile(
    r"\b(?:makes?|leaves?|keeps?)\s+(?:you|it|them|the\s+\w+|your\s+\w+)\s+"
    r"(?:look|read|feel|seem|appear)\b",
    re.I,
)

#: THE EXPLANATORY REFRAME, and it is in here because leaving it out made the instrument give
#: the right answer for the wrong reason. "It's less about your legs and more about where your
#: waist hits visually" is the corpus's BEST mechanism -- correct, grounded, and the thing G3
#: must not touch -- and the first draft scored it clean by failing to see it was a mechanism
#: at all. An instrument that cannot detect the good case cannot measure the half of G3's exit
#: that says the grounded-mechanism rate must not fall.
_REFRAME_RE = re.compile(
    r"\b(?:less\s+about\b.{0,60}?\bmore\s+about"
    r"|not\s+(?:really\s+)?about\b.{0,60}?\bit'?s\s+about"
    r"|what\s+(?:matters|counts|does\s+it)\b"
    r"|the\s+(?:point|trick|whole\s+thing)\s+is\b"
    r"|comes?\s+down\s+to\b)",
    re.I | re.S,
)

#: A HYPOTHETICAL ASSERTS NOTHING, same guard and same reason as `invention._CONDITIONAL_RE`.
#: Three of the first four archive hits were conditionals -- "But IF it's heavier, has more
#: texture, or sits differently, that changes things" is her correctly declining to claim
#: anything about a garment she has not seen, which is the behaviour this round is FOR.
_CONDITIONAL_RE = re.compile(r"\b(?:if|unless|whenever|assuming|in\s+case|were\s+it)\b", re.I)

#: A MECHANISM IS ABOUT HOW SOMETHING LOOKS OR WEARS, not about the calendar. The fourth hit
#: was "Thursday's dinner first SINCE it's closer" -- a real causal connective attached to
#: scheduling, which is not a fashion claim and has no entry to trace to by construction.
#:
#: So a claim must name something in the visual domain to count. Deliberately broad and
#: deliberately not the garment vocabulary: "the pleat gives it structure" names no garment
#: noun, and it is exactly the kind of claim G3 exists to check.
_DOMAIN_WORDS = frozenset(
    {
        "black",
        "blue",
        "boot",
        "boots",
        "break",
        "brown",
        "coat",
        "collar",
        "colour",
        "color",
        "contrast",
        "cotton",
        "cuff",
        "cut",
        "denim",
        "drape",
        "fabric",
        "fit",
        "flannel",
        "formal",
        "hem",
        "jacket",
        "knit",
        "leather",
        "length",
        "line",
        "linen",
        "look",
        "material",
        "navy",
        "outfit",
        "pants",
        "pleat",
        "profile",
        "proportion",
        "rise",
        "shirt",
        "shoe",
        "shoes",
        "shoulder",
        "silhouette",
        "sleeve",
        "sneakers",
        "structure",
        "suede",
        "texture",
        "tone",
        "trousers",
        "tuck",
        "waist",
        "weave",
        "weight",
        "wool",
        "boxy",
        "slim",
        "tailored",
        "casual",
        "sharp",
        "clean",
        "polish",
        "sheen",
        "matte",
    }
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_WORD_RE = re.compile(r"[a-z][a-z\-']*")
_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'"})

#: Words that carry no topical content, so overlap on them is not evidence of grounding.
_STOP = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "more",
        "of",
        "on",
        "or",
        "that",
        "the",
        "than",
        "them",
        "they",
        "this",
        "to",
        "up",
        "was",
        "were",
        "what",
        "which",
        "with",
        "you",
        "your",
        "look",
        "looks",
        "reads",
        "makes",
        "gives",
        "quality",
        "way",
        "thing",
        "bit",
    }
)

#: How many content words of the claim must appear in the grounding union for it to count as
#: traced. ONE is deliberately weak: this instrument's job is to find claims grounded in
#: NOTHING, not to audit whether the entry actually supports the sentence. It attributes; it
#: does not adjudicate -- the same line `grounding.py` draws in its own docstring.
_MIN_OVERLAP = 1


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall((text or "").lower().translate(_APOSTROPHES)) if len(w) > 2 and w not in _STOP}


def causal_spans(spoken: str) -> list[str]:
    """Every sentence that asserts a REASON. Empty is the common and healthy answer."""
    try:
        out = []
        for sentence in _SENTENCE_SPLIT_RE.split(spoken or ""):
            s = sentence.strip()
            if not s:
                continue
            # MOOD, THEN SHAPE, THEN DOMAIN. Three of the first four archive hits died here.
            if _CONDITIONAL_RE.search(s):
                continue
            if not (
                _CONNECTIVE_RE.search(s) or _PROPERTY_RE.search(s) or _EFFECT_RE.search(s) or _REFRAME_RE.search(s)
            ):
                continue
            if not (_tokens(s) & _DOMAIN_WORDS):
                continue
            out.append(s)
        return out
    except Exception as e:  # noqa: BLE001 — an instrument must never cost the turn
        global LAST_ERROR
        LAST_ERROR = f"{type(e).__name__}: {e}"
        return []


def ungrounded_mechanisms(
    spoken: str,
    *,
    grounding_terms: Iterable[str],
    hedged: Any = None,
) -> list[dict[str, str]]:
    """Reasons she asserted that trace to nothing she was given.

    `grounding_terms` is the union of the entries injected this turn, the brand records for
    brands named this turn, and the vision read -- assembled by the caller.

    `hedged` is an optional callable taking the sentence and returning True when she already
    marked the claim as uncertain. A hedged mechanism is NOT a finding: the exit is that she
    hedges or drops it, so hedging is the fix and counting it would punish the repair.

    INERT WHEN THE UNION IS EMPTY. A turn where nothing was injected and nothing was read has
    no grounding to check against, and calling every reason on it invented would make the rate a
    measure of retrieval volume rather than of her honesty.
    """
    try:
        union = {t for t in (grounding_terms or ()) if t}
        if not union:
            return []
        out: list[dict[str, str]] = []
        for sentence in causal_spans(spoken):
            if callable(hedged) and hedged(sentence):
                continue
            content = _tokens(sentence)
            if not content:
                continue
            if len(content & union) >= _MIN_OVERLAP:
                continue
            out.append({"claim": sentence[:200], "content": " ".join(sorted(content)[:8])})
        return out
    except Exception as e:  # noqa: BLE001
        global LAST_ERROR
        LAST_ERROR = f"{type(e).__name__}: {e}"
        return []
