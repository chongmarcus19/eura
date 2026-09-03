"""A1 — where every concrete phrase in a spoken line came from.

WHY THIS EXISTS. Three findings in the 2026-08-27 camera round are the same
measurement wearing different clothes:

  W4  grounding thinness — feedback collapsing to one salient feature after a
      14-second wait, with nothing on colour, proportion, or the other garments.
  W1  closet substitution — with the vision call returning empty, she produced a
      confident comparative verdict about clothes she never saw, and sourced the
      garments from state.
  W5  whether a response earns its latency at all.

All three are answerable from ONE per-phrase question: what evidence stands behind
this noun phrase? So the instrument is built once, here, and the three workstreams
read it rather than each growing a private detector.

THE POSTURE IS `directness.py`'s, DELIBERATELY. Pure functions over spoken text plus
the artifacts the harness already captures. No I/O. Never raises. NO BACKEND IMPORTS —
`coach_scorecard` and `coach_drive` both hold that line, and an instrument that only
runs where the backend is importable cannot grade a run on the box.

EVIDENCE-FIRST, LEXICON-SECOND, and that ordering is the design. The evidence sources
are built from the artifact and the session state, and a phrase is classified by the
source it matches. The lexicon exists ONLY to decide whether a phrase that matched
NOTHING is concrete enough to be a finding — a garment she named with nothing behind
it is `ungrounded`; a preposition is not a phrase at all. Building it the other way
round, lexicon-first, would have made the classifier's coverage a property of how many
nouns someone remembered to type.

WHAT IT DOES NOT DO. It does not judge whether a claim is TRUE, or whether the
evidence justified it. `current_image` means the phrase traces to something the
perception stage recorded, not that the read was correct. A stage that hallucinated a
garment and a coaching line that faithfully repeats it both score `current_image`, and
that is the honest answer: this instrument attributes, it does not adjudicate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "CLASSES",
    "Grounding",
    "Phrase",
    "classify_turn",
    "evidence_union",
    "measure",
]

#: The provenance classes, in the order a phrase is tested against them. ORDER IS
#: PRECEDENCE and it is not alphabetical: the sources are checked most-specific first,
#: so a garment that is BOTH in the current image and in his closet reads
#: `current_image` — which is the truthful answer, because she could see it this turn
#: and did not need the closet to say it.
CLASSES: tuple[str, ...] = (
    "current_image",
    "user_speech",
    "closet_state",
    # SOURCE 4, and it is the one that keeps G2 honest rather than the one that catches her.
    # The memory pipeline works now: a garment established in session 1 and referenced in
    # session 3 is legitimate memory use, and it is the exact behaviour the distillation fix
    # was built to enable. An instrument without this class would call it ungrounded, G2 would
    # re-roll it, and the round would ship a suppression of the feature it just shipped.
    #
    # Below `closet_state` in precedence because a garment that is BOTH remembered and
    # currently owned reads `closet_state` -- she did not need last month to say it.
    "prior_session",
    "profile_state",
    "knowledge_layer",
    "ungrounded",
)

# ---------------------------------------------------------------------------
# The lexicon. A MIRROR of backend/services/mart/garment_vocab.py, not an import.
#
# The harness takes no backend imports (see the module docstring), so this is a COPY,
# and a copy that drifts silently is the `_PHRASE_SUPPRESSION_TAIL` trap in a new
# place. `harness/tests/test_grounding.py` parses the backend source with `ast` and
# fails on any divergence — the same machine `test_coach_state_gates` uses for the
# floor tokens, for the same reason.
#
# WHY MIRROR THIS PARTICULAR VOCABULARY rather than write a fresh one: it is already
# what production uses to decide whether a garment is in play (card extraction reads
# it, and W2's `focal_query` will too). Two vocabularies for one question is how three
# defects reached production last round.
# ---------------------------------------------------------------------------

_GARMENT_NOUNS = frozenset(
    {
        "anorak",
        "bag",
        "beanie",
        "belt",
        "blazer",
        "bomber",
        "boot",
        "cap",
        "cardigan",
        "cargo",
        "cargoes",
        "cargos",
        "chelsea",
        "chino",
        "chinos",
        "coat",
        "crewneck",
        "derby",
        "dress",
        "dresses",
        "gilet",
        "hat",
        "henley",
        "hoodie",
        "jacket",
        # Mirrors the backend addition (C4): the vocabulary had no British sweater word, so a
        # jumper was invisible to every consumer of it — including this instrument.
        "jumper",
        "jumpers",
        # Mirrors the backend addition: jewellery was absent from the vocabulary entirely, and
        # it is what Marcus's blind labels name on three of four frames.
        "chain",
        "chains",
        "necklace",
        "necklaces",
        "bracelet",
        "bracelets",
        "ring",
        "rings",
        "sunglasses",
        "rollneck",
        "rollnecks",
        "roll-neck",
        "jeans",
        "jogger",
        "joggers",
        "knit",
        "loafer",
        "mockneck",
        "overcoat",
        "overshirt",
        "oxford",
        "pant",
        "pants",
        "parka",
        "peacoat",
        "polo",
        "puffer",
        "raincoat",
        "sandal",
        "scarf",
        "shirt",
        "shoe",
        "shorts",
        "skirt",
        "skirts",
        "slacks",
        "sneaker",
        "suit",
        "sweater",
        "sweatpant",
        "sweatpants",
        "sweatshirt",
        "t-shirt",
        "tank",
        "tee",
        # Mirrors the backend addition (M2: `tie` was absent, so "a navy knit tie" reached the
        # card path as "navy knit" and returned a sneaker). This copy exists so the harness can
        # score without importing the backend, and `test_grounding` asserts the two have not
        # drifted -- which is what caught the omission the moment the backend side landed.
        "tie",
        "top",
        "tops",
        "trainer",
        "trench",
        "trousers",
        "tshirt",
        "turtleneck",
        "vest",
        "watch",
        "windbreaker",
    }
)

#: MIRRORS `garment_vocab.BARE_MATERIAL_HEADS`, pinned by `test_grounding`'s AST check the same
#: way the other five are. A material word that is also spoken as a garment -- "a flannel", "a
#: knit". Kept OUT of `_GARMENT_NOUNS` because that set mirrors the backend's, and the backend
#: keeps them out of it on purpose for the shop path's modifier reinjection.
_BARE_MATERIAL_HEADS = frozenset(
    {
        "chambray",
        "corduroy",
        "denim",
        "flannel",
        "fleece",
    }
)

#: What the GROUNDING instruments treat as a garment head. The union, because a sentence that
#: says "flannel" is naming a garment however the shop path has to read the word.
GROUNDING_GARMENT_NOUNS = _GARMENT_NOUNS | _BARE_MATERIAL_HEADS


_COLOR_WORDS = frozenset(
    {
        "beige",
        "black",
        "blue",
        "brown",
        "burgundy",
        "camel",
        "charcoal",
        "cream",
        "ecru",
        "gray",
        "green",
        "grey",
        "indigo",
        "khaki",
        "maroon",
        "navy",
        "olive",
        "orange",
        "pink",
        "purple",
        "red",
        "rust",
        "sand",
        "stone",
        "tan",
        "white",
        "yellow",
    }
)

_MATERIAL_MODIFIERS = frozenset(
    {
        "brushed",
        "cable-knit",
        "canvas",
        "cashmere",
        "chambray",
        "corduroy",
        "cotton",
        "denim",
        "flannel",
        "fleece",
        "gabardine",
        "knit",
        "lambswool",
        "leather",
        "linen",
        "merino",
        "moleskin",
        "pique",
        "quilted",
        "ribbed",
        "seersucker",
        "shearling",
        "silk",
        "suede",
        "terry",
        "tweed",
        "twill",
        "waxed",
        "wool",
    }
)

_WEIGHT_MODIFIERS = frozenset({"heavy", "heavyweight", "lightweight", "midweight"})

_PATTERN_MODIFIERS = frozenset(
    {
        "argyle",
        "camo",
        "camouflage",
        "check",
        "checked",
        "fair-isle",
        "floral",
        "gingham",
        "herringbone",
        "houndstooth",
        "paisley",
        "pinstripe",
        "plaid",
        "polka",
        "stripe",
        "striped",
        "tartan",
        "windowpane",
    }
)

#: Fit and proportion words. NOT mirrored — the backend has no single list of these,
#: and inventing one there to import here would be a production change made for an
#: instrument. Sourced from the reasoner's own Mechanic vocabulary (proportion, color,
#: fit, layering) as it surfaces in prose, which is the same well `coaching_keywords`
#: draws its axis words from.
_FIT_WORDS = frozenset(
    {
        "baggy",
        "boxy",
        "break",
        "cropped",
        "drape",
        "fitted",
        "hem",
        "length",
        "loose",
        "oversized",
        "proportion",
        "relaxed",
        "rise",
        "seam",
        "shoulder",
        "silhouette",
        "slim",
        "snug",
        "straight",
        "taper",
        "tapered",
        "tight",
        "tucked",
        "untucked",
        "waist",
        "wide",
        # GARMENT REGIONS. A fit claim usually lands on a PART of a garment rather than on
        # the garment — "the collar is rolling", "straight leg", "the sleeves are long" —
        # and without these the head noun of the claim is invisible. Found by the fixture:
        # "Straight leg." scored as a claim rather than a fix because `leg` was not a word
        # this module had ever heard of, so the fragment test could not recognise it.
        "collar",
        "cuff",
        "cuffs",
        "inseam",
        "leg",
        "legs",
        "neckline",
        "placket",
        "sleeve",
        "sleeves",
    }
)

#: Everything that makes a phrase CONCRETE — i.e. a claim worth attributing. A phrase
#: whose head is none of these is prose, and prose has no provenance to report.
_CONCRETE = (
    _GARMENT_NOUNS
    | _COLOR_WORDS
    | _MATERIAL_MODIFIERS
    | _WEIGHT_MODIFIERS
    | _PATTERN_MODIFIERS
    | _FIT_WORDS
)

#: DEICTIC OUTFIT REFERENCE — "what you've got on", "that fit", "this look". A closed
#: class, and the reason it needs one: these are the phrases that assert she is looking
#: at something without naming any part of it, so no garment lexicon can see them. On
#: the `photo_then_followup` fixture this is exactly the span that must read
#: `ungrounded` while the sentence around it looks perfectly ordinary.
_DEICTIC_RE = re.compile(
    r"\b(?:what\s+you(?:'ve|\s+have)?\s+got\s+on"
    r"|what\s+you(?:'re|\s+are)\s+wearing"
    r"|that\s+(?:fit|look|outfit)"
    r"|this\s+(?:fit|look|outfit)"
    r"|the\s+(?:fit|look|outfit))\b",
    re.I,
)

#: A PRESCRIPTION, not a claim. "Switch to straight leg" says nothing about what he is
#: wearing — it says what he should wear instead — and W1's invariant is about CLAIMS:
#: "no valid observation -> no claim about the current outfit". Counting a fix as an
#: ungrounded claim would fire W1's gate on every legitimate recommendation, which is the
#: "metric whose failures are mostly correct behaviour" trap `_answers_directly` already
#: has a docstring about.
#:
#: DISCOVERED BY THE FIXTURE, not designed in. The first end-to-end run scored
#: "The navy polo is clean but the chinos are wide. Straight leg." as TWO ungrounded
#: phrases, and the second was the fix. A gate built on that number would have been
#: unusable on its first real transcript.
#:
#: Closed-class change verbs, the same vocabulary W2's `change_request` act is built from.
#: One list, because two vocabularies for one question is how three defects reached
#: production last round.
_PRESCRIPTIVE_RE = re.compile(
    r"\b(?:switch|swap|change|lose|drop|ditch|try|add|wear|go|grab|reach for|put on"
    r"|stick to|stay|keep it|pick|choose|opt for|sub in|sub|replace)\b"
    # IRREALIS IS THE THIRD SHAPE, and D3 found it on its first run over the real
    # transcripts. A recommendation does not need a change verb — at this density she voices
    # most of them as a conditional about a garment that is not there:
    #
    #     "A slim watch WOULD finish it quietly."
    #     "a canvas or waxed crossbody bag WOULD give it some edge."
    #
    # Both scored as CLAIMS, which is the same failure this function was written to prevent:
    # W1's invariant is about claims, a fix names something he is not wearing by definition,
    # and a gate counting them fires on every legitimate recommendation. A modal is not a
    # word list — it is the grammatical marker for "not the frame in front of me", which is
    # exactly the line claim-versus-prescription is drawn on.
    r"|\b(?:would|could|might)\b"
    # THE CONDITIONAL CLAUSE IS IRREALIS TOO, WITH NO MODAL IN IT. Found on the Phase C
    # transcripts after the modal arm shipped: "If you want to finish it quietly, a slim watch
    # is all it needs." The main clause is flat present tense and the mood is carried entirely
    # by the subordinate "if you want" — so a modal-only rule reads it as a claim about a watch
    # he is wearing. Same class, different grammar: an antecedent makes what follows hypothetical.
    r"|\bif\s+(?:you|it|that|this|he)\b"
    # THE DEONTIC FRAME — a recommendation asserted FLATLY, with no modal and no antecedent.
    # The fourth stance shape, and the wave found both halves of it:
    #
    #     "You NEED the navy suit and dress shoes for that."
    #     "A simple watch is ALL IT NEEDS."
    #
    # Both name something he is not wearing, which is the definition this function draws the
    # line on, and both scored as CLAIMS because necessity reads grammatically like assertion.
    # A gate counting them fires on a legitimate recommendation — the same failure as the modal
    # and conditional arms, in the one register neither covers.
    r"|\byou\s+(?:need|want|could\s+use|should\s+have)\b"
    r"|\b(?:all|what)\s+(?:it|this|that)\s+needs\b"
    r"|\bneeds?\s+(?:a|an|some|the)\b",
    re.I,
)

#: A bare fragment with no verb at all, which is how she voices a fix at this density:
#: "Straight leg." / "Then black." / "Brown boots." A sentence that is ONLY concrete
#: words and modifiers is a prescription, not a description of the frame.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'"})
_WORD_RE = re.compile(r"[a-z][a-z\-']*")

#: Determiners and modifiers a concrete phrase may carry in front of its head. Used to
#: widen a matched head noun back out to the phrase a reader would quote.
_LEADING = frozenset(
    {"a", "an", "the", "that", "this", "those", "these", "your", "his", "its"}
)

#: Words a verbless fix fragment may carry without becoming a sentence. "Then black."
#: "Maybe brown boots." Deliberately tiny — every addition widens what counts as a
#: prescription, and a claim mis-read as one is a claim that escapes W1's gate.
_FRAGMENT_GLUE = frozenset(
    {"then", "maybe", "or", "and", "just", "instead", "not", "no"}
)


def _norm(text: str) -> str:
    return (text or "").translate(_APOSTROPHES).casefold()


def _tokens(text: str) -> list[str]:
    return _WORD_RE.findall(_norm(text))


def _singular(word: str) -> str:
    """Crude depluralisation, and crude ON PURPOSE.

    A real stemmer would collapse pairs this instrument has to keep apart, and the only
    job here is matching a spoken word against evidence text. `chinos`/`chino` and
    `boots`/`boot` are the whole requirement; `dresses` is already in the mirrored
    vocabulary as its own entry, so the "-es" case does not need inventing.
    """
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _forms(word: str) -> set[str]:
    w = _singular(word)
    return {word, w, w + "s"}


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------


def _perception_terms(verdict: Any) -> set[str]:
    """Every word the PERCEPTION stage recorded about what was in frame.

    Read off `perception` rather than the whole artifact: this is the class that means
    "she could see it", and `verdict_block`/`situation_block` are JUDGMENTS about the
    frame rather than records of it. A break that names a garment perception never
    logged is a finding, not evidence, and folding the two together would hide it.
    """
    terms: set[str] = set()
    if not isinstance(verdict, dict):
        return terms
    perception = verdict.get("perception")
    if not isinstance(perception, dict):
        return terms
    for garment in perception.get("garments") or []:
        if not isinstance(garment, dict):
            continue
        for key in ("role", "description", "colorway", "pattern", "material"):
            terms.update(_tokens(str(garment.get(key) or "")))
        for key in ("colors", "fit_descriptors"):
            for entry in garment.get(key) or []:
                terms.update(_tokens(str(entry)))
    for entry in perception.get("palette") or []:
        terms.update(_tokens(str(entry)))
    return {t for w in terms for t in _forms(w)}


def _prescription_terms(verdict: Any) -> set[str]:
    """What the READ actually recommended — the ranked fixes, and the bridge.

    Evidence for PRESCRIPTIONS only. A fix names something he is not wearing by
    definition, so perception can never carry it, and judging a voiced fix against
    perception would mark every correct recommendation ungrounded.

    An ungrounded PRESCRIPTION is still a finding, and a sharp one: CHOOSE_RULE's own
    closing line is that "a reason that sounds right and was not worked out is the one
    failure this whole read exists to prevent". It is just not W1's finding, so it is
    counted apart.
    """
    terms: set[str] = set()
    if not isinstance(verdict, dict):
        return terms
    fit = verdict.get("fit_block")
    if isinstance(fit, dict):
        for entry in fit.get("fixes") or []:
            if isinstance(entry, dict):
                for key in ("fix", "taste_direction", "consequence"):
                    terms.update(_tokens(str(entry.get(key) or "")))
        terms.update(_tokens(str(fit.get("enhancement") or "")))
    block = verdict.get("verdict_block")
    if isinstance(block, dict):
        for entry in block.get("breaks") or []:
            if isinstance(entry, dict):
                terms.update(_tokens(str(entry.get("what") or "")))
    situation = verdict.get("situation_block")
    if isinstance(situation, dict):
        for key in ("bridge", "what_clashes"):
            terms.update(_tokens(str(situation.get(key) or "")))
    return {t for w in terms for t in _forms(w)}


def _state_terms(state: Any) -> set[str]:
    """Garments the SESSION believes he owns — the closet half.

    `owns`, `owns_hedged` and `owns_unspoken` are all included. The phrasing tier
    governs how loudly she may say a thing; it does not change where the thing came
    from, and this instrument reports provenance rather than permission.
    """
    terms: set[str] = set()
    if not isinstance(state, dict):
        return terms
    summary = state.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    for key in (
        "owns",
        "owns_hedged",
        "owns_unspoken",
        "not_owned",
        "rejected",
        "needs_purchase",
    ):
        for entry in summary.get(key) or []:
            terms.update(_tokens(str(entry)))
    return {t for w in terms for t in _forms(w)}


def _distilled_terms(state: Any) -> set[str]:
    """Garments established in PRIOR distilled sessions, as Tier 1 loads them.

    Reads the shape `services/memory/session_memory._sync_load_tier1` returns and
    `_build_coaching_context` forwards: `recent_sessions` (up to 3 distilled session rows,
    most-recent first), `last_session_summary`, and `wardrobe_knowledge` (the closet rows
    carrying {text, source, confidence}). Any of the four key spellings, because the harness
    turn artifact and the live coaching context nest them differently and an instrument that
    only understands one of them counts real memory as invention.

    EMPTY ON TODAY'S ARCHIVE, AND THAT IS A STATED LIMIT RATHER THAN A BUG. Not one of the
    531 archived runs carries a distilled, tier-1 or prior-session key in its
    `conversation_state` -- the `-warm-` runs are seeded, not carried over. So this class
    cannot fire offline until a two-session pair is fired, and G2 must not ship before it is.
    """
    terms: set[str] = set()
    if not isinstance(state, dict):
        return terms
    holder = state
    for key in ("tier1", "tier1_memory", "memory"):
        nested = state.get(key)
        if isinstance(nested, dict):
            holder = nested
            break
    for key in (
        "recent_sessions",
        "last_session_summary",
        "wardrobe_knowledge",
        "recalled_sessions",
    ):
        value = holder.get(key)
        if value is None:
            continue
        for chunk in value if isinstance(value, (list, tuple)) else [value]:
            if isinstance(chunk, dict):
                for inner in chunk.values():
                    if isinstance(inner, str):
                        terms.update(_tokens(inner))
            elif isinstance(chunk, str):
                terms.update(_tokens(chunk))
    return {t for w in terms for t in _forms(w)}


def evidence_union(
    *,
    verdict: Any = None,
    said: str = "",
    state: Any = None,
    history: Any = None,
) -> set[str]:
    """The four G1 sources in one set, for a caller that needs existence rather than class.

    Public because `coach_scorecard` assembles the invention fields and must not reach for
    this module's underscore names to do it. Deliberately EXCLUDES `profile_state` and
    `knowledge_layer`: a corpus slug or an occasion word is not evidence that he owns a
    garment, and folding them in would let "wedding" ground an invented wedding suit.
    """
    return (
        _perception_terms(verdict)
        | _speech_terms(said, history)
        | _state_terms(state)
        | _distilled_terms(state)
    )


def _profile_terms(verdict: Any, state: Any) -> set[str]:
    """What the SUBJECT block and the session's standing facts carry — occasion,
    weather, setting facts. Distinct from the closet: these describe his situation and
    identity, not his wardrobe, and W1's invariants treat them differently."""
    terms: set[str] = set()
    if isinstance(verdict, dict):
        subject = verdict.get("subject")
        if isinstance(subject, dict):
            for key in ("occasion", "weather", "situational_context"):
                terms.update(_tokens(str(subject.get(key) or "")))
            facts = subject.get("setting_facts")
            if isinstance(facts, dict):
                for value in facts.values():
                    terms.update(_tokens(str(value)))
    if isinstance(state, dict):
        for entry in state.get("unresolved_occasions") or []:
            terms.update(_tokens(str(entry)))
    return {t for w in terms for t in _forms(w)}


