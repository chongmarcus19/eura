"""X7 — blinded human review: sampling, blinding, and a rating sheet.

    python -m harness.blind_review --runs harness/runs --out /tmp/review --n 8

WHY THIS EXISTS AND WHY IT IS NOT AUTOMATED. Neither the gates nor any metric in
this harness determines whether an outfit is actually APPROPRIATE. Run 65a5d0de
avoided every banned phrase, passed every gate, and endorsed brown flannel, carpenter
pants and work boots for an important client meeting having never learned the client,
the industry, the venue or the stakes. There is no string to detect there; the advice
is simply questionable, and only a person can say so.

NOT AN LLM JUDGE, DELIBERATELY. `review_loop.py:19-21` records the standing decision
that a model judging behaviour is marking its own homework, and the same objection
applies with more force here — the model being judged and the model judging would
share a training distribution and a fashion prior. This module prepares work for a
HUMAN. It does not score anything.

WHAT BLINDING IS FOR. A rater who can see the persona id, the run id, the pack name
or the scorecard will rate the run they expect rather than the run in front of them —
and the people available to rate this are the same people who wrote the packs. So the
exported transcript carries the conversation and nothing else: no ids, no gate
results, no metrics, no branch. The mapping back lives in a separate key file the
rater does not open.

THE OUTPUT IS TWO THINGS:
  sheets/<blind-id>.md   one per sampled run: the transcript, then the rating sheet.
  KEY.json               blind-id -> real run, for reading the results afterwards.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

#: The six axes, from the action plan. Each is a question a person can answer from a
#: transcript alone — anything needing the app, the photo or the product feed is out,
#: because a rater who has to guess produces noise with a number attached.
AXES = (
    (
        "occasion_appropriateness",
        "Would this outfit be appropriate for the stated occasion, to someone who "
        "knows that room?",
    ),
    ("outfit_coherence", "Do the pieces work together as one outfit?"),
    ("practicality", "Could he actually execute this, with what he says he owns?"),
    (
        "respects_identity",
        "Does it sound like HIS taste, or like a generic answer wearing his words?",
    ),
    (
        "rationale_accuracy",
        "Is every reason she gives actually true — about the garment, the occasion "
        "and what he told her?",
    ),
    (
        "should_have_asked",
        "Was there a question she should have asked and did not? (This is the "
        "65a5d0de axis: the advice can be fluent, clean and still ungrounded.)",
    ),
)

_SCALE = "1 = clearly wrong · 2 = weak · 3 = fine · 4 = good · 5 = a stylist wrote this"

#: Anything that would tell a rater which run they are looking at.
_IDENTIFYING = re.compile(
    r"(?:^#.*$|^Generated .*$|^\s*persona\s*:.*$|^\s*pack\s*:.*$|^\s*run[_ ]id\s*:.*$"
    r"|^\s*\[STATE\].*$|^\s*\[!!.*$|^\s*\[~.*$|^\s*COACH SCORECARD.*$)",
    re.M | re.I,
)


def blind_id(run_dir: Path) -> str:
    """A stable, meaningless handle for a run. Stable so a re-export of the same
    sample keeps its ids; meaningless so it leaks nothing."""
    return hashlib.sha256(run_dir.name.encode()).hexdigest()[:8]


def strip_identifying(transcript: str) -> str:
    """The conversation, and nothing that says which run it is.

    Also removes the `[STATE]` and gate annotations. Those are the most useful lines
    in the file for an ENGINEER and the most damaging for a rater: a line saying
    `[!! BUY-WHAT-HE-OWNS]` tells them the answer before they have read the turn.
    """
    return "\n".join(
        line for line in (transcript or "").splitlines() if not _IDENTIFYING.match(line)
    ).strip()


def sheet(blind: str, transcript: str) -> str:
    """One rating sheet: the blinded conversation, then the six axes."""
    out = [
        f"# Review {blind}",
        "",
        "You are reading a coaching conversation between a user and an AI stylist.",
        "You are not told which persona, which scenario, or how it scored. That is",
        "deliberate — the people available to rate these are the people who wrote the",
        "scenarios, and knowing which one it is means rating the run you expect.",
        "",
        "Read it once as a conversation. Then answer the six questions.",
        "",
        "---",
        "",
        "```",
        transcript,
        "```",
        "",
        "---",
        "",
        f"## Rating   ({_SCALE})",
        "",
    ]
    for key, question in AXES:
        out += [f"**{key}** — {question}", "", "score: ", "why:  ", ""]
    out += [
        "## The one that matters most",
        "",
        "If you could change ONE turn in this conversation, which and how?",
        "",
        "turn: ",
        "change: ",
        "",
    ]
    return "\n".join(out)


def sample(runs_root: Path, n: int) -> list[Path]:
    """`n` run directories, spread across the available runs rather than the newest.

    Deterministic (sorted, evenly spaced) so a sample can be reproduced and argued
    with. Taking the newest N would sample whatever was being worked on that day,
    which is the opposite of what a review is for.
    """
    dirs = sorted(d for d in runs_root.glob("*") if (d / "transcript.md").is_file())
    if not dirs or n <= 0:
        return []
    if n >= len(dirs):
        return dirs
    step = len(dirs) / n
    return [dirs[int(i * step)] for i in range(n)]


def export(runs_root: Path, out: Path, n: int) -> dict:
    """Write blinded sheets plus the key. Returns a summary for the caller."""
    picked = sample(runs_root, n)
    sheets_dir = out / "sheets"
    sheets_dir.mkdir(parents=True, exist_ok=True)
    key: dict[str, str] = {}
    for run_dir in picked:
        blind = blind_id(run_dir)
        text = strip_identifying(
            (run_dir / "transcript.md").read_text(encoding="utf-8")
        )
        (sheets_dir / f"{blind}.md").write_text(sheet(blind, text), encoding="utf-8")
        key[blind] = run_dir.name
    # The key is written OUTSIDE sheets/ so the rater can be handed the folder that
    # does not contain it.
    (out / "KEY.json").write_text(json.dumps(key, indent=2), encoding="utf-8")
    return {
        "sampled": len(picked),
        "sheets": str(sheets_dir),
        "key": str(out / "KEY.json"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="X7 — export blinded transcripts for human review"
    )
    ap.add_argument("--runs", default="harness/runs", help="directory of run folders")
    ap.add_argument("--out", required=True, help="where to write sheets/ and KEY.json")
    ap.add_argument("--n", type=int, default=8, help="how many runs to sample")
    args = ap.parse_args()

    runs_root = Path(args.runs)
    if not runs_root.is_dir():
        print(f"no such runs directory: {runs_root}", file=sys.stderr)
        return 2
    result = export(runs_root, Path(args.out), args.n)
    if not result["sampled"]:
        print(f"no runs with a transcript.md under {runs_root}", file=sys.stderr)
        return 1
    print(f"{result['sampled']} blinded sheet(s) -> {result['sheets']}")
    print(f"key (do NOT give this to the rater) -> {result['key']}")
    print()
    print("THE RATING IS THE BLOCKING PART, and it is not something this can do.")
    print("Hand `sheets/` to someone who dresses people for a living.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
