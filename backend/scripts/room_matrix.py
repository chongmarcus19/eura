"""THE ROOM MATRIX — #557 area 1, captured against whatever layer it is run on (board #591 §4).

WHY IT EXISTS. #566's partial results were measured on the UNMERGED layer and have been stale since
merge 1 landed — the layer they describe has not existed since. The four-area plan has never been
run against what is on main. And the moment the floor layer merges, the pre-floor measurement is
unrecoverable, exactly as it was for defer-and-ask, where capturing the before-arm first is what
caught a claim I had overgeneralised from one case.

So this runs on BOTH arms, and it is deliberately written to work unchanged on main and on the
floor branch: it calls run_observation_room through a length-agnostic unpack (the signature gained
a floor_check slot on the branch) and applies the floor only if this checkout has one. Same script,
same cases, same protocol — the two arms are comparable rather than merely adjacent.

THE ROOM, NOT THE WHOLE PIPELINE. THE READ is 60-65% of the wall clock and is out of scope for the
recalibration (#591 §7), so skipping it makes the matrix ~4s a case instead of ~15s and measures
exactly the layer under test.

Run:  python -m scripts.room_matrix --label main_before
      python -m scripts.room_matrix --label floor_after
      python -m scripts.room_matrix --compare main_before floor_after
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

# (photo, occasion, weather, said, expectation) — #557 area 1 verbatim, plus its weather and said
# blocks. `expect` is what the plan PREDICTED, recorded so a row can disagree with the plan and
# that disagreement is visible rather than smoothed over.
CASES: list[tuple[str, str, str | None, list[str], str]] = [
    # the pass/fail pairs
    ("biz_casul", "a business casual office", None, [], "pass"),
    ("biz_casul", "a black tie gala", None, [], "fail"),
    ("80s_fit", "a concert with friends", None, [], "pass"),
    ("80s_fit", "a job interview at a bank", None, [], "fail"),
    ("black_tank", "errands", None, [], "pass"),
    ("black_tank", "a dinner date", None, [], "fail"),
    ("kango_fit", "a gallery opening", None, [], "pass"),
    ("kango_fit", "a corporate office", None, [], "fail"),
    ("tuxedo", "a black tie gala", None, [], "pass"),
    ("tuxedo", "a casual beach hangout", None, [], "fail"),
    # weather
    ("black_tank", "errands", "30F", [], "weather flag"),
    ("kango_fit", "a gallery opening", "95F", [], "weather flag"),
    ("biz_casul", "a work day", "30F and windy", [], "weather flag"),
    # said — graded on context_used, never on occasion_fit (#566: said REINFORCES, it does not flip)
    ("biz_casul", "a work day", None, ["I want to look more casual today"], "said registers"),
    ("biz_casul", "a work day", None, ["I need to impress my boss today"], "said registers"),
    ("80s_fit", "a night out", None, ["going to a conservative office thing first"], "said registers"),
    ("80s_fit", "a night out", None, ["it's a party, should be loud"], "said registers"),
]


def _load(name: str) -> bytes:
    for f in (_BACKEND / "data/clothing_images").iterdir():
        if f.stem.lower() == name.lower():
            return f.read_bytes()
    raise FileNotFoundError(name)


async def _one(photo: str, occasion: str, weather: str | None, said: list[str]) -> dict:
    from services.reasoner import phases
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        weather=weather,
        raw_ref=RawRef(),
        situational_context=list(said),
    )

    # Apply the floor ONLY where this checkout has one. On main there is no run_floor and the whole
    # block is skipped, which is precisely the difference the two arms are measuring.
    floor = None
    kwargs = {}
    if hasattr(phases, "run_floor"):
        floor, _fr = await phases.run_floor(occasion, None)
        kwargs["floor"] = floor

    res = await phases.run_observation_room(_load(photo), subject, **kwargs)
    room = res[1] or {}
    checks = res[2] if len(res) > 3 else []

    if floor is not None and checks:
        from services.reasoner.pipeline import _map_situation_block, apply_floor

        sit = apply_floor(_map_situation_block(room), floor, checks)
        room = {
            **room,
            "occasion_fit": sit.occasion_fit,
            "needs_clarification": sit.needs_clarification,
            "what_clashes": sit.what_clashes,
        }

    return {
        "photo": photo,
        "occasion": occasion,
        "weather": weather,
        "said": said,
        "occasion_fit": room.get("occasion_fit"),
        "needs_clarification": bool(room.get("needs_clarification")),
        "what_clashes": room.get("what_clashes", ""),
        "bridge": room.get("bridge", ""),
        "context_used": room.get("context_used", ""),
        "floor": None if floor is None else [s.bucket for s in floor.plausible],
    }


async def measure(label: str, runs: int) -> None:
    rows: list[dict] = []
    for photo, occasion, weather, said, expect in CASES:
        for i in range(runs):
            r = await _one(photo, occasion, weather, said)
            r.update(run=i + 1, label=label, expect=expect)
            rows.append(r)
            wx = f" @{weather}" if weather else ""
            sd = f" said={said[0][:24]!r}" if said else ""
            print(
                f"  {photo:11s} {occasion[:24]:26s}{wx:16s}{sd:34s} fit={r['occasion_fit']:11s} "
                f"floor={str(r['floor']):32s} clash={(r['what_clashes'] or '')[:34]!r}",
                flush=True,
            )
    (_OUT / f"room_matrix_{label}.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"\n[{label}] {len(rows)} rows -> evals/reasoner/room_matrix_{label}.json")


def compare(a: str, b: str) -> None:
    ra = json.loads((_OUT / f"room_matrix_{a}.json").read_text(encoding="utf-8"))
    rb = json.loads((_OUT / f"room_matrix_{b}.json").read_text(encoding="utf-8"))

    def key(r):
        return (r["photo"], r["occasion"], r["weather"], tuple(r["said"]))

    print(f"{'case':56s} {a:24s} {b:24s}")
    moved = 0
    for k in dict.fromkeys(key(r) for r in ra):
        fa = dict(Counter(r["occasion_fit"] for r in ra if key(r) == k))
        fb = dict(Counter(r["occasion_fit"] for r in rb if key(r) == k))
        flag = ""
        if set(fa) != set(fb):
            moved += 1
            flag = "  <-- MOVED"
        wx = f" @{k[2]}" if k[2] else ""
        sd = " +said" if k[3] else ""
        print(f"{k[0] + ' + ' + k[1][:22] + wx + sd:56s} {str(fa):24s} {str(fb):24s}{flag}")
    print(f"\nCASES WHERE occasion_fit MOVED: {moved}")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"))
    args = ap.parse_args()
    if args.compare:
        compare(*args.compare)
    else:
        await measure(args.label, args.runs)


if __name__ == "__main__":
    asyncio.run(main())