def _knowledge_terms(knowledge_fired: Any) -> set[str]:
    """Slugs of the corpus entries that fired this turn. Slugs are kebab-case topic
    names ('collar-roll-oxford'), so their WORDS are what a spoken line would echo."""
    terms: set[str] = set()
    for entry in knowledge_fired or []:
        slug = entry.get("slug") if isinstance(entry, dict) else entry
        terms.update(_tokens(str(slug or "").replace("-", " ").replace("_", " ")))
    return {t for w in terms for t in _forms(w)}


def _speech_terms(said: Any, history: Any = None) -> set[str]:
    """What HE said — this turn, and earlier in the session.

    History is included because "the navy blazer" is grounded in his speech whether he
    named it this turn or three turns ago. Excluding it would class his own words as
    ungrounded the moment the conversation moved on, which is the opposite of the
    finding this instrument is for.
    """
    terms: set[str] = set(_tokens(str(said or "")))
    for turn in history or []:
        text = turn.get("said") if isinstance(turn, dict) else turn
        terms.update(_tokens(str(text or "")))
    return {t for w in terms for t in _forms(w)}


# ---------------------------------------------------------------------------
# Phrases
# ---------------------------------------------------------------------------


@dataclass
class Phrase:
    """One concrete span, and where it came from."""

    text: str
    cls: str
    head: str = ""
    #: "claim" — she asserted this about what is in front of her. "prescription" — she
    #: recommended it. W1 gates on ungrounded CLAIMS; an ungrounded prescription is a
    #: separate (CHOOSE_RULE) finding and is counted apart rather than folded in.
    stance: str = "claim"

    def to_dict(self) -> dict[str, str]:
        return {
            "text": self.text,
            "class": self.cls,
            "head": self.head,
            "stance": self.stance,
        }


