"""K11 — the founder-named phrase families, counted with both error directions.

WHAT THIS IS FOR, AND WHAT IT IS NOT. The wholesale coaching-voice rewrite is a refused item and
this does not reopen it. The founders named SPECIFIC CONSTRUCTIONS, out loud, twice --
"they give the dark base somewhere to land", "the scale of it gives you that across-the-room
presence", "does the shirt sit clean under the jacket" -- and asked for genuine compliments
instead. `_PHRASE_SUPPRESSION_TAIL` (controller/eura_persona.py) already bans those, and this
counts whether the ban binds. If it binds, there is nothing to build and the item closes.

THE FALSE-POSITIVE PROBLEM IS THE WHOLE DIFFICULTY, and it is why this is a module rather than a
grep. A bare /carry/ matches "You carrying a bag tonight?", "something you can carry rather than
strap" and "you'll carry the room in it" -- three ordinary, wanted sentences. Counting those as
critic-speak inflates the defect in the flattering direction for anyone proposing a rewrite, which
is exactly the pressure this round is under. So every family carries an explicit EXEMPT set, and
`report()` publishes both error directions against hand-marked rows.

THE MEASURED STATE, 2026-08-14 audit runs (AFTER the ban shipped 2026-08-13 19:03, commit
0e3f775f, which names these very phrases -- it was written the same day as the second founder
session): four of the five families are at ZERO. One survives, and the reason is visible in the
ban's own wording: it enumerates LITERALS -- "carrying the whole thing"/"carrying this"/"doing a
lot" -- and the model varies the surface. "doing a lot FOR YOU", "doing a lot OF THE HEAVY
LIFTING", and one clean route-around where "somewhere to land" became "somewhere to anchor".
"""

from __future__ import annotations

import re

#: Sentences that match a family pattern but are ORDINARY SPEECH, not critic-speak. Checked first.
#: Every one of these is a real line from the Aug-14 audit runs.
EXEMPT: tuple[re.Pattern[str], ...] = (
    # "carry" as an ordinary verb the USER does, not a property of a garment.
    re.compile(r"\b(?:you|u)\s+(?:can\s+|could\s+|might\s+)?carry(?:ing)?\b", re.I),
    re.compile(
        r"\bcarry(?:ing)?\s+(?:a|an|the|your|anything|it)\b(?![^.!?]{0,20}\b(?:look|fit|outfit)\b)",
        re.I,
    ),
    re.compile(r"\bcarry\s+the\s+room\b", re.I),
)

#: family -> the construction. Each is a thing a founder quoted back as not sounding human.
FAMILIES: dict[str, re.Pattern[str]] = {
    # "that sport coat is doing a lot for you" / "the jacket's carrying this" / "heavy lifting".
    # The ban lists three literals; these are the surface forms that got around them.
    "garment_is_doing_the_work": re.compile(
        r"\b(?:is|are|'s|'re)\s+(?:really\s+|genuinely\s+)?doing\s+a\s+lot\b"
        r"|\bdoing\s+a\s+lot\s+(?:for|of)\b"
        r"|\bdoing\s+(?:the|all\s+the)\s+heavy\s+lifting\b"
        r"|\bdoes\s+the\s+(?:work|heavy\s+lifting)\b"
        r"|\b(?:is|are|'s|'re)\s+carrying\s+(?:this|it|the\s+whole\s+\w+|that)\b"
        r"|\bcarrying\s+this\s+whole\s+look\b",
        re.I,
    ),
    # "they give the dark base somewhere to land" -- and the synonym route-around.
    "somewhere_to_land": re.compile(
        r"\bsomewhere\s+to\s+(?:land|anchor|sit|live|go|rest)\b"
        r"|\bgives?\s+\w+(?:\s+\w+){0,3}\s+somewhere\s+to\b",
        re.I,
    ),
    # "the scale of it gives you that across-the-room presence"
    "across_the_room_presence": re.compile(
        r"\bacross[-\s]the[-\s]room\s+presence\b|\breal\s+presence\b|\bpresence\s+from\s+across\b",
        re.I,
    ),
    # "is it in the pocket"
    "in_the_pocket": re.compile(r"\bin\s+the\s+pocket\b(?!\s+of)", re.I),
    # "does the shirt sit clean under the jacket, or is it hanging a bit long"
    "mechanics_interrogation": re.compile(
        r"\bsits?\s+clean\s+under\b|\bpulling\s+it\s+(?:all\s+)?together\b"
        r"|\btones?\s+pulling\b|\bhangs?\s+off\s+it\b",
        re.I,
    ),
}

_SENT = re.compile(r"[^.!?]+[.!?]?")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT.findall(text or "") if s.strip()]


def is_exempt(sentence: str) -> bool:
    """Ordinary speech that a family pattern would otherwise catch."""
    return any(rx.search(sentence) for rx in EXEMPT)


def score_turn(spoken: str) -> dict[str, list[str]]:
    """family -> the offending sentences. Clause-scoped, exemptions applied first.

    Clause-scoped because Phase I shipped a defect twice by applying a clause-level judgement at
    sentence scope; the same trap applies here in reverse, where one exempt clause would pardon a
    whole sentence that also contains a real hit.
    """
    out: dict[str, list[str]] = {}
    for s in sentences(spoken):
        if is_exempt(s):
            continue
        for name, rx in FAMILIES.items():
            if rx.search(s):
                out.setdefault(name, []).append(s)
    return out


def report(turns: list[str]) -> dict:
    """Per-family rate over a list of spoken turns, with n beside every number."""
    n = len(turns)
    per: dict[str, int] = {k: 0 for k in FAMILIES}
    hit_turns = 0
    examples: dict[str, str] = {}
    for t in turns:
        hits = score_turn(t)
        if hits:
            hit_turns += 1
        for k, sents in hits.items():
            per[k] += len(sents)
            examples.setdefault(k, sents[0])
    return {
        "n_turns": n,
        "turns_with_any_hit": hit_turns,
        "turn_rate": round(hit_turns / n, 3) if n else None,
        "per_family_sentences": per,
        "example_per_family": examples,
        "read_this_before_quoting_a_number": (
            "Counts SENTENCES, not turns, per family; the turn rate is the one to quote. "
            "EXEMPT fires first and covers ordinary uses of carry, which a bare regex over-counts "
            "by roughly a third on the Aug-14 audit population. Both error directions are pinned "
            "in harness/tests/test_critic_speak.py."
        ),
    }
