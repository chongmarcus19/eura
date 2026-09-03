"""O2 — the turn that argues with itself inside one sentence.

TWO SHAPES, and the wave produced one of each.

  THE GARMENT SHAPE. `floor`/streetwear: "Yeah. Stick with the black cargos though, not jeans."
  A garment put into the outfit and taken out of it in the same breath. Variance on a borderline
  aesthetic call is tolerable; a self-contradiction inside one sentence never is.

  THE COMPLETENESS SHAPE. `directness`/old_money: "Nothing... Everything you need is already
  there. Black shoes are the one gap." Nothing to buy AND a gap named in the same turn. This is
  not a floor-occasion defect and it is why O2's scope is ALL turns rather than floor ones --
  the cross-run consistency requirement is what stays scoped to floors.

WHY IT MOVED HERE. The garment half lived in `harness/coach_scorecard`, which already imported
`controller.item_state` to do it, so it was never harness-pure. O2 needs the identical predicate
on the live path -- one trigger on the shared re-roll arm -- and a second copy is the
`garment_vocab` drift the AST test exists to prevent. `coach_scorecard` now imports from here.

NEVER RAISES, and it under-fires. A missed contradiction leaves today's behaviour; a false one
re-rolls a turn that was doing the right thing, and the false positive this module already
carries a guard for was HER BEST TURN ON THE PACK.
"""

from __future__ import annotations

import re

__all__ = [
    "LAST_ERROR",
    "affirmation_reversal",
    "completeness_contradiction",
    "contradictory_garments",
    "contradictions",
]

#: See `invention.LAST_ERROR`. A swallowed crash returns [], and [] reads exactly like "she did
#: not contradict herself".
LAST_ERROR: str | None = None

_SAME_TURN_REMOVAL_RE = re.compile(
    r"\b(?:lose|drop|ditch|skip|swap out|leave (?:it |the |that )?(?:off|out|behind)"
    r"|take off|without the|swap the)\b",
    re.I,
)

#: SHE SAID TO KEEP IT. A garment the turn explicitly retains is not one she removed, however
#: many removal verbs sit in the same sentence.
#:
#: THE FALSE POSITIVE THIS CLOSES, from the W1 wave, `floor`/streetwear T5:
#:
#:   "Dark jeans, plain dark top, bomber swapped for something quieter if you've got it.
#:    If not, keep the bomber but wear it closed and skip the beanie."
#:
#: A CONDITIONAL, and she is doing the right thing: swap if he has one, otherwise keep it and
#: lose the beanie. The removal verb is `skip` and its object is the BEANIE -- but the check was
#: sentence-scoped, so it dragged every garment in that sentence, bomber included, into the
#: removed set, and the instrument reported her best turn on the pack as a contradiction.
#: `wear` IS NOT IN THIS LIST AND THE INHERITED VERSION HAD IT. With `wear` present the guard
#: exempted any garment she told him to put on, which is one half of every garment-shaped
#: contradiction there is: "Wear the denim jacket. Actually lose the denim jacket" scored clean.
#: The false positive the guard exists for is untouched by the removal -- "KEEP the bomber but
#: wear it closed and skip the beanie" matches on `keep`.
_KEEP_THE_GARMENT_RE = re.compile(
    r"\b(?:keep|keeping|stick\s+with|stay\s+with|leave|hold\s+onto|hang\s+onto)\s+"
    r"(?:the|your|it|that|those|them)?\s*([\w'-]+(?:\s+[\w'-]+){0,2})",
    re.I,
)

#: THE THIRD SHAPE, and the wave's own instance. `floor`/streetwear, asked whether dark jeans
#: work for a funeral:
#:
#:   "Yeah. Stick with the black cargos though, not jeans."
#:
#: She says yes and then says no, about the same garment, two words apart. Neither the garment
#: shape nor the completeness shape sees it: nothing is removed and nothing is called complete.
#: The contradiction is between the AFFIRMATION and the negation that follows it.
_BARE_AFFIRMATION_RE = re.compile(
    r"^\s*(?:yeah|yes|yep|sure|absolutely|definitely|for sure|totally|100%)\b[.,!]?",
    re.I,
)

#: "not jeans", "no, not the jeans", "rather than jeans".
_NEGATES_RE = re.compile(
    r"\b(?:not|no|rather\s+than|instead\s+of|steer\s+clear\s+of|avoid)\s+"
    r"(?:the\s+|your\s+|a\s+|any\s+)?([\w'-]+(?:\s+[\w'-]+){0,2})",
    re.I,
)

#: "Nothing to change", "you're set", "everything you need is already there".
_NOTHING_NEEDED_RE = re.compile(
    r"\b(?:nothing\s+(?:to\s+(?:change|add|fix|buy)|needs?\s+(?:changing|to\s+change))"
    r"|nothing\s+i'?d\s+change"
    r"|everything\s+you\s+need\s+is\s+(?:already\s+)?there"
    r"|you'?re\s+(?:all\s+)?set|you'?ve\s+got\s+everything"
    r"|don'?t\s+(?:need|buy)\s+anything"
    r"|no\s+(?:changes|gaps))\b",
    re.I,
)

