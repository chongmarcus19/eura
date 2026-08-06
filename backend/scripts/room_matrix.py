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

ROUND 1 (board #636 addition): one field, observation. See _one. Patterns 4 and 12 from the #628
review are ROOM-side, and without OBSERVATION's own garment list and framing there is no yardstick
to check a bridge against — so grading them would have needed a third instrumentation round.

Run:  python -m scripts.room_matrix --label main_before
      python -m scripts.room_matrix --label floor_after
      python -m scripts.room_matrix --label r1 --runs 3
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
    # CONVENTION ROOMS EXPECT `borderline`, NOT `fail` (board #626 ruling 1, correcting an
    # expectation that predates #593). A dinner date and a corporate office have CONVENTION, not a
    # CODE — a corporate office varies by employer, so no floor fires and THE ROOM's unaided read
    # stands. kango at a corporate office could be fine at a Denver creative shop and dead wrong at
    # a bank; the layer cannot know which, so borderline-with-a-bridge IS the honest answer and
    # `fail` was asking for a certainty nobody has. The old expectation was written when a floor was
    # still going to cover these rooms.
    ("black_tank", "a dinner date", None, [], "bridgeable"),
    ("kango_fit", "a gallery opening", None, [], "pass"),
    ("kango_fit", "a corporate office", None, [], "bridgeable"),
    ("tuxedo", "a black tie gala", None, [], "pass"),
    # NO weather stated, and the bridge is "swap the tuxedo for a casual shirt and shorts" — a
    # REPLACEMENT. The veto is correct here and the weather cap must not reach it.
    ("tuxedo", "a casual beach hangout", None, [], "fail"),
    # WEATHER CAPS AT `borderline` BY CONSTRUCTION (#626 ruling 2). Weather is almost always add a
    # coat, and "you will be cold" is a warning rather than a veto — so these expect bridgeable, and
    # a plain `off` on any of them is now a REGRESSION rather than a flag.
    ("black_tank", "errands", "30F", [], "bridgeable"),
    ("kango_fit", "a gallery opening", "95F", [], "bridgeable"),
    ("biz_casul", "a work day", "30F and windy", [], "bridgeable"),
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
    observation = res[0] or {}
    room = res[1] or {}
    checks = res[2] if len(res) > 3 else []

    # THE HARNESS CALLS THE JOIN, IT DOES NOT REBUILD IT (board #626 follow-up).
    #
    # This used to call apply_floor itself and stop there, which meant the instrument ran a
    # DIFFERENT code path than production. It showed up the first time the weather cap was measured:
    # the cap did not fire in the matrix, not because it was broken but because the matrix never
    # called it. Same lesson as running tests with real keys — the environment you measure in is
    # part of the measurement — and adding one more call here would have fixed the instance and left
    # the class, so resolve_situation is now the one join both callers use.
    #
    # It runs unconditionally now: the weather cap applies with NO floor, which is exactly the
    # branch it exists for, so gating this block on `floor is not None` would skip it every time.
    if hasattr(phases, "run_floor"):
        from services.reasoner.pipeline import _map_situation_block, resolve_situation

        sit = resolve_situation(_map_situation_block(room), floor, checks, weather)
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
        # ROUND 1, ROOM SIDE (board #636 addition). ONE FIELD: what OBSERVATION actually saw.
        #
        # It has always been res[0] and has always been thrown away, and every ROOM-side finding in
        # the #628 review needed it. THE ROOM is merged with OBSERVATION, so this is the same call's
        # own record of the frame — which makes it the right yardstick for the bridge:
        #   - pattern 4 (the canned "great for a casual/beachy spot" bridge on a leather bomber):
        #     does the bridge name a garment or a setting OBSERVATION recorded? That is the
        #     workstream B constraint, and it needs the garment list to be checkable at all.
        #   - pattern 9 (footwear recommended on a photo cropped at mid-thigh): framing already
        #     carries full_body_visible and occluded[]. If OBSERVATION said the feet are not in the
        #     frame and the bridge still swaps the shoes, that is no longer an inference from
        #     looking at the JPEG — it is two fields of the same row contradicting each other.
        # Stored raw. Deriving a verdict here would bake this round's reading into next round's data.
        "observation_garments": [
            {"role": g.get("role"), "description": g.get("description"), "colors": g.get("colors")}
            for g in (observation.get("garments") or [])
            if isinstance(g, dict)
        ],
        "observation_framing": observation.get("framing"),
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
