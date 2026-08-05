"""THREAD B, three arms, one sitting — board #571 merge 1.

WHY THIS EXISTS. The first live run of the merged call came back at 11.9s median against a 5.7s
serial baseline taken twenty minutes earlier. Two explanations fit that: the merge is a regression,
or the API was slower at 5pm than at 4pm. THE READ — which merge 1 does not touch at all — had also
drifted 8.4s -> 12.1s between those runs, which is exactly the shape of the second explanation and
exactly why a before/after taken at different times cannot settle it.

So all three arms run INTERLEAVED, in one sitting, on the same photos:
  serial_pre     OBSERVATION (gpt-4o) -> THE ROOM (Sonnet), the pre-merge chain
  merged_sonnet  the merged call on Sonnet, as ruled at #571
  merged_4o      the merged call on gpt-4o, the model that was already doing the vision half

Reports latency AND the room read, because the model that wins on speed still has to produce the
same occasion_fit — a faster Thread B that grades the room differently is not a latency win, it is
an unreviewed change to the layer we are about to calibrate.

Run:  python -m scripts.thread_b_bakeoff [--runs 3]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

PHOTOS = [
    ("80s_fit", "concert with friends"),
    ("biz_casul", "business casual office"),
    ("kango_fit", "gallery opening"),
]

ARMS = ("serial_pre", "merged_sonnet", "merged_4o")


def _load(name: str) -> bytes:
    base = _BACKEND / "data/clothing_images"
    for f in base.iterdir():
        if f.stem.lower() == name.lower():
            return f.read_bytes()
    raise FileNotFoundError(name)


def _subject(occasion: str):
    from services.reasoner.schema import RawRef, SubjectBlock

    return SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        raw_ref=RawRef(),
        situational_context=["meeting a couple of friends there around 7"],
    )


async def _arm(arm: str, image: bytes, occasion: str) -> dict:
    from services.reasoner import phases

    subject = _subject(occasion)
    t0 = time.monotonic()
    if arm == "serial_pre":
        obs, _run = await phases.run_perception(image, subject)
        room, _srun = await phases.run_situation(
            obs, subject.occasion, subject.weather, subject.situational_context, subject.setting_facts
        )
    else:
        model = "claude-sonnet-4-6" if arm == "merged_sonnet" else "gpt-4o"
        obs, room, _run = await phases.run_observation_room(image, subject, model)
    ms = int((time.monotonic() - t0) * 1000)

    garments = [f"{g.get('role')}:{g.get('description')}" for g in (obs.get("garments") or []) if isinstance(g, dict)]
    return {
        "arm": arm,
        "thread_b_ms": ms,
        "occasion_fit": (room or {}).get("occasion_fit"),
        "context_used": (room or {}).get("context_used", ""),
        "what_clashes": (room or {}).get("what_clashes", ""),
        "garment_count": len(garments),
        "garments": garments,
        "read_confidence": ((obs.get("framing") or {}).get("read_confidence")),
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()

    rows: list[dict] = []
    for run in range(args.runs):
        for name, occasion in PHOTOS:
            image = _load(name)
            for arm in ARMS:  # interleaved: any API drift hits all three arms alike
                try:
                    r = await _arm(arm, image, occasion)
                except Exception as e:
                    print(f"  {name:10s} {arm:14s} FAILED {type(e).__name__}: {e}", flush=True)
                    rows.append({"photo": name, "run": run + 1, "arm": arm, "error": str(e)})
                    continue
                r.update(photo=name, run=run + 1, occasion=occasion)
                rows.append(r)
                print(
                    f"  {name:10s} {arm:14s} {r['thread_b_ms'] / 1000:5.1f}s | fit={r['occasion_fit']:11s} "
                    f"| garments={r['garment_count']} conf={r['read_confidence']} "
                    f"| ctx={r['context_used'][:44]!r}",
                    flush=True,
                )

    print("\n=== THREAD B, BY ARM ===")
    for arm in ARMS:
        vals = sorted(r["thread_b_ms"] for r in rows if r.get("arm") == arm and "error" not in r)
        if not vals:
            print(f"{arm:14s} no successful runs")
            continue
        fits = [r["occasion_fit"] for r in rows if r.get("arm") == arm and "error" not in r]
        ctx = sum(1 for r in rows if r.get("arm") == arm and (r.get("context_used") or "").strip())
        print(
            f"{arm:14s} median {statistics.median(vals) / 1000:5.1f}s | min {vals[0] / 1000:4.1f}s | "
            f"max {vals[-1] / 1000:5.1f}s | fits={dict((f, fits.count(f)) for f in set(fits))} | "
            f"context_used non-empty {ctx}/{len(vals)}"
        )

    out = _BACKEND / "evals/reasoner/thread_b_bakeoff.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"\nraw rows -> {out}")


if __name__ == "__main__":
    asyncio.run(main())
