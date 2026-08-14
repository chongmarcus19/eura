"""IS SHE TALKING LIKE A FRIEND YET? — the A7 axis for C4, derived from the voice spec.

"I wish it sounded like you were talking to a friend" is the note every part of the 2026-08-12
session ended on. C4 answers it, and until this file existed C4 could not be graded: "sounds more
human" cannot be diffed across runs.

EVERY AXIS HERE CITES A RULE IN docs/plans/EURA_COACHING_VOICE_SPEC.md. That matters, and the first
version of this file did not do it — it graded a "first person %" axis I invented from one founder
rewrite ("I like what you're doing with the socks"). First person is a fine way to sound like a
person, but it is not a ratified rule, and a rubric that measures something the spec never asked for
will eventually be optimised against the spec. Corrected once the spec was in hand.

  CRITIC-SPEAK       spec 1.4 (no stylist jargon) + 1.8 (no internal vocabulary). Lines carrying a
                     banned family. LOWER is better, and 0 is reachable because these are specific
                     phrases rather than a style.
  OPTIONS-NOT-OPINIONS  spec 1.5, and this is the one that matters most. "Both could work" is a
                     ChatGPT answer; "the boots are better here" is a Eura answer. Measures lines
                     that hedge, offer alternatives, or hand the decision back. LOWER is better.
  AFFIRMATION FILLER spec 1.7. "Great question", "that's really helpful" — a friend does not
                     validate your answers, they respond to them. LOWER is better.
  REPEATED OPENERS   spec 1C.1. She must never start two consecutive responses the same way, and
                     "Okay so" is banned outright as the single most common LLM filler pattern.

WHAT THIS IS NOT: a measure of whether the writing is good. No arithmetic over strings knows that,
and pretending otherwise is how a proxy becomes the only thing optimised.

LENGTH IS REPORTED, NOT GRADED, and that is a correction too. The first version treated a falling
word count as a warning — but spec 7.2 says "Go. You look good." is a valid COMPLETE response, and
7.5 says if the outfit is good, say so and stop. Short is not the failure. Saying nothing is, which
is what OPTIONS-NOT-OPINIONS actually catches: a line can be long and still refuse to have a view.

Run:  python -m scripts.score_voice_register --file voice_post_dial.json
      python -m scripts.score_voice_register --compare voice_pre_p5.json voice_post_dial.json
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_OUT = _BACKEND / "evals/reasoner"

# SPEC 1.4 / 1.8. The C4b families as they appear in SPEECH rather than as they appear in the ban
# list. Kept here rather than imported from response_rewriter because those patterns are tuned for
# SAFE MUTATION and deliberately skip forms that cannot be swapped without mangling grammar — a
# scorer wants every occurrence, including the ones the rewriter is right to leave alone.
_CRITIC_SPEAK = [
    (re.compile(r"\b(is|are)\s+carrying\s+(the|this|it)", re.I), "carrying the whole thing"),
    (re.compile(r"\b(is|are)\s+doing\s+a\s+lot", re.I), "doing a lot"),
    (re.compile(r"\bsomewhere\s+to\s+land\b", re.I), "somewhere to land"),
    (re.compile(r"\bacross[-\s]the[-\s]room\b", re.I), "across-the-room presence"),
    (re.compile(r"\bpulling\s+it\s+\w+", re.I), "pulling it [adj]"),
    (re.compile(r"\bin\s+the\s+pocket\b", re.I), "in the pocket"),
    (re.compile(r"\b(does|do|doing)\s+(the\s+)?(heavy lifting|real work|work)\b", re.I), "does the work"),
    (re.compile(r"\bgrounds?\s+(it|the)\b", re.I), "grounds it"),
    (re.compile(r"\b(that'?s|is)\s+the\s+move\b", re.I), "that's the move"),
    # 1.8 — the pipeline's own words, spoken (#523).
    (re.compile(r"\b(under|below)\s+the\s+floor|occasion\s+fit|off[-\s]lane\b", re.I), "internal vocabulary"),
]

# SPEC 1.5 — OPINIONS, NOT OPTIONS. The failure is handing the decision back, and it has three
# shapes: offering alternatives ("either… or", "both work"), hedging the verdict into a
# non-answer ("could work", "depends"), and asking him to decide what she was asked to decide.
#
# "up to you" and "whichever you prefer" are the purest form. A closing reaction question is NOT
# this — spec 7.1 explicitly ends a quick check with a confirm — so questions are not counted here.
_OPTIONS_NOT_OPINIONS = [
    (re.compile(r"\bboth\s+(could|would|can|will)?\s*work\b", re.I), "both work"),
    (re.compile(r"\beither\s+\w+.{0,40}?\bor\b", re.I), "either/or"),
    (re.compile(r"\b(could|would|might)\s+(go|work|be fine|be good)\b", re.I), "could work"),
    (re.compile(r"\bup\s+to\s+you\b|\byour\s+call\b|\bwhichever\s+you\b", re.I), "up to you"),
    (re.compile(r"\bif\s+you\s+(want|prefer|like)\b.{0,30}\bif\s+not\b", re.I), "if/if-not"),
    (re.compile(r"\bdepends\s+(on\s+)?(what|how|the)\b", re.I), "it depends"),
]

# SPEC 1.7 — no affirmation filler.
_AFFIRMATION = re.compile(
    r"\b(great|good|nice|interesting)\s+(question|point|choice of words)\b|"
    r"\bthat'?s\s+(really\s+)?(helpful|useful)\b|\bgood\s+to\s+know\b|\bthanks\s+for\s+sharing\b",
    re.I,
)

# SPEC 1C.1 — "Okay so" banned outright as an opener; no two consecutive responses may open alike.
_OKAY_OPENER = re.compile(r"^\s*(okay|ok|alright|so|right)\b[\s,]", re.I)


def _load_rows(path: Path) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("rows") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise SystemExit(f"{path.name}: expected a row list or a payload with .rows")
    return [r for r in rows if isinstance(r, dict) and (r.get("line") or "").strip()]


def _opener(line: str) -> str:
    """First two words, lowercased — the unit spec 1C.1 is about."""
    return " ".join(re.findall(r"[a-z']+", line.lower())[:2])


def score(path: Path, quiet: bool = False) -> dict:
    rows = _load_rows(path)
    if not rows:
        raise SystemExit(f"{path.name}: no spoken lines to score")
    lines = [r["line"] for r in rows]

    critic = [(ln, [lab for pat, lab in _CRITIC_SPEAK if pat.search(ln)]) for ln in lines]
    critic = [(ln, labs) for ln, labs in critic if labs]
    options = [(ln, [lab for pat, lab in _OPTIONS_NOT_OPINIONS if pat.search(ln)]) for ln in lines]
    options = [(ln, labs) for ln, labs in options if labs]
    filler = [ln for ln in lines if _AFFIRMATION.search(ln)]
    okay = [ln for ln in lines if _OKAY_OPENER.match(ln)]
    # Consecutive duplicates, in capture order — the shape 1C.1 actually names.
    openers = [_opener(ln) for ln in lines]
    repeats = sum(1 for a, b in zip(openers, openers[1:]) if a and a == b)
    words = [len(ln.split()) for ln in lines]

    res = {
        "file": path.name,
        "lines": len(lines),
        "critic_speak_pct": round(100 * len(critic) / len(lines), 1),
        "options_pct": round(100 * len(options) / len(lines), 1),
        "filler_pct": round(100 * len(filler) / len(lines), 1),
        "okay_opener_pct": round(100 * len(okay) / len(lines), 1),
        "repeated_openers": repeats,
        "median_words": statistics.median(words),
    }
    if quiet:
        return res

    print(f"\nVOICE REGISTER — {path.name}   ({len(lines)} spoken lines)")
    print("  every axis cites docs/plans/EURA_COACHING_VOICE_SPEC.md\n")
    print(f"  CRITIC-SPEAK          {res['critic_speak_pct']:>5}%   spec 1.4 / 1.8   LOWER is better")
    print(f"  OPTIONS-NOT-OPINIONS  {res['options_pct']:>5}%   spec 1.5         LOWER is better")
    print(f"  AFFIRMATION FILLER    {res['filler_pct']:>5}%   spec 1.7         LOWER is better")
    print(f"  'OKAY SO' OPENER      {res['okay_opener_pct']:>5}%   spec 1C.1        LOWER is better")
    print(f"  REPEATED OPENERS      {res['repeated_openers']:>5}    spec 1C.1        consecutive, LOWER is better")
    # 7.2: "Go. You look good." is a valid complete response. Length is context, never a target.
    print(f"\n  median words          {res['median_words']:>5}    spec 7.2 — reported, NOT graded")

    for label, hits in (("CRITIC-SPEAK", critic), ("OPTIONS NOT OPINIONS", options)):
        if hits:
            print(f"\n  {label} HITS:")
            for ln, labs in hits[:5]:
                print(f"    [{', '.join(labs)}] {ln[:104]}")
    return res


def compare(before: Path, after: Path) -> None:
    b, a = score(before, quiet=True), score(after, quiet=True)
    print(f"\nVOICE REGISTER — {before.name} -> {after.name}\n")
    for name, key, spec in (
        ("critic-speak %", "critic_speak_pct", "1.4/1.8"),
        ("options-not-opinions %", "options_pct", "1.5"),
        ("affirmation filler %", "filler_pct", "1.7"),
        ("'okay so' opener %", "okay_opener_pct", "1C.1"),
        ("repeated openers", "repeated_openers", "1C.1"),
    ):
        x, y = b[key], a[key]
        delta = y - x
        flag = "  <-- WRONG WAY" if delta > 2.0 else ""
        print(f"  {name:24s} [{spec:7s}] {x:>6} -> {y:>6}   {delta:+.1f}{flag}")
    print(f"  {'median words':24s} [{'7.2':7s}] {b['median_words']:>6} -> {a['median_words']:>6}   (not graded)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="voice_matrix_r3.json")
    ap.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"))
    args = ap.parse_args()
    if args.compare:
        compare(_OUT / args.compare[0], _OUT / args.compare[1])
    else:
        score(_OUT / args.file)


if __name__ == "__main__":
    main()
