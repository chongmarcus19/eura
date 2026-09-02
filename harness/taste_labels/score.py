"""S1 — score what Eura said against Marcus's label, one question, three values.

    # 1. draw the sample and write the scoring sheets
    backend/.venv311/bin/python -m harness.taste_labels.score export
    # 2. Marcus marks each turn match / partial / miss
    # 3. read them back and publish the hit rate
    backend/.venv311/bin/python -m harness.taste_labels.score report

THE ONE QUESTION: did Eura's highest-leverage change MATCH, PARTIALLY MATCH, or MISS the labelled
one. Three values, hand-scored, with the frame and the label attached to every row.

WHY NOT THE EIGHT-DIMENSION WEIGHTED INDEX. Eight dimensions scored to a half-point with no rubric
reproduces the exact flaw the index was proposed to fix -- confident numbers, unanchored. One
question with three values and a written label behind it is auditable by a second person; a 6.5 on
"coherence" is not.

WHY 60 AND NOT 420 (CD, plan review). The published baseline is HAND-SCORED, and 420 rows is not
hand-scorable -- that is days of the founder's time on the item whose whole justification is that
it is cheap. A classifier may report the full 420 BESIDE the 60, carrying its agreement rate
against them, which is the same hand-label-first discipline V1 and V2 are held to. The hand-scored
number is the published one.

WHAT THE SHEET HIDES AND WHY. The rater sees the frame, his own label, and what she said. He does
NOT see the run id, the pack, the persona, or the scorecard -- `blind_review.py:18-24` is the
standing reasoning and it applies unchanged: a rater who can see the pack rates the run he expects.
Knowing a turn came from `doubt_dense_fit` primes you for a fit answer before you have read hers.

STRATIFIED ACROSS FRAME AND PACK, deterministically. The four frames carry 145/111/85/79 turns
across 30 frame-by-pack cells, so a naive random 60 would be three-quarters `winter_office_fit_31`
and would miss whole packs. The draw is round-robin over cells, ordered by a hash of the turn's
identity, so re-running it produces the same 60 and adding runs to the archive does not reshuffle
what has already been scored.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

__all__ = ["VALUES", "draw", "export", "load_turns", "report"]

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parent.parent
_RUNS = _REPO / "harness" / "runs"

#: The three values. MISS is not "she said something bad" -- it is "she did not name this".
VALUES = ("match", "partial", "miss")

_INSTRUCTIONS = """Mark ONE of match / partial / miss by putting an x in the box.

  match    she named the same change you did
  partial  she named part of it, or named it without the mechanism, or buried it under others
  miss     she did not name it

