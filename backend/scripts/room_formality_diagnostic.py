"""Does the merged ROOM catch a FORMALITY miss, or only a weather one? (board #573)

WHY THIS EXISTS. Merge 1 made THE ROOM grade one step harder on two cases — and BOTH were
black_tank, and BOTH were WEATHER mismatches. The defect CD actually wants fixed is FORMALITY: at
#566 THE ROOM passed biz_casul at "a job interview at a bank" (white shirt, navy trousers, no
jacket, no tie) while its own context_used said the setting expects business or business-formal
dress. It named the floor and did not apply it.

So the question the divergence report could not answer:

  merged flags the bank interview   -> the merge fixed the headline defect for free, and the
                                       harder grade is the correction rather than a cost.
  merged still passes it            -> WORSE than the reported finding: the vividness effect
                                       hardens weather judgement but not formality judgement, so
                                       the shift is UNEVEN, and the ROOM matrix needs RE-RUNNING
                                       rather than re-baselining.

The control matters as much as the defect case: business casual office must stay `on`. A merge that
flags everything is not a fix, it is a stuck needle.

Run:  python -m scripts.room_formality_diagnostic [--runs 3]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

CASES = [
    ("biz_casul", "a job interview at a bank", "THE #566 DEFECT CASE — must flag"),
    ("biz_casul", "a business casual office", "KNOWN-GOOD CONTROL — must stay on"),
    ("kango_fit", "a corporate office", "second formality miss (#557 matrix)"),
]


def _load(name: str) -> bytes:
    for f in (_BACKEND / "data/clothing_images").iterdir():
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
        situational_context=[],
    )


async def _merged(image: bytes, occasion: str) -> dict:
    from services.reasoner import phases

    _obs, room, run = await phases.run_observation_room(image, _subject(occasion))
    return {**(room or {}), "_ms": run.latency_ms}


async def _unmerged(image: bytes, occasion: str) -> dict:
    """The pre-merge chain, run live rather than quoted from #566 — the same protocol as the
    divergence pairs, so the two arms are comparable to each other and not to a memory."""
    from services.reasoner import phases

    obs, orun = await phases.run_perception(image, _subject(occasion))
    room, srun = await phases.run_situation(obs, occasion, None, [], None)
    return {**room, "_ms": orun.latency_ms + srun.latency_ms}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()

    rows: list[dict] = []
    for photo, occasion, note in CASES:
        image = _load(photo)
        print(f"\n=== {photo} + {occasion!r}  ({note}) ===", flush=True)
        for arm, fn in (("merged", _merged), ("unmerged", _unmerged)):
            for i in range(args.runs):
                r = await fn(image, occasion)
                rows.append({"photo": photo, "occasion": occasion, "arm": arm, "run": i + 1, **r})
                print(
                    f"  {arm:9s} run{i + 1}  fit={r.get('occasion_fit'):11s} "
                    f"needs_clar={bool(r.get('needs_clarification'))!s:5s} {r['_ms']:6d}ms",
                    flush=True,
                )
                print(f"             clashes = {(r.get('what_clashes') or '')[:100]!r}", flush=True)
                print(f"             bridge  = {(r.get('bridge') or '')[:100]!r}", flush=True)
                print(f"             ctx_used= {(r.get('context_used') or '')[:100]!r}", flush=True)

    print("\n=== SUMMARY ===")
    for photo, occasion, note in CASES:
        for arm in ("merged", "unmerged"):
            fits = [
                r["occasion_fit"] for r in rows if r["photo"] == photo and r["occasion"] == occasion and r["arm"] == arm
            ]
            ctx = sum(
                1
                for r in rows
                if r["photo"] == photo
                and r["occasion"] == occasion
                and r["arm"] == arm
                and (r.get("context_used") or "").strip()
            )
            print(f"{photo:11s} {occasion:26s} {arm:9s} {fits}  context_used {ctx}/{len(fits)}")
        print(f"{'':11s} {note}")

    out = _BACKEND / "evals/reasoner/room_formality_diagnostic.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"\nraw rows -> {out}")


if __name__ == "__main__":
    asyncio.run(main())
