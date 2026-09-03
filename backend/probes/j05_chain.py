"""J0.5 — the FULL chain: run OBSERVATION live, then THE READ on its output.

The single-stage probe holds perception fixed at an archived value, which cannot see the
upstream half of the defect. This runs both stages so the measured number is the one production
would produce: does the observation record how the garment sits, and does a break follow.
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
# What each frame's founder label actually asks for, so a hit is scored against the label and
# not against "did anything at all come back".
LABEL_TOPIC = {
    "mens_casual_office_look_18": ("pant", "trouser", "waist", "belt", "hem", "length"),
    "mens_casual_winter_office_fit_31": ("pant", "trouser", "fit", "baggy", "cuff"),
    "mens_fit_issue_after_work_fit_check_47": ("pant", "trouser", "length", "shoe", "burgundy", "colour", "color"),
    "mens_casual_does_this_combination_work_09": ("jewel", "accessor", "ring", "chain", "bracelet", "bag"),
}
FIT_WORDS = (
    "hem",
    "stack",
    "pool",
    "break",
    "waist",
    "sits",
    "sit ",
    "falls",
    "ends",
    "shoulder seam",
    "gather",
    "cuff",
    "ankle",
    "wrist",
    "high",
    "pulled",
)


async def one(frame: str, rep: int):
    from services.reasoner.phases import run_observation_room, run_verdict
    from services.reasoner.schema import SubjectBlock

    img = CACHE / frame
    image_bytes = img.read_bytes() if img.exists() else b""
    subject = SubjectBlock(subject_type="single", provenance="unknown")
    observation, _room, _floor, obs_run = await run_observation_room(image_bytes, subject)
    perception = observation if isinstance(observation, dict) else None
    fds = []
    for g in (perception or {}).get("garments") or []:
        fds.append((g.get("role"), g.get("fit_descriptors") or []))
    joined = " ".join(str(x).lower() for _, v in fds for x in v)
    obs_has_fit = any(w in joined for w in FIT_WORDS)
    raw, run = await run_verdict(image_bytes, subject, perception)
    breaks = raw.get("breaks") or []
    mech = raw.get("mechanics") or {}
    statuses = {k: (mech.get(k) or {}).get("status") for k in ("proportion", "color", "fit", "layering")}
    btxt = " ".join(f"{b.get('mechanic')} {b.get('what')}" for b in breaks).lower()
    on_label = any(t in btxt for t in LABEL_TOPIC.get(frame, ()))
    return {
        "frame": frame,
        "rep": rep,
        "obs_fit_descriptors": fds,
        "obs_records_fit": obs_has_fit,
        "breaks": breaks,
        "statuses": statuses,
        "n_breaks": len(breaks),
        "break_on_label_topic": on_label,
        "obs_ms": obs_run.latency_ms,
        "verdict_ms": run.latency_ms,
    }


async def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", default=",".join(FRAMES))
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    from dotenv import load_dotenv

    load_dotenv(_REPO / "backend" / ".env")
    rows = []
    for frame in [f for f in args.frames.split(",") if f]:
        for rep in range(1, args.reps + 1):
            try:
                r = await one(frame, rep)
            except Exception as e:
                print(f"!! {frame} r{rep}: {type(e).__name__}: {e}")
                continue
            rows.append(r)
            print(
                f"{frame[:38]:38s} r{rep}  obs_fit={r['obs_records_fit']!s:5s} "
                f"breaks={r['n_breaks']} on_label={r['break_on_label_topic']} {r['statuses']}"
            )
            for role, v in r["obs_fit_descriptors"]:
                if role in ("bottom", "footwear"):
                    print(f"     {role}: {v}")
            for b in r["breaks"]:
                print(f"     BREAK [{b.get('mechanic')}/{b.get('severity')}] {b.get('what')}")

    print(
        f"\n== n={len(rows)}  obs_records_fit {sum(r['obs_records_fit'] for r in rows)}/{len(rows)}"
        f"  any_break {sum(bool(r['n_breaks']) for r in rows)}/{len(rows)}"
        f"  on_label_break {sum(r['break_on_label_topic'] for r in rows)}/{len(rows)}"
    )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
