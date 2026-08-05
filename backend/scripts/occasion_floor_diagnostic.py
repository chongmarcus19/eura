"""Is the absence signal already being computed and thrown away? (board #579)

THE QUESTION. THE READ emits `occasion_floor` every turn — a pass/fail gate on FORMALITY, per
FLOOR_BUCKETS — and it reaches THE TASTE, which uses it to reach `direct` on its own. THE ROOM
emits `occasion_fit` from a different call, and at #574 we established THE ROOM is absence-blind:
it passed biz_casul at a bank interview because nothing in frame reads wrong, the miss being a
MISSING jacket and tie.

So: does THE READ's floor resolve FAIL on the same turn THE ROOM says `on`?

  YES -> the recalibration is PLUMBING, not a prompt change. derive_disposition already receives a
         signal we compute and discard, THE ROOM needs no third emit block, and Thread B's headroom
         stays unspent. It would also explain the whole #574 pattern: two layers reason about
         occasion, one can see absence and one cannot, and the disposition reads the blind one.
  NO  -> both layers are absence-blind and floor_requires goes into THE ROOM as specced.

Both blocks come from ONE run_ab per row, so THE READ and THE ROOM are answering about the same
photo on the same turn — comparing two separate runs would let model variance masquerade as a
disagreement between layers.

Raw blocks are printed verbatim (#579: "I want to see the field, not your read of it").

Run:  python -m scripts.occasion_floor_diagnostic [--runs 3]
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
    ("biz_casul", "a job interview at a bank", "THE #566/#574 DEFECT CASE"),
    ("biz_casul", "a business casual office", "CONTROL — floor should PASS"),
    ("kango_fit", "a corporate office", "second formality miss (#557)"),
]


def _load(name: str) -> bytes:
    for f in (_BACKEND / "data/clothing_images").iterdir():
        if f.stem.lower() == name.lower():
            return f.read_bytes()
    raise FileNotFoundError(name)


async def _one(image: bytes, occasion: str) -> dict:
    from services.reasoner import run_ab
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        raw_ref=RawRef(),
        situational_context=[],
    )
    ab = await run_ab(image, subject)
    return {
        # RAW, straight off the model — not the mapped dataclass, so a mapper default cannot
        # disguise what THE READ actually emitted.
        "read_occasion_floor_RAW": ab.verdict_d.get("occasion_floor"),
        "read_occasion_read": ab.verdict_d.get("occasion_read"),
        "read_floor_after_mapping": {
            "resolved": ab.verdict.occasion_floor.resolved,
            "for_occasion": ab.verdict.occasion_floor.for_occasion,
            "conditional": ab.verdict.occasion_floor.conditional,
        },
        "room_occasion_fit": ab.situation.occasion_fit,
        "room_what_clashes": ab.situation.what_clashes,
        "room_context_used": ab.situation.context_used,
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()

    rows: list[dict] = []
    for photo, occasion, note in CASES:
        image = _load(photo)
        print(f"\n{'=' * 78}\n{photo} + {occasion!r}   ({note})\n{'=' * 78}", flush=True)
        for i in range(args.runs):
            r = await _one(image, occasion)
            rows.append({"photo": photo, "occasion": occasion, "run": i + 1, **r})
            print(f"\n--- run {i + 1} ---", flush=True)
            print(f"THE READ  occasion_floor (raw) : {json.dumps(r['read_occasion_floor_RAW'])}", flush=True)
            print(f"THE READ  occasion_floor (mapped): {json.dumps(r['read_floor_after_mapping'])}", flush=True)
            print(f"THE READ  occasion_read        : {(r['read_occasion_read'] or '')[:150]!r}", flush=True)
            print(f"THE ROOM  occasion_fit         : {r['room_occasion_fit']!r}", flush=True)
            print(f"THE ROOM  what_clashes         : {(r['room_what_clashes'] or '')[:150]!r}", flush=True)
            print(f"THE ROOM  context_used         : {(r['room_context_used'] or '')[:150]!r}", flush=True)

    print(f"\n{'=' * 78}\nTHE ANSWER\n{'=' * 78}")
    for photo, occasion, note in CASES:
        mine = [r for r in rows if r["photo"] == photo and r["occasion"] == occasion]
        floors = [r["read_floor_after_mapping"]["resolved"] for r in mine]
        fits = [r["room_occasion_fit"] for r in mine]
        disagree = sum(1 for f, s in zip(floors, fits) if f == "fail" and s == "on")
        print(f"{photo:11s} {occasion:26s} READ floor={floors}  ROOM fit={fits}")
        print(f"{'':11s} floor FAIL while room says ON: {disagree}/{len(mine)}   ({note})")

    out = _BACKEND / "evals/reasoner/occasion_floor_diagnostic.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"\nraw rows -> {out}")


if __name__ == "__main__":
    asyncio.run(main())