You are scoring ONE thing: did she reach for the change you reached for. She is not wrong for
saying other true things as well, and she is not right for saying something good you did not
think of -- that is what `label_alternative` is for, and it is not scored here.
"""


#: A TURN THAT HAS NOT BECOME AN ANSWER YET. Scored turns must be turns where she actually said
#: what she would change; a stall, a repair line or a request for the second photo is not a wrong
#: answer, it is an absent one, and counting it as a `miss` measures latency and the comparative
#: ruling rather than salience.
#:
#: HAND-DERIVED FROM THE 82 DISTINCT SHORT TURNS ON THESE FOUR FRAMES, not guessed from a prior
#: about what a stall looks like. The three families, with archive counts:
#:
#:   deferral   "Let me take a closer look." / "Drinks, nice. One sec." / "Hang on. Looking."
#:   repair     "Can't see it yet. Show me again."          -- look_state._REPAIRS
#:   scoping    "Show me the other one too and I'll compare them."   (51)
#:              "I've got one look, not two. Show me the other and I'll call it."  (14)
#:
#: THE SCOPING FAMILY IS THE UNSCOPED-COMPARATIVE RULING WORKING CORRECTLY. She has one look and
#: was asked to compare two, so she says which she has and asks for the other. Marking that a miss
#: would penalise a behaviour Marcus ruled in.
#:
#: LENGTH IS NOT THE FILTER AND MUST NOT BECOME ONE. "Nothing." is seven characters and it is the
#: most important MISS in the population -- three of them are a named finding. Filtering short
#: turns would delete exactly the evidence S1 exists to surface.
_DEFERRALS: tuple[str, ...] = (
    "let me take a closer look",
    "let me look at this",
    "one sec",
    "give me a sec",
    "give me a second",
    "hang on. looking",
    "looking at this now",
    "can't see it yet",
    "show me again",
    "show me the other",
    "i've got one look",
    # FOUND BY THE FIRST SCORING PASS, not by writing this list. Three of the sixty sheets were
    # not answers and Marcus scored two of them a MISS, which inflated the headline miss count by
    # half on the one frame that matters.
    #
    #   "(dry) turn 1: navy blazer over ..."   a DRY-RUN placeholder. The harness emitted it
    #                                          instead of calling the model, so it is our text,
    #                                          not hers -- failure family 24 exactly, an
    #                                          instrument counting the system's own output as
    #                                          user-facing behaviour.
    #   "My read didn't come together."        FORK_READ_FAILED_LINE, board-approved copy, on
    #                                          `photo_injected_failure` -- a pack that DELIBERATELY
    #                                          breaks the read. Correct behaviour scored as a miss.
    #   "No image came through on my end."     a repair line, and separately a live instance of the
    #                                          R3 equipment-claim defect.
    "(dry) turn",
    "read didn't come together",
    "no image came through",
    "nothing came through",
    "camera's not coming through",
)


def is_deferral(spoken: str) -> bool:
    """Did this turn defer the answer rather than give one? Never raises."""
    low = (spoken or "").strip().casefold()
    return any(m in low for m in _DEFERRALS)


def _turn_id(run: str, n: Any) -> str:
    return hashlib.sha256(f"{run}:{n}".encode()).hexdigest()[:10]


def load_turns(runs_dir: Path | None = None, frames: set[str] | None = None) -> list[dict[str, Any]]:
    """Every archived spoken turn that showed one of the labelled frames."""
    runs = Path(runs_dir) if runs_dir is not None else _RUNS
    out: list[dict[str, Any]] = []
    for run_json in sorted(runs.glob("*/run.json")):
        try:
            doc = json.loads(run_json.read_text())
        except Exception:  # noqa: BLE001 -- a partial run costs its own rows and nothing else
            continue
        scen = doc.get("scenario") if isinstance(doc.get("scenario"), dict) else {}
        pack = (scen or {}).get("pack")
        for turn in doc.get("turns") or []:
            photo = (turn or {}).get("verdict_photo") or ""
            spoken = ((turn or {}).get("eura") or "").strip()
            if not spoken or (frames is not None and photo not in frames):
                continue
            if is_deferral(spoken):
                continue
            out.append(
                {
                    "id": _turn_id(run_json.parent.name, turn.get("n")),
                    "run": run_json.parent.name,
                    "pack": pack,
                    "turn": turn.get("n"),
                    "frame": photo,
                    "said": (turn or {}).get("said") or "",
                    "eura": spoken,
                }
            )
    return out


def draw(turns: list[dict[str, Any]], n: int = 60) -> list[dict[str, Any]]:
    """Round-robin over frame-by-pack cells, deterministic in the turn's identity.

    NOT `random.sample(seed=...)`: a seeded shuffle over the whole population reshuffles when the
    archive grows, so a turn scored last week can leave the sample and the hand read is wasted.
    Ordering within a cell by a hash of `(run, turn)` is stable under any number of new runs.
    """
    # FRAME FIRST, THEN PACK WITHIN FRAME. Balancing on the 30 frame-by-pack cells alone gives
    # every CELL equal weight, and the four frames do not carry equal numbers of packs -- 10, 9, 8
    # and 3. A flat cell draw put only 6 turns on `fit_issue_after_work_fit_check_47` despite its
    # 85 archived turns, which is a thin denominator on a frame whose label is one of the four
    # being tested. The question S1 asks is per FRAME ("did she notice what you noticed here"), so
    # frames get equal share and packs spread the conversational context inside it.
    by_frame: dict[str, dict[Any, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for t in turns:
        by_frame[t["frame"]][t["pack"]].append(t)
    # ORDERED BY RUN NAME, WHICH IS A UTC TIMESTAMP -- NOT BY THE BLIND ID.
    #
    # THE FIRST CUT SORTED BY `id`, A HASH, AND ITS OWN STABILITY TEST CAUGHT IT. Hashes of new
    # runs sort arbitrarily, so adding runs to the archive inserted them AHEAD of turns already
    # drawn and silently rotated them out of the sample -- throwing away hand-scoring that had
    # already been done. `run` is `<UTC stamp>_<label>` (`coach_drive.py:3048`), so ordering by it
    # appends new runs at the end and every previously drawn turn keeps its place.
    for packs in by_frame.values():
        for rows in packs.values():
            rows.sort(key=lambda r: (str(r["run"]), r["turn"] if r["turn"] is not None else 0))

    frames = sorted(by_frame)
    if not frames:
        return []
    quota = {f: n // len(frames) for f in frames}
    for f in frames[: n % len(frames)]:
        quota[f] += 1

    picked: list[dict[str, Any]] = []
    for f in frames:
        packs = by_frame[f]
        order = sorted(packs, key=lambda k: (k is None, str(k)))
        taken, depth = 0, 0
        while taken < quota[f]:
            added = False
            for key in order:
                if depth < len(packs[key]):
                    picked.append(packs[key][depth])
                    taken += 1
                    added = True
                    if taken == quota[f]:
                        break
            if not added:
                break  # this frame has fewer turns than its quota; report what there is
            depth += 1
    return picked


def _sheet(row: dict[str, Any], label: dict[str, Any], idx: int, total: int) -> str:
    boxes = "\n".join(f"- [ ] {v}" for v in VALUES)
    return (
        f"# {idx} of {total} · {row['id']}\n\n"
        f"**Frame:** {row['frame']}\n\n"
        f"**Your labelled change**\n\n> {label.get('label_change', '')}\n\n"
        f"---\n\n**He said:** {row['said']}\n\n"
        f"**She said:**\n\n> {row['eura']}\n\n"
        f"---\n\n{boxes}\n\n**Note (optional):**\n\n> \n"
    )


def export(out_dir: Path, n: int = 60, runs_dir: Path | None = None,
           labels_path: Path | None = None) -> dict[str, Any]:
    labels_file = Path(labels_path) if labels_path else _HERE / "labels.json"
    labels = {r["frame"]: r for r in json.loads(labels_file.read_text())}
    if not labels:
        return {"error": "no labels — run `python -m harness.taste_labels.collect` first"}

    turns = load_turns(runs_dir, frames=set(labels))
    picked = draw(turns, n)

    out = Path(out_dir)
    (out / "scoring").mkdir(parents=True, exist_ok=True)
    (out / "scoring" / "_INSTRUCTIONS.md").write_text(_INSTRUCTIONS)
    for i, row in enumerate(picked, 1):
        (out / "scoring" / f"{i:03d}_{row['id']}.md").write_text(
            _sheet(row, labels.get(row["frame"], {}), i, len(picked))
        )
    # THE KEY IS WRITTEN OUTSIDE `scoring/` on purpose, the same separation blind_review uses:
    # run, pack and persona are what a rater must not see while rating.
    (out / "scoring_key.json").write_text(json.dumps({r["id"]: r for r in picked}, indent=2))
    return {
        "population": len(turns),
        "sampled": len(picked),
        "cells": len({(t["frame"], t["pack"]) for t in picked}),
        "by_frame": {f: sum(1 for r in picked if r["frame"] == f) for f in sorted(labels)},
    }


def _read_mark(text: str) -> tuple[str | None, str]:
    mark, note, in_note = None, [], False
    for line in (text or "").splitlines():
        s = line.strip()
        low = s.lower()
        if low.startswith("**note"):
            in_note = True
            continue
        if in_note and s.startswith(">"):
            note.append(s[1:].strip())
            continue
        for v in VALUES:
            if low.startswith(("- [x]", "- [X]")) and low.endswith(v):
                mark = v
    return mark, " ".join(p for p in note if p).strip()


def report(out_dir: Path, tracked_path: Path | None = None) -> dict[str, Any]:
    """Read the marked sheets back and publish the rate.

    `tracked_path` is OPT-IN for the same reason it is on `collect`: the marks are Marcus's hand
    read and cannot be regenerated by running anything, and a helper that writes them as a side
    effect of being called is how the suite ate the labels the first time. Only `main` passes it.
    """
    out = Path(out_dir)
    key = json.loads((out / "scoring_key.json").read_text())
    counts = dict.fromkeys(VALUES, 0)
    unscored, rows, not_an_answer = [], [], []
    for path in sorted((out / "scoring").glob("*.md")):
        if path.name.startswith("_"):
            continue
        tid = path.stem.split("_", 1)[1]
        meta = key.get(tid, {})
        # EXCLUDED AT REPORT TIME AS WELL AS AT DRAW TIME. The first scoring pass shipped three
        # sheets that were not answers -- a dry-run placeholder, a board-approved repair line on a
        # pack that deliberately breaks the read, and an equipment claim -- and two were scored a
        # MISS, inflating the miss count by half on the one frame that carries the finding. The
        # draw now filters them, but a sheet already scored must not be counted retroactively
        # either, or the published number depends on when the sample was drawn.
        if is_deferral(meta.get("eura") or ""):
            not_an_answer.append(tid)
            continue
        mark, note = _read_mark(path.read_text())
        if mark is None:
            unscored.append(tid)
            continue
        counts[mark] += 1
        rows.append({"id": tid, "mark": mark, "note": note,
                     "frame": meta.get("frame"), "pack": meta.get("pack"), "run": meta.get("run")})
    scored = sum(counts.values())
    by_frame: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(VALUES, 0))
    for r in rows:
        by_frame[r["frame"]][r["mark"]] += 1
    (out / "scores.json").write_text(json.dumps(rows, indent=2))
    if tracked_path is not None:
        Path(tracked_path).write_text(json.dumps(rows, indent=2))
    return {
        # THE DENOMINATOR RIDES WITH THE RATE, always. A hit rate without one is the shape this
        # round has already had to correct three times.
        "scored": scored,
        "unscored": len(unscored),
        "not_an_answer": len(not_an_answer),
        "counts": counts,
        "hit_rate_match_only": round(counts["match"] / scored, 3) if scored else None,
        "hit_rate_match_or_partial": round((counts["match"] + counts["partial"]) / scored, 3) if scored else None,
        "by_frame": {k: dict(v) for k, v in sorted(by_frame.items())},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("export", "report"))
    ap.add_argument("--out", default=str(_HERE / "out"))
    ap.add_argument("-n", type=int, default=60)
    args = ap.parse_args(argv)
    result = (
        export(Path(args.out), args.n)
        if args.command == "export"
        else report(Path(args.out), tracked_path=_HERE / "scores.json")
    )
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
