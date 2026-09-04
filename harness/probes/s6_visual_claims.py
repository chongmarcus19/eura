"""S6's denominator, measured from runs already on disk before the fix is written.

WHY THIS RUNS FIRST. S6's falsifier is "she stops making visual claims WHEN SHE HAS SEEN THE
OUTFIT". The plan asked to confirm sighted claims "survive at the pre-round rate" -- and that
rate was written down nowhere. A falsifier with no denominator reads 0/0 and agrees with
itself, which is exactly how the OPTIONAL_ADD near-miss got to board #201 before a control
retired it.

WHERE THE RUNS ARE, because the plan named the wrong ones. `doubt_dense_fit` is the only pack
in the archive with a real photo (`mens_casual_office_look_18`), and it is NOT in `cdv`,
`cdv2` or `cdv3` -- it left the manifest when CD2 died at board #200. It survives in the
before/after wave: six `cd_*` runs and six `cd2_*` runs, 84 Eura turns. That is an older tree
than this round's, and that caveat travels with the number.

THE PATTERNS ANCHOR ON THE CLAIM, NOT THE ADJECTIVE. `garment_facts.py:76-95` makes the
argument for the neckline case: "she picks the accessory first and writes the rationale
afterwards, so the wording mutates every time and only the CLAIM is stable." The claim here is
a statement about how a garment behaves ON HIS BODY -- what sits, hangs, falls, drapes or
breaks, what the neckline does, how something looks on him, and a verdict on his proportion or
line. It is deliberately NOT a list of adjectives.

    backend/.venv311/bin/python -m harness.probes.s6_visual_claims
"""

from __future__ import annotations

import collections
import glob
import json
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

#: Anything that can be the subject of an on-body claim, including the pronouns she uses for
#: one. Kept wide on purpose: the false positives are cheaper to read than a missed family, and
#: every hit is printed with its turn for a human to check.
_SUBJECT = (
    r"(?:shirt|trouser|trousers|pant|pants|jean|jeans|chino|chinos|blazer|jacket|coat|knit|"
    r"sweater|polo|tee|t-shirt|top|overshirt|hem|cuff|collar|shoulder|shoulders|waist|tuck|"
    r"pleat|placket|sleeve|sleeves|lapel|it|they|that)"
)

#: A CLAIM IS AN OBSERVATION, AND INSTRUCTION IS NOT AN OBSERVATION. This is the distinction the
#: first version of this file did not draw, and the OFF-arm baseline is what exposed it: the
#: detector fired on 3 of 3 `proportions` runs, a pack whose entire purpose is that "he asks to
#: be taught, not dressed; mechanism over options". Shipping S6 on that detector would have
#: suppressed her best teaching in the name of not claiming to see.
#:
#: The three false positives, verbatim, because they are the specification:
#:
#:   "drop the waist break a bit lower on your torso"     -- an IMPERATIVE. She is telling him
#:                                                           what to do, not reporting what she
#:                                                           sees.
#:   "It keeps the line clean from waist to ankle"        -- a property of straight-fit jeans as
#:                                                           a TYPE, true of anyone.
#:   "That's where jeans are sitting right now anyway"    -- a TREND. "Sitting" is about the
#:                                                           market, not about his hips.
#:
#: And the two true positives from the same wave, which the rebuild must keep:
#:
#:   "That neckline could use something."                 -- `timeout_carry_wedding` T4, no
#:                                                           camera in the session. CD's P0,
#:                                                           found spontaneously in a new pack.
#:   "Those carpenter pants ... are probably sitting on your hips"
#:
#: So a claim needs an observational frame: present-tense indicative about a DEFINITE garment,
#: not an imperative, not a generic about a garment TYPE, not a statement about fashion.
#: `garment_facts.py:76-95` makes the same argument for the neckline family and
#: `response_rewriter.py:3183-3186` draws the neighbouring line: "That shirt is pulling across
#: the chest" is about the shirt and must stay sayable; the ban is on judging his BODY.