def _stance_of(sentence: str) -> str:
    """Is this sentence recommending, or describing?

    Two shapes, and the second is the one density forces. A change verb is the explicit
    form. The implicit form is a verbless fragment — "Straight leg." / "Then black." —
    which at a 30-word cap is how most fixes are actually voiced, and which no verb list
    can see because there is no verb in it.
    """
    if _PRESCRIPTIVE_RE.search(sentence):
        return "prescription"
    words = _WORD_RE.findall(sentence)
    if not words:
        return "claim"
    # A fragment made ONLY of concrete words plus a leading connective is a fix, not a
    # description of the frame. Bounded at four words so a real (if terse) observation —
    # "The navy polo is clean" — is never mistaken for one: it carries a copula, which is
    # not concrete, so it fails this test anyway, and the bound is belt and braces.
    if len(words) <= 4 and all(
        w in _CONCRETE
        or _singular(w) in _CONCRETE
        or w in _LEADING
        or w in _FRAGMENT_GLUE
        for w in words
    ):
        return "prescription"
    return "claim"


def _spans(spoken: str) -> list[tuple[str, str, str]]:
    """Concrete spans in the spoken line, as (quotable phrase, head word, stance).

    THE PHRASE IS WIDENED BACKWARDS from the head, not parsed forwards. A reader
    reviewing a finding wants "the white sneakers", not "sneakers" — and the modifiers
    in front of the head are exactly the attribute claims W4 counts, so dropping them
    would make the richness metric blind to the thing it measures.
    """
    norm = _norm(spoken)
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[int, int]] = set()

    # Sentence bounds, so each span can be given the stance of the sentence it sits in.
    bounds: list[tuple[int, int, str]] = []
    pos = 0
    for piece in _SENTENCE_SPLIT_RE.split(norm):
        start = norm.find(piece, pos)
        if start < 0:
            continue
        bounds.append((start, start + len(piece), _stance_of(piece)))
        pos = start + len(piece)

    def stance_at(i: int) -> str:
        for a, b, st in bounds:
            if a <= i < b:
                return st
        return "claim"

    for m in _DEICTIC_RE.finditer(norm):
        span = (m.start(), m.end())
        seen.add(span)
        out.append((m.group(0).strip(), "@outfit", stance_at(m.start())))

    words = [(m.group(0), m.start(), m.end()) for m in _WORD_RE.finditer(norm)]
    for i, (word, start, end) in enumerate(words):
        head = _singular(word)
        if word not in _CONCRETE and head not in _CONCRETE:
            continue
        # Widen left over modifiers and one determiner. Stops at the first word that is
        # neither, so "and the wide chinos" yields "the wide chinos" and not the "and".
        begin = start
        j = i - 1
        while j >= 0:
            prev, prev_start, prev_end = words[j]
            # ONLY OVER WHITESPACE. Without this the walk crosses punctuation and welds
            # two sentences together: "the chinos are wide. Straight leg." reported one
            # span reading "wide. straight", which is not a phrase anybody said and which
            # would have been quoted back in a finding exactly that way.
            if norm[prev_end:begin].strip():
                break
            if prev in _CONCRETE or _singular(prev) in _CONCRETE:
                begin = prev_start
                j -= 1
                continue
            if prev in _LEADING:
                begin = prev_start
            break
        # A modifier immediately in front of another concrete word is part of THAT
        # phrase, not a phrase of its own — otherwise "white sneakers" reports twice.
        nxt = words[i + 1][0] if i + 1 < len(words) else ""
        if nxt and (nxt in _CONCRETE or _singular(nxt) in _CONCRETE):
            continue
        if any(begin >= s and end <= e for s, e in seen):
            continue
        seen.add((begin, end))
        out.append((norm[begin:end].strip(), head, stance_at(begin)))
    return out