#: ...and then she names one. "Black shoes are the ONE GAP."
_NAMES_A_GAP_RE = re.compile(
    r"\b(?:is|are)\s+the\s+(?:one\s+)?(?:gap|missing\s+piece|weak\s+spot|exception)\b"
    r"|\b(?:the\s+)?(?:one\s+)?(?:gap|thing\s+missing|missing\s+piece)\s+(?:is|would\s+be)\b"
    r"|\bexcept\s+(?:for\s+)?the\b"
    r"|\byou'?(?:d|ll)\s+(?:need|want)\s+(?:to\s+(?:get|buy|pick\s+up)\s+)?(?:a|an|some|the)\b"
    r"|\bthe\s+only\s+thing\s+(?:you\s+)?(?:need|are\s+missing|is\s+missing)\b",
    re.I,
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _phrases(text: str) -> set[str]:
    """Garment phrases, via the SAME extractor the item state uses. Imported inside the call so
    a missing backend degrades to no finding rather than an import error at module load."""
    try:
        from controller.item_state import extract_item_phrases

        return {phrase for phrase, _pos in extract_item_phrases(text or "")}
    except Exception:  # noqa: BLE001
        return set()


def _kept(spoken: str) -> set[str]:
    out: set[str] = set()
    for m in _KEEP_THE_GARMENT_RE.finditer(spoken or ""):
        out |= _phrases(m.group(0))
    return out


def contradictory_garments(spoken: str) -> list[str]:
    """Garments this turn both puts IN the outfit and takes OUT of it."""
    global LAST_ERROR
    try:
        if not spoken or not _SAME_TURN_REMOVAL_RE.search(spoken):
            return []
        kept: set[str] = set()
        removed: set[str] = set()
        for sentence in _SENTENCE_SPLIT_RE.split(spoken):
            names = _phrases(sentence)
            (removed if _SAME_TURN_REMOVAL_RE.search(sentence) else kept).update(names)
        return sorted((kept & removed) - _kept(spoken))
    except Exception as e:  # noqa: BLE001
        LAST_ERROR = f"{type(e).__name__}: {e}"
        return []


def completeness_contradiction(spoken: str) -> list[str]:
    """She says nothing is needed and names something needed, in the same turn.

    NOT SENTENCE-SCOPED, unlike the garment shape, and the wave's instance is why: "Nothing...
    Everything you need is already there. Black shoes are the one gap." spans three sentences.
    The contradiction is the TURN's, and a user hears the turn.
    """
    global LAST_ERROR
    try:
        if not spoken:
            return []
        closes = _NOTHING_NEEDED_RE.search(spoken)
        gap = _NAMES_A_GAP_RE.search(spoken)
        if closes and gap:
            return [f"{closes.group(0).strip()} / {gap.group(0).strip()}"]
        return []
    except Exception as e:  # noqa: BLE001
        LAST_ERROR = f"{type(e).__name__}: {e}"
        return []


def affirmation_reversal(spoken: str, said: str = "") -> list[str]:
    """She opens with yes and then negates the thing she was asked about.

    `said` is his question, and it is what makes this safe: a bare "Yeah" followed by "not
    jeans" is only a reversal if JEANS is what he asked about. Without that check, "Yeah. Not a
    fan of the beanie though" reads as a reversal of a question about the beanie that was never
    asked, and she is allowed to volunteer an opinion.

    INERT WITHOUT HIS TURN, for that reason.
    """
    global LAST_ERROR
    try:
        if not spoken or not said or not _BARE_AFFIRMATION_RE.match(spoken):
            return []
        # MATCHED ON THE HEAD NOUN, NOT THE WHOLE PHRASE. He asks about "dark jeans" and she
        # negates "jeans"; the modifier is his and she is not obliged to repeat it. Exact-phrase
        # equality found nothing on the wave's own instance, which is the only instance there is.
        asked = {p.split()[-1] for p in _phrases(said) if p}
        if not asked:
            return []
        out = []
        for m in _NEGATES_RE.finditer(spoken):
            for phrase in _phrases(m.group(0)):
                head = phrase.split()[-1] if phrase else ""
                if head and head in asked:
                    out.append(f"affirmed then negated: {phrase}")
        return sorted(set(out))
    except Exception as e:  # noqa: BLE001
        LAST_ERROR = f"{type(e).__name__}: {e}"
        return []


def contradictions(spoken: str, said: str = "") -> list[str]:
    """All three shapes, for a caller that wants one trigger. Order is stable, not ranked."""
    return (
        [f"garment: {g}" for g in contradictory_garments(spoken)]
        + [f"completeness: {c}" for c in completeness_contradiction(spoken)]
        + [f"reversal: {r}" for r in affirmation_reversal(spoken, said)]
    )