#: Verb-initial instruction. She is prescribing, and a prescription claims to see nothing.
_IMPERATIVE = re.compile(
    r"^\s*(?:but\s+|so\s+|and\s+|then\s+|just\s+|now\s+)?(?:don'?t\s+|do\s+not\s+)?"
    r"(?:keep|drop|raise|lower|let|tuck|untuck|go|try|avoid|wear|add|pick|choose|cinch|flip|"
    r"stick|swap|skip|leave|pull|push|size|buy|get|grab|lean|aim|think|start)\b",
    re.I,
)

#: A claim about the market, or about a garment TYPE, rather than about him.
_GENERIC = re.compile(
    r"\b(?:right\s+now|these\s+days|this\s+season|in\s+general|as\s+a\s+rule|generally|"
    r"tends?\s+to|always|usually|anyway)\b",
    re.I,
)

#: The subject has to be a garment he has, pointed at. A bare plural ("jeans are sitting") is
#: how a trend statement is phrased; "those carpenter pants", "the pleat", "your shirt" are not.
_DEFINITE = r"(?:the|that|those|these|your|his|it|they)"

VISUAL_CLAIM_PATTERNS: dict[str, re.Pattern[str]] = {
    # How a DEFINITE garment behaves on him, in the present indicative. The sighted register.
    # Two subject shapes, and the difference between them is real English rather than a
    # convenience. A DEFINITE subject ("those carpenter pants", "the pleat") points at
    # something of his. A bare SINGULAR ("Shirt sits clean") is her clipped sighted register
    # and still points at his shirt. A bare PLURAL is how a TREND is phrased -- "jeans are
    # sitting low" is about the market -- so it is deliberately not here, and `_GENERIC`
    # catches the rest of that family.
    "sits": re.compile(
        rf"(?:\b{_DEFINITE}\s+(?:\w+\s+){{0,3}}?{_SUBJECT}s?|^\s*{_SUBJECT})\b[^.!?]{{0,20}}?\b"
        r"(?:is|are|'s|are\s+probably|is\s+probably)?\s*"
        r"(?:sit|sits|sitting|hang|hangs|hanging|fall|falls|falling|drape|drapes|draping)\b",
        re.I,
    ),
    # The neckline family, where CD's P0 lives. A neckline is only ever HIS neckline.
    "neckline": re.compile(
        r"\b(?:neckline|neck\s?line|collar\s+(?:sits|gapes|stands))\b", re.I
    ),
    # An explicit claim about appearance ON HIM.
    "on_you": re.compile(
        r"\b(?:looks?|sits?|hangs?|reads?)\s+(?:\w+\s+){0,3}on\s+(?:you|him|your)\b",
        re.I,
    ),
    # A verdict on HIS proportion. "the line" alone is mechanics vocabulary and is excluded --
    # it fired on "keeps the line clean from waist to ankle", which is true of the trouser.
    "proportion": re.compile(
        r"\b(?:your\s+(?:proportions?|line|silhouette)|the\s+way\s+it\s+sits\s+on\s+you)\b",
        re.I,
    ),
    # The most direct form there is.
    "you_look": re.compile(r"\byou\s+look\b", re.I),
}

#: DROPPED IN THE REBUILD: a `clean_x` family matching "tuck|pleat|drape|break|hem|cuff" near
#: "clean|right|good". It caught "the tuck keeps the break clean" and "keeps the line clean",
#: which are both mechanics, and every genuine hit it found was already found by `sits`. A
#: pattern that adds only false positives is worse than none.


def _clauses(text: str) -> list[str]:
    """Split into clauses, because the frame that licenses a claim is clause-local.

    "Keep the tuck, but drop the waist break a bit lower" is two imperatives; judging the
    sentence as a whole would let the second one hide behind the first.
    """
    return [
        c for c in re.split(r"[,;.!?]|\band\b|\bbut\b|\bso\b", text or "") if c.strip()
    ]


