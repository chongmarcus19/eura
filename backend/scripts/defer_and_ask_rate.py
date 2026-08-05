"""Does THE ROOM still ASK instead of committing? (board #581 §5)

WHAT DEFER-AND-ASK IS. When the stated occasion is ambiguous ACROSS FORMALITY LEVELS and the outfit
is right for one reading and wrong for another — green_linen at "a night out" is the canonical case
from #467c: perfect at a beach bar, underdressed at a cocktail lounge — THE ROOM is supposed to set
occasion_fit='conditional' and needs_clarification=True rather than pick a side. The controller then
asks the venue question (_venue_clarification_gate) and re-runs against the refined occasion.

WHY IT IS MEASURED HERE. Merge 1 took black_tank + "a dinner date" from conditional 3/3 to
borderline 5/5 with needs_clarification FALSE 5/5. CD ruled that is a CAPABILITY loss rather than a
threshold move — a threshold that shifted would show FEWER conditionals, not zero — and predicted at
#581 §5 that floor_requires may restore it on its own, because an unmet requirement is a concrete
thing to ask ABOUT rather than a vague sense of not knowing.

That prediction is falsifiable and this is what falsifies or confirms it. The BEFORE arm is captured
on the layer as it stands, BEFORE the recalibration is built — a before-arm reconstructed afterwards
is not a measurement, it is a memory.

Run:  python -m scripts.defer_and_ask_rate --label before   (pre-recalibration)
      python -m scripts.defer_and_ask_rate --label after    (post floor_requires)
      python -m scripts.defer_and_ask_rate --compare
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_OUT = _BACKEND / "evals/reasoner"

# Cases where the honest answer is "it depends", and one control where it is not.
CASES = [
    ("green_linen", "a night out", "THE #467c CANONICAL CASE — beach bar yes, cocktail lounge no"),
    ("black_tank", "a dinner date", "merge 1 took this from conditional 3/3 to borderline 5/5"),
    ("biz_casul", "a night out", "ambiguous across formality levels"),
    ("80s_fit", "a night out", "ambiguous across formality levels"),
    ("biz_casul", "the office", "WORK + no occupation on file — rule 10's genuine conditional"),
    ("biz_casul", "a business casual office", "CONTROL — unambiguous, must NOT ask"),
]


def _load(name: str) -> bytes:
    for f in (_BACKEND / "data/clothing_images").iterdir():
        if f.stem.lower() == name.lower():
            return f.read_bytes()
    raise FileNotFoundError(name)


async def _run(photo: str, occasion: str) -> dict:
    from services.reasoner import phases
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        raw_ref=RawRef(),
        situational_context=[],
    )
    # THROUGH THE FLOOR PATH, or the after-arm would measure a layer that is not the one shipping.
    # floor is None for every room below business_formal under the #593 gate, which is itself part
    # of what this measures.
    from services.reasoner.pipeline import _map_situation_block, apply_floor

    floor, _fr = await phases.run_floor(occasion, None)
    _obs, room, checks, _run_ = await phases.run_observation_room(_load(photo), subject, floor=floor)
    if room is not None:
        sit = apply_floor(_map_situation_block(room), floor, checks)
        room = {
            **room,
            "occasion_fit": sit.occasion_fit,
            "needs_clarification": sit.needs_clarification,
            "hinges_on": sit.hinges_on,
            "clarifying_question": sit.clarifying_question,
        }
    room = room or {}
    return {
        "photo": photo,
        "occasion": occasion,
        "occasion_fit": room.get("occasion_fit"),
        "needs_clarification": bool(room.get("needs_clarification")),
        "hinges_on": room.get("hinges_on", ""),
        "clarifying_question": room.get("clarifying_question", ""),
    }


async def measure(label: str, runs: int) -> None:
    rows: list[dict] = []
    for photo, occasion, note in CASES:
        print(f"\n{photo} + {occasion!r}   ({note})", flush=True)
        for i in range(runs):
            r = await _run(photo, occasion)
            r.update(run=i + 1, label=label)
            rows.append(r)
            print(
                f"   fit={r['occasion_fit']:11s} asks={r['needs_clarification']!s:5s} "
                f"hinges={r['hinges_on'][:28]!r} q={r['clarifying_question'][:44]!r}",
                flush=True,
            )
    asked = sum(1 for r in rows if r["needs_clarification"])
    cond = sum(1 for r in rows if r["occasion_fit"] == "conditional")
    print(f"\n[{label}] needs_clarification {asked}/{len(rows)} | occasion_fit=conditional {cond}/{len(rows)}")
    (_OUT / f"defer_and_ask_{label}.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"-> evals/reasoner/defer_and_ask_{label}.json")


def compare() -> None:
    before = json.loads((_OUT / "defer_and_ask_before.json").read_text(encoding="utf-8"))
    after = json.loads((_OUT / "defer_and_ask_after.json").read_text(encoding="utf-8"))

    print(f"{'case':44s} {'BEFORE asks/fit':30s} {'AFTER asks/fit':30s}")
    for photo, occasion, _note in CASES:

        def rows(src, photo=photo, occasion=occasion):
            return [r for r in src if r["photo"] == photo and r["occasion"] == occasion]

        def fmt(rs):
            a = sum(1 for r in rs if r["needs_clarification"])
            return f"asks {a}/{len(rs)}  {dict(Counter(r['occasion_fit'] for r in rs))}"

        print(f"{photo + ' + ' + occasion:44s} {fmt(rows(before)):30s} {fmt(rows(after)):30s}")

    for name, rs in (("BEFORE", before), ("AFTER", after)):
        asked = sum(1 for r in rs if r["needs_clarification"])
        print(f"\n{name}: needs_clarification {asked}/{len(rs)}")
    print("\nCD's #581 §5 prediction: floor_requires gives needs_clarification something concrete to")
    print("fire on, so the rate should RECOVER without a direct fix. If it is still ~0, defer-and-ask")
    print("becomes its own task and the confidence hypothesis is next.")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", choices=["before", "after"])
    ap.add_argument("--runs", type=int, default=4)
    ap.add_argument("--compare", action="store_true")
    args = ap.parse_args()
    if args.compare:
        compare()
    else:
        await measure(args.label, args.runs)


if __name__ == "__main__":
    asyncio.run(main())
