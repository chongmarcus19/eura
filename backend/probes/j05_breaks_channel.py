"""J0.5 — why is `breaks` empty on every artifact in the archive?

Runs the VERDICT phase live against a cached labelled frame and prints the RAW model JSON
before `_map_verdict_block` touches it. That is the only way to tell three hypotheses apart:

  1. the model emits `breaks` and the mapper drops it        -> raw has breaks, artifact does not
  2. the model never emits the key at all                    -> raw has no `breaks` key
  3. the model emits `breaks: []` because it never qualifies -> raw has breaks == []

Hypothesis 3 is the one that matters, because it means the severity criterion is unreachable
rather than mis-wired, and no amount of parse-fixing moves it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

FRAMES = (
    "mens_casual_office_look_18",
    "mens_casual_winter_office_fit_31",
    "mens_fit_issue_after_work_fit_check_47",
    "mens_casual_does_this_combination_work_09",
)
CACHE = _REPO / "backend" / "data" / "_verdict_photo_cache"


def _archived(frame: str):
    """A real archived artifact for this frame -> its perception + subject, so the live call
    gets the same inputs production gave it rather than a hand-built stub."""
    for rj in sorted((_REPO / "harness" / "runs").glob("*/run.json")):
        try:
            doc = json.loads(rj.read_text())
        except Exception:
            continue
        for t in doc.get("turns") or []:
            if (t.get("verdict_photo") or "") != frame:
                continue
            v = t.get("verdict")
            if isinstance(v, dict) and v.get("perception"):
                return v
    return None


async def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", default=",".join(FRAMES))
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--out", default=str(_REPO / "evals" / "j05_breaks_raw.json"))
    ap.add_argument(
        "--no-perception",
        action="store_true",
        help="pass perception=None -- does the handrail suppress the break, or the rules?",
    )
    ap.add_argument(
        "--fit-hint",
        action="store_true",
        help="add a REAL fit observation to the bottom garment's fit_descriptors, so the "
        "verdict is judging a handrail that saw the thing the founder labelled",
    )
    args = ap.parse_args(argv)

    from dotenv import load_dotenv

    load_dotenv(_REPO / "backend" / ".env")
    from services.reasoner.phases import run_verdict
    from services.reasoner.schema import SubjectBlock

    rows = []
    for frame in [f for f in args.frames.split(",") if f]:
        art = _archived(frame)
        if art is None:
            print(f"!! {frame}: no archived artifact with a perception")
            continue
        img = CACHE / frame
        image_bytes = img.read_bytes() if img.exists() else b""
        subj_raw = art.get("subject") or {}
        subject = (
            SubjectBlock(**{k: v for k, v in subj_raw.items() if k in SubjectBlock.__dataclass_fields__})
            if hasattr(SubjectBlock, "__dataclass_fields__")
            else SubjectBlock()
        )
        for rep in range(1, args.reps + 1):
            perception = art.get("perception")
            if args.fit_hint and isinstance(perception, dict):
                import copy

                perception = copy.deepcopy(perception)
                for g in perception.get("garments") or []:
                    if g.get("role") == "bottom":
                        g["fit_descriptors"] = [
                            *(g.get("fit_descriptors") or []),
                            "hem stacking over the shoe",
                            "worn pulled up high at the waist",
                        ]
            if args.no_perception:
                perception = None
            raw, run = await run_verdict(image_bytes, subject, perception)
            has = "breaks" in raw
            brk = raw.get("breaks")
            mech = raw.get("mechanics") or {}
            statuses = {k: (mech.get(k) or {}).get("status") for k in ("proportion", "color", "fit", "layering")}
            print(f"\n=== {frame} r{rep}  ({run.model}, {run.latency_ms}ms, out={run.tokens_out})")
            print(f"  key present : {has}")
            print(f"  breaks      : {json.dumps(brk)[:400] if has else '<KEY ABSENT>'}")
            print(f"  statuses    : {statuses}")
            print(f"  top-level   : {sorted(raw.keys())}")
            rows.append(
                {
                    "frame": frame,
                    "rep": rep,
                    "key_present": has,
                    "breaks": brk,
                    "statuses": statuses,
                    "keys": sorted(raw.keys()),
                    "tokens_out": run.tokens_out,
                    "model": run.model,
                }
            )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(rows, indent=1))
    print(f"\nwrote {args.out}  ({len(rows)} calls)")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