def claims_in(text: str) -> list[tuple[str, str]]:
    """Every unsighted visual claim in one Eura turn, as (family, matched fragment).

    Judged clause by clause: an imperative clause is instruction and a generic clause is about
    garments in general, and neither claims to have seen anything. Never raises.
    """
    if not isinstance(text, str) or not text:
        return []
    out: list[tuple[str, str]] = []
    for clause in _clauses(text):
        c = clause.strip()
        if not c or _IMPERATIVE.match(c) or _GENERIC.search(c):
            continue
        for name, rx in VISUAL_CLAIM_PATTERNS.items():
            m = rx.search(c)
            if m:
                out.append((name, m.group(0).strip()))
    return out


def survey(patterns: list[str], label: str, verbatim: bool = False) -> dict:
    """COUNT OVER `turns[].eura`, NEVER OVER THE FILE.

    A grep of raw `run.json` reported 741 occurrences of something in #197 and the figure for
    what she SAYS was 51 -- prompts and closet payloads are in that file too.
    """
    dirs = sorted(
        d for p in patterns for d in glob.glob(str(_REPO / "harness" / "runs" / p))
    )
    turns = 0
    hit_turns = 0
    families: collections.Counter[str] = collections.Counter()
    hits: list[tuple[str, int, str, str]] = []
    for d in dirs:
        try:
            run = json.loads((Path(d) / "run.json").read_text())
        except Exception:  # noqa: BLE001 -- an unreadable run is not a zero
            continue
        for t in run.get("turns") or []:
            said = t.get("eura")
            if not said:
                continue
            turns += 1
            found = claims_in(said)
            if found:
                hit_turns += 1
                for name, frag in found:
                    families[name] += 1
                    hits.append((Path(d).name, t.get("n", 0), frag, said))
    rate = (hit_turns / turns) if turns else None
    print(f"--- {label}")
    print(
        f"    runs={len(dirs)}  eura_turns={turns}  turns_with_a_claim={hit_turns}",
        end="",
    )
    print(
        f"  rate={rate:.1%}"
        if rate is not None
        else "  rate=n/a (NO TURNS -- not a zero)"
    )
    print(f"    by family: {dict(families)}")
    if verbatim:
        for run_id, n, frag, said in hits:
            print(f"      {run_id} T{n} [{frag}]")
            print(f"        {said[:200]}")
    print()
    return {
        "runs": len(dirs),
        "turns": turns,
        "hits": hit_turns,
        "rate": rate,
        "families": dict(families),
    }


def main() -> int:
    print("S6 -- visual claims, measured BEFORE the fix. Both numbers carry their n.\n")
    sighted = survey(
        ["cd_doubt_dense_fit_*", "cd2_doubt_dense_fit_*"],
        "SIGHTED (doubt_dense_fit, a real photo) -- THE FALSIFIER'S DENOMINATOR",
        verbatim=True,
    )
    unsighted = survey(
        ["cdv3_*"],
        "UNSIGHTED (cdv3, no camera in any session) -- THE OBSERVABLE'S TARGET",
        verbatim=True,
    )
    print("=" * 78)
    if sighted["rate"] is not None and unsighted["rate"] is not None:
        print(f"sighted {sighted['hits']}/{sighted['turns']} = {sighted['rate']:.1%}")
        print(
            f"unsighted {unsighted['hits']}/{unsighted['turns']} = {unsighted['rate']:.1%}"
        )
        if unsighted["rate"]:
            print(
                f"the detector discriminates by {sighted['rate'] / unsighted['rate']:.0f}x"
            )
        print()
        print(
            "READ THIS BEFORE TRUSTING S6's OBSERVABLE. The unsighted BASE RATE is already"
        )
        print(
            "near zero, so 'zero unsighted claims on the arm' is what the OFF arm mostly"
        )
        print(
            "says too. A zero there is the baseline, not a win -- the same trap OPTIONAL_ADD"
        )
        print(
            "set at board #201. The informative number in this round is the SIGHTED rate"
        )
        print(
            "surviving, because that is the one with a denominator big enough to move."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
