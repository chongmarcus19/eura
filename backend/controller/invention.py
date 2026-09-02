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
from collections.abc import Iterable
from typing import Any

__all__ = [
    "PROVENANCE_CLAIMS",
    "invented_garments",
    "invented_provenance",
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
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

_WORD_RE = re.compile(r"[a-z][a-z\-']*")
_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'"})

#: Words that may sit between the possessive and the garment and still leave it a possessive
#: phrase: "your OLD NAVY trousers". Anything else ends the window.
_WINDOW_TOKENS = 6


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
) -> list[dict[str, str]]:
    """Garments she asserted as his, or as settled, that no evidence source contains.

    `evidence_terms` is the UNION of all four sources -- closet state, this turn's vision
    read, garments the user named earlier in the session, and garments established in prior
    distilled sessions -- already flattened by `normalize_terms`. The union is the caller's
    to assemble, because the harness reads it off a run artifact and production reads it off
    live state, and there is no shape both of those share.

    Returns one row per invention: the garment head, the clause it appeared in, and which
    predicate fired. Empty list is the healthy answer.
    """
    try:
        evidence = set(evidence_terms or ())
        nouns = {str(n).lower() for n in (garment_nouns or ())}
        if not nouns:
            return []
        found: list[dict[str, str]] = []
        carry = 0
        for sentence in _SENTENCE_SPLIT_RE.split(spoken or ""):
            if not sentence.strip():
                continue
            possessive = _POSSESSIVE_RE.search(sentence)
            established = _ESTABLISHED_RE.search(sentence)
            inherited = carry > 0
            carry = _ESTABLISHED_CARRY if established else max(0, carry - 1)
            if not possessive and not established and not inherited:
                continue
            why = "possessive" if possessive else "established"
            toks = _tokens(sentence)
            # A possessive governs the garments AFTER it; an establishment frame governs its
            # whole sentence AND the next one, because "Locked. Navy trousers, brown leather
            # loafers." is how a lock is actually spoken and the frame never shares a sentence
            # with the garments it commits.
            if possessive:
                start = len(_tokens(sentence[: possessive.start()]))
                window = toks[start : start + _WINDOW_TOKENS + 1]
            else:
                window = toks
            for tok in window:
                if tok not in nouns and _singular(tok) not in nouns:
                    continue
                if _forms(tok) & evidence:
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
    except Exception:  # noqa: BLE001 — an instrument must never cost the turn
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


def invented_provenance(
    spoken: str,
    *,
    frame_this_turn: bool,
    frame_this_session: bool = False,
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
        return [
            {"claim": m.group(0), "clause": (spoken or "")[max(0, m.start() - 60) : m.end() + 60].strip()}
            for m in _PROVENANCE_RE.finditer(spoken or "")
        ]
    except Exception:  # noqa: BLE001
        return []