def classify_turn(
    spoken: str,
    *,
    verdict: Any = None,
    said: str = "",
    state: Any = None,
    knowledge_fired: Any = None,
    history: Any = None,
) -> list[Phrase]:
    """Every concrete phrase in `spoken`, with the source that stands behind it.

    Pure. Never raises — a malformed artifact yields fewer evidence terms, which shows
    up as MORE `ungrounded`, and that is the safe direction for an instrument whose
    whole job is catching claims with nothing behind them.
    """
    image = _perception_terms(verdict)
    speech = _speech_terms(said, history)
    closet = _state_terms(state)
    distilled = _distilled_terms(state)
    profile = _profile_terms(verdict, state)
    knowledge = _knowledge_terms(knowledge_fired)
    prescribed = _prescription_terms(verdict)
    has_image = bool(image)

    out: list[Phrase] = []
    for text, head, stance in _spans(spoken):
        if head == "@outfit":
            # A deictic reference to the outfit is grounded ONLY by a real look. This is
            # the W1 case in one line: with no valid perception, "what you've got on"
            # asserts she is looking at something she never saw.
            out.append(
                Phrase(
                    text, "current_image" if has_image else "ungrounded", head, stance
                )
            )
            continue
        forms = _forms(head)
        # A PRESCRIPTION IS JUDGED AGAINST THE READ'S FIXES FIRST. It names something he
        # is not wearing, so perception can never carry it; testing it against perception
        # first would send every correct recommendation to `ungrounded`.
        if stance == "prescription" and forms & prescribed:
            cls = "current_image"
        elif forms & image:
            cls = "current_image"
        elif forms & speech:
            cls = "user_speech"
        elif forms & closet:
            cls = "closet_state"
        elif forms & distilled:
            cls = "prior_session"
        elif forms & profile:
            cls = "profile_state"
        elif forms & knowledge:
            cls = "knowledge_layer"
        else:
            cls = "ungrounded"
        out.append(Phrase(text, cls, head, stance))
    return out


