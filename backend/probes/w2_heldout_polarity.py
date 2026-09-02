"""W2 — does the fix GENERALISE, or does it only close the cases that generated it.

WHY THIS EXISTS, AND IT IS A CONCESSION. The spec's argument against four negation patterns
was that each is a patch with no general solution behind it. W2 found the predicate
vocabulary already built -- a real scope reduction -- and then fixed the polarity with three
prompt rules aimed at three utterance shapes, exited by fixtures covering those same three
shapes. That is patching, relocated from a regex to a `gpt-4o-mini` prompt. It is probably
the right call, because a model generalises across phrasings in a way a regex cannot, but
"probably" is a measurement and not a claim.

THE SET IS MINED FROM UTTERANCES NOBODY WROTE A RULE AGAINST. Three polarity classes, keyed
off how a user actually opens the sentence rather than off anything in the prompt:

  gap      "i don't own a field jacket actually" / "what would i need to buy"
  shift    "actually forget colour, what about fit" / "ok what about the trousers"
  dislike  "i'm not into charcoal trousers"

Both arms run over the same utterances -- flag off is today's extraction, flag on is W2 --
so the delta is the fix and not the population. Scored BY HAND afterwards; there is no
autolabel here for the same reason `blind_review` gives.

  backend/.venv311/bin/python -m probes.w2_heldout_polarity --n 40 --out <dir>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

_GAP = re.compile(
    r"\b(?:i need|i'm missing|im missing|i don'?t have|i lack|i could do with"
    r"|i haven'?t got|need to get|don'?t own)\b",
    re.I,
)
_SHIFT = re.compile(
    r"\b(?:forget|never\s*mind|nevermind|skip)\s+(?:that|it|those|the|them)\b"
    r"|\bwhat about\b|\bhow about\b",
    re.I,
)
_DISLIKE = re.compile(r"\b(?:i don'?t wear|i hate|i never wear|not into|can'?t stand|i avoid)\b", re.I)
_CLASSES = (("gap", _GAP), ("shift", _SHIFT), ("dislike", _DISLIKE))


def mine(runs_dir: Path) -> list[dict]:
    """Every polarity-bearing user utterance in the archive, deduplicated on its text.

    Deduplicated because the packs repeat: 125 raw `shift` hits collapse to far fewer
    distinct sentences, and scoring the same sentence nine times would weight one phrasing
    as though it were nine independent pieces of evidence.
    """
    seen: set[str] = set()
    out: list[dict] = []
    for d in sorted(runs_dir.iterdir()):
        rj = d / "run.json"
        if not rj.exists():
            continue
        try:
            j = json.load(open(rj))
        except Exception:  # noqa: BLE001
            continue
        for t in j.get("turns") or []:
            said = (t.get("said") or "").strip()
            key = said.lower()
            if not said or key in seen:
                continue
            for name, rx in _CLASSES:
                if rx.search(said):
                    seen.add(key)
                    out.append({"cls": name, "said": said, "run": d.name, "n": t.get("n")})
                    break
    return out


def draw(rows: list[dict], n: int) -> list[dict]:
    """Round-robin across the three classes so a rare class is not swamped by a common one.

    `dislike` has two instances in the whole archive. A proportional sample would contain
    zero of them and the report would silently be about the other two classes.
    """
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r["cls"], []).append(r)
    for v in by.values():
        v.sort(key=lambda r: (r["run"], r["n"] or 0))
    picked: list[dict] = []
    depth = 0
    while len(picked) < n and any(depth < len(v) for v in by.values()):
        for cls in sorted(by):
            if depth < len(by[cls]) and len(picked) < n:
                picked.append(by[cls][depth])
        depth += 1
    return picked


async def run_arm(rows: list[dict], on: bool) -> list[dict]:
    from controller.item_extractor import LAST_EXTRACTION, extract_items
    from controller.item_state import state_summary

    os.environ["EURA_W2_CORRECTION_PREDICATES"] = "1" if on else "0"
    out = []
    for i, r in enumerate(rows, 1):
        try:
            items = await extract_items(r["said"], turn=1)
        except Exception as e:  # noqa: BLE001 — a failed call is a row, not a crash
            out.append({**r, "error": repr(e)})
            continue
        sm = state_summary({it.key: it for it in (items or [])})
        out.append(
            {
                **r,
                "owns": sm.get("owns"),
                "not_owned": sm.get("not_owned"),
                "rejected": sm.get("rejected"),
                "general_dislikes": sm.get("general_dislikes"),
                "durable_rejections": [it.name for it in (items or []) if it.rejection_scope == "durable"],
                "counters": {k: LAST_EXTRACTION.get(k) for k in ("stated_gaps", "topic_shifts", "family_dislikes")},
            }
        )
        print(f"  {'ON ' if on else 'OFF'} {i}/{len(rows)}", file=sys.stderr)
    return out


async def main_async(args) -> int:
    rows = draw(mine(Path(args.runs)), args.n)
    off = await run_arm(rows, on=False)
    on = await run_arm(rows, on=True)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "heldout.json").write_text(json.dumps({"off": off, "on": on}, indent=1))

    # THE ONE NUMBER THIS PROBE MAY REPORT WITHOUT A HAND. Everything else is for a human:
    # whether a row is CORRECT is a judgment, and an autolabel here would put an instrument
    # of unestablished construct validity under W2's exit.
    moved = sum(
        1
        for a, b in zip(off, on)
        if {k: a.get(k) for k in ("owns", "not_owned", "rejected", "general_dislikes", "durable_rejections")}
        != {k: b.get(k) for k in ("owns", "not_owned", "rejected", "general_dislikes", "durable_rejections")}
    )
    print(
        json.dumps(
            {
                "n": len(rows),
                "by_class": {c: sum(1 for r in rows if r["cls"] == c) for c, _ in _CLASSES},
                "rows_whose_state_changed": moved,
                "written": str(out / "heldout.json"),
                "note": "polarity correctness is HAND-SCORED from heldout.json; this probe does not label it",
            },
            indent=1,
        )
    )
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=str(_REPO / "harness" / "runs"))
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--out", default=str(_REPO / "evals" / "w2_heldout"))
    return asyncio.run(main_async(ap.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
