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
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

#: Anything that can be the subject of an on-body claim, including the pronouns she uses for
#: one. Kept wide on purpose: the false positives are cheaper to read than a missed family, and
#: every hit is printed with its turn for a human to check.
_SUBJECT = (
    r"(?:shirt|trouser|trousers|pant|pants|jean|jeans|chino|chinos|blazer|jacket|coat|knit|"
    r"sweater|polo|tee|t-shirt|top|overshirt|hem|cuff|collar|shoulder|shoulders|waist|tuck|"
    r"pleat|placket|sleeve|sleeves|lapel|it|they|that)"
)

# THE PATTERNS NOW LIVE IN PRODUCTION and are imported rather than kept here. Two copies of a
# detector is two things to drift, and #197's second scorer error was exactly that shape -- a
# scorer comparing against a spelling production had never used, reporting zero on both arms
# forever. `controller.coaching_keywords.visual_claims_in` is the one implementation; this file
# keeps the CORPORA and the measurement, which is what a probe is for.
#
# The calibration that produced it, kept here because it is the argument rather than the code:
#
#   The first version fired on 3 of 3 `proportions` runs -- the pack whose purpose is "he asks
#   to be taught, not dressed". Shipping S6 on it would have suppressed her best mechanics
#   coaching in the name of not claiming to see, and fashion knowledge is the product.
#
#     "drop the waist break a bit lower on your torso"  an IMPERATIVE; a prescription claims
#                                                       to see nothing
#     "It keeps the line clean from waist to ankle"     a property of the fit TYPE
#     "That's where jeans are sitting right now anyway" a TREND, not his hips
#
#   The distinction is grammatical, not lexical. "Drop the waist break lower" and "the pleat
#   sits clean" share their vocabulary and differ in their frame.

from controller.coaching_keywords import visual_claims_in as claims_in  # noqa: E402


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