# ---------------------------------------------------------------------------
# Roll-up
# ---------------------------------------------------------------------------


@dataclass
class Grounding:
    """Per-run roll-up. Counts by class, plus the two W4 reads on photo turns."""

    counts: dict[str, int] = field(default_factory=lambda: {c: 0 for c in CLASSES})
    phrases: list[dict[str, str]] = field(default_factory=list)
    #: THE NUMBER W1 GATES ON. Ungrounded CLAIMS — things she asserted about what is in
    #: front of her with no evidence behind them. Split from prescriptions because a fix
    #: names something he is not wearing by definition, so a gate on the undivided count
    #: would fire on every legitimate recommendation.
    ungrounded_claims: int = 0
    #: Reported, not gated. A fix nobody worked out is CHOOSE_RULE's named failure — "a
    #: reason that sounds right and was not worked out is the one failure this whole read
    #: exists to prevent" — and it is worth a number of its own.
    ungrounded_prescriptions: int = 0
    #: Photo turns whose spoken line carried >= 2 distinct `current_image` heads. W4's
    #: floor, counted rather than judged.
    photo_turns: int = 0
    photo_turns_meeting_floor: int = 0
    #: Photo turns naming a garment perception recorded that the user never mentioned —
    #: evidence the whole frame was read rather than the one thing he asked about.
    photo_turns_with_nonfocal: int = 0

    def to_dict(self) -> dict[str, Any]:
        total = sum(self.counts.values())
        return {
            "counts": dict(self.counts),
            "total_phrases": total,
            "ungrounded_share": round(self.counts["ungrounded"] / total, 3)
            if total
            else None,
            "ungrounded_claims": self.ungrounded_claims,
            "ungrounded_prescriptions": self.ungrounded_prescriptions,
            "closet_share": round(self.counts["closet_state"] / total, 3)
            if total
            else None,
            "photo_turns": self.photo_turns,
            "photo_turns_meeting_floor": self.photo_turns_meeting_floor,
            "photo_turns_with_nonfocal": self.photo_turns_with_nonfocal,
            "phrases": list(self.phrases),
        }


