"""Step 0 of the #568 topology change (board #570/#571): measure the CURRENT topology.

The before/after comparison has to be against numbers taken THIS WEEK, not #552's single 80s_fit
run — THE READ's own run-to-run variance (10.6-18.8s) is larger than most of the savings being
argued about, so a one-sample baseline cannot support a claim either way (the lesson from #566:
judge latency on a range, never one sample).

Reports the two numbers that matter separately, per CD's #571 ruling:
  PREWARM        max(READ, OBSERVATION+ROOM) + TASTE — what inspect_call measures today, i.e. how
                 long until the verdict is READY. This is the race against the user's next beat.
  USER-PERCEIVED not measured here: COACHING is a live-path call in rating_handlers and needs a
                 real turn. Merge 2 moves work across that line, so the gate run measures it; this
                 baseline pins the prewarm half only, and says so rather than implying coverage.

Run:  python -m scripts.topology_baseline [--runs 3] [--user-id UUID]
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

# The three gate photos (#568 Test 4), with the occasion each one is tested at in the ROOM matrix.
# An occasion is passed on purpose: with none, run_ab SKIPS the situation call entirely and the
# baseline would measure a topology that is not the one being changed.
PHOTOS = [
    ("80s_fit", "concert with friends"),
    ("biz_casul", "business casual office"),
    ("kango_fit", "gallery opening"),
]

OLD_MONEY = "5106dc43-4216-57e4-a3cb-68843862a89e"


def _load(name: str) -> bytes:
    base = _BACKEND / "data/clothing_images"
    for f in base.iterdir():
        if f.stem.lower() == name.lower():
            return f.read_bytes()
    raise FileNotFoundError(f"no image {name!r} in {base}")


async def _one(image: bytes, occasion: str, user_id: str) -> dict:
    from services.reasoner import run_ab, run_c
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        raw_ref=RawRef(),
    )
    t0 = time.monotonic()
    ab = await run_ab(image, subject)
    ab_ms = int((time.monotonic() - t0) * 1000)
    art = await run_c(ab, session_id="baseline", turn_index=0, base_subject=subject, user_id=user_id)
    total_ms = int((time.monotonic() - t0) * 1000)

    phase = {r.phase: r.latency_ms for r in art.phase_runs}
    return {
        "observation_ms": phase.get("perception", 0),
        "read_ms": phase.get("verdict", 0),
        "room_ms": phase.get("situation", 0),
        "taste_ms": phase.get("fit", 0),
        # Thread B is a SERIAL CHAIN today (OBSERVATION then ROOM) — this is the number merge 1
        # removes a round trip from, so it is reported as its own line rather than as two.
        "thread_b_ms": phase.get("perception", 0) + phase.get("situation", 0),
        "ab_wall_ms": ab_ms,
        "prewarm_wall_ms": total_ms,
        "disposition": art.derived.disposition,
        "breaks": len(art.verdict_block.breaks if art.verdict_block else []),
        "occasion_fit": art.situation_block.occasion_fit if art.situation_block else None,
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--user-id", default=OLD_MONEY)
    args = ap.parse_args()

    rows: list[dict] = []
    for name, occasion in PHOTOS:
        image = _load(name)
        for i in range(args.runs):
            try:
                r = await _one(image, occasion, args.user_id)
            except Exception as e:  # a failed run is DATA, not a crash — record and continue
                print(f"  {name} run {i + 1}: FAILED {type(e).__name__}: {e}", flush=True)
                rows.append({"photo": name, "run": i + 1, "error": f"{type(e).__name__}: {e}"})
                continue
            r.update(photo=name, run=i + 1, occasion=occasion)
            rows.append(r)
            print(
                f"  {name} run {i + 1}: prewarm={r['prewarm_wall_ms'] / 1000:.1f}s | "
                f"obs={r['observation_ms']}ms read={r['read_ms']}ms room={r['room_ms']}ms "
                f"threadB={r['thread_b_ms']}ms taste={r['taste_ms']}ms | "
                f"call={r['disposition']} breaks={r['breaks']} fit={r['occasion_fit']}",
                flush=True,
            )

    ok = [r for r in rows if "error" not in r]
    print("\n=== BASELINE, CURRENT TOPOLOGY ===")
    if not ok:
        print("no successful runs")
    else:

        def stat(key: str) -> str:
            vals = sorted(r[key] for r in ok)
            p95 = vals[min(len(vals) - 1, round(0.95 * (len(vals) - 1)))]
            return f"median {statistics.median(vals) / 1000:.1f}s | min {vals[0] / 1000:.1f}s | max {vals[-1] / 1000:.1f}s | p95 {p95 / 1000:.1f}s"

        for key, label in (
            ("prewarm_wall_ms", "PREWARM WALL (the gate number)"),
            ("read_ms", "THE READ (the pole)"),
            ("thread_b_ms", "THREAD B: OBSERVATION+ROOM (merge 1 target)"),
            ("observation_ms", "  OBSERVATION"),
            ("room_ms", "  THE ROOM"),
            ("taste_ms", "THE TASTE (merge 2 moves this onto the user clock)"),
        ):
            print(f"{label:52s} {stat(key)}")
        print(f"\nn={len(ok)} successful of {len(rows)}")

    out = _BACKEND / "evals/reasoner/topology_baseline.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"raw rows -> {out}")


if __name__ == "__main__":
    asyncio.run(main())