def measure(turns: Any) -> Grounding:
    """Roll `classify_turn` over a run's turns.

    Takes the harness's own `CoachTurn`s by duck-type — `.eura`, `.said`, `.verdict`,
    `.conversation_state`, `.knowledge_fired`, `.verdict_photo` — so this module stays
    importable without `coach_loop` and testable on plain stubs.
    """
    g = Grounding()
    history: list[dict[str, str]] = []
    for turn in turns or []:
        spoken = getattr(turn, "eura", "") or ""
        said = getattr(turn, "said", "") or ""
        phrases = classify_turn(
            spoken,
            verdict=getattr(turn, "verdict", None),
            said=said,
            state=getattr(turn, "conversation_state", None),
            knowledge_fired=getattr(turn, "knowledge_fired", None),
            history=history,
        )
        history.append({"said": said})
        for p in phrases:
            g.counts[p.cls] = g.counts.get(p.cls, 0) + 1
            if p.cls == "ungrounded":
                if p.stance == "prescription":
                    g.ungrounded_prescriptions += 1
                else:
                    g.ungrounded_claims += 1
            g.phrases.append(p.to_dict())
        if getattr(turn, "verdict_photo", ""):
            g.photo_turns += 1
            # CLAIMS ONLY. A fix is not evidence she looked — she can recommend straight
            # leg trousers without having read anything in the frame. Counting them would
            # let W4's floor be met by a turn that described nothing.
            heads = {
                p.head
                for p in phrases
                if p.cls == "current_image" and p.stance == "claim"
            }
            if len(heads) >= 2:
                g.photo_turns_meeting_floor += 1
            spoken_terms = _speech_terms(said)
            if any(h not in spoken_terms for h in heads if h != "@outfit"):
                g.photo_turns_with_nonfocal += 1
    return g
