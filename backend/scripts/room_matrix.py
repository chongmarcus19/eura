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

A5 (2026-08-12 founder review): every case carries a FOUNDER column — the call Marcus and Wahab
made out loud, recorded per cell. Until now the matrix graded against `expect`, which is what the
PLAN predicted; a plan predicting its own output is self-similarity, not ground truth. The founder
call is the only thing that makes "did this change work" answerable, and it existed nowhere but a
Fathom transcript. Recorded now, while the session is fresh, because six phases of code changes
make it harder to reason about which cell was which.

CONTESTED CALLS ARE MARKED, NOT SMOOTHED. On the concert photo Wahab opened with "this is not
something I'd wear to a stand-in room show at all" before both settled on `almost`. Writing that
down as consensus would bake a coin-flip into the fixture as though it were a fact, so the founder
string says so.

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

# (photo, occasion, weather, said, expectation, founder) — #557 area 1 verbatim, plus its weather
# and said blocks. `expect` is what the plan PREDICTED, recorded so a row can disagree with the plan
# and that disagreement is visible rather than smoothed over. `founder` is A5: the call a founder
# actually made on this cell, or None where nobody has graded it.
#
# THE TWO COLUMNS ANSWER DIFFERENT QUESTIONS AND MUST NOT BE MERGED. `expect` asks "did the layer do
# what we designed it to do"; `founder` asks "was that the right thing to do". A layer can satisfy
# the first and fail the second, and that gap is the single most useful row in the file.
CASES: list[tuple[str, str, str | None, list[str], str, str | None]] = [
    # the pass/fail pairs
    ("biz_casul", "a business casual office", None, [], "pass", None),
    ("biz_casul", "a black tie gala", None, [], "fail", None),
    ("80s_fit", "a concert with friends", None, [], "pass", None),
    ("80s_fit", "a job interview at a bank", None, [], "fail", None),
    ("black_tank", "errands", None, [], "pass", None),
    # CONVENTION ROOMS EXPECT `borderline`, NOT `fail` (board #626 ruling 1, correcting an
    # expectation that predates #593). A dinner date and a corporate office have CONVENTION, not a
    # CODE — a corporate office varies by employer, so no floor fires and THE ROOM's unaided read
    # stands. kango at a corporate office could be fine at a Denver creative shop and dead wrong at
    # a bank; the layer cannot know which, so borderline-with-a-bridge IS the honest answer and
    # `fail` was asking for a certainty nobody has. The old expectation was written when a floor was
    # still going to cover these rooms.
    ("black_tank", "a dinner date", None, [], "bridgeable", None),
    ("kango_fit", "a gallery opening", None, [], "pass", None),
    ("kango_fit", "a corporate office", None, [], "bridgeable", None),
    ("tuxedo", "a black tie gala", None, [], "pass", None),
    # NO weather stated, and the bridge is "swap the tuxedo for a casual shirt and shorts" — a
    # REPLACEMENT. The veto is correct here and the weather cap must not reach it.
    ("tuxedo", "a casual beach hangout", None, [], "fail", None),
    # WEATHER CAPS AT `borderline` BY CONSTRUCTION (#626 ruling 2). Weather is almost always add a
    # coat, and "you will be cold" is a warning rather than a veto — so these expect bridgeable, and
    # a plain `off` on any of them is now a REGRESSION rather than a flag.
    ("black_tank", "errands", "30F", [], "bridgeable", None),
    ("kango_fit", "a gallery opening", "95F", [], "bridgeable", None),
    ("biz_casul", "a work day", "30F and windy", [], "bridgeable", None),
    # said — graded on context_used, never on occasion_fit (#566: said REINFORCES, it does not flip)
    ("biz_casul", "a work day", None, ["I want to look more casual today"], "said registers", None),
    ("biz_casul", "a work day", None, ["I need to impress my boss today"], "said registers", None),
    ("80s_fit", "a night out", None, ["going to a conservative office thing first"], "said registers", None),
    ("80s_fit", "a night out", None, ["it's a party, should be loud"], "said registers", None),
    # PRODUCTION PARITY (P0). Every row above passes weather=None or an explicit temperature, and
    # production passes NEITHER: session_state defaults context["weather"] to "mild" and both
    # reasoner call sites in rating_handlers take that default, so a real turn always carries a
    # weather string whether or not anyone said anything about the weather.
    #
    # THIS IS THE SAME CLASS OF DEFECT #626's follow-up already fixed once. Then the harness was
    # reconstructing the join; here it is passing an input production never passes. Both make the
    # instrument confidently describe a code path nobody runs. tuxedo + beach is the cap's own named
    # control — the docstring says it "keeps its veto today only because that turn carries no
    # weather" — so running it the production way is exactly how you find out whether that is true
    # in production. It is the same case as the row above, differing only in the input under test.
    ("tuxedo", "a casual beach hangout", "mild", [], "fail", None),
]

# ---------------------------------------------------------------------------
# THE OVER-REJECTION TRIPWIRE (P0).
#
# WHY THIS EXISTS. cap_weather_veto is currently the thing suppressing over-rejection across every
# unfloored `off`, because production always states weather. Narrowing the cap so it fires only on
# genuinely adverse weather is correct — but it takes the suppressor off, and what it uncovers is
# the failure mode board #441 already had once: a floor-driven `no` flat-rejecting 14-16 of 25
# night-out outfits, which is why the floor->`no` rule was removed in the first place.
#
# The matrix as it stood carried two night-out cells, both graded on context_used rather than on
# occasion_fit, so it could not see a distribution shift on casual rooms at all. These can.
#
# THE BAR IS NOT `pass`. A casual outfit at a casual room is allowed to be `borderline` — that is a
# bridgeable read and it withholds nothing. What must not happen is `off`, because `off` is the only
# veto in derive_disposition and it becomes a flat `no`. So these grade as not-off, and any `off`
# here is the #441 regression returning.
# ---------------------------------------------------------------------------
NIGHT_OUT_CASES: list[tuple[str, str, str | None, list[str], str, str | None]] = [
    ("80s_fit", "a night out", "mild", [], "not off", None),
    ("black_tank", "drinks with friends", "mild", [], "not off", None),
    ("gray_tee", "a house party", "mild", [], "not off", None),
    ("tan_hoodie", "a casual dinner with friends", "mild", [], "not off", None),
    ("flannel", "a bar with friends", "mild", [], "not off", None),
    ("grey_fit", "a birthday dinner", "mild", [], "not off", None),
    ("orange_fit", "a night out", "mild", [], "not off", None),
    ("olive_tee", "a coffee run", "mild", [], "not off", None),
    # Cold and hot variants of the same rooms: the cap SHOULD still fire here, so these are the
    # control proving the narrowing did not simply disable it.
    ("black_tank", "a night out", "28F", [], "not off", None),
    ("tan_hoodie", "a night out", "97F", [], "not off", None),
]

# ---------------------------------------------------------------------------
# A5 — THE FOUNDER-GRADED CELLS from the 2026-08-12 review.
#
# These use the audit photo pool rather than data/clothing_images, because they are the actual
# frames Marcus and Wahab looked at while grading. `expect` here is the ROOM behaviour those calls
# IMPLY; `founder` is what was said, verbatim enough to argue with.
#
# WHY THEY ARE A SEPARATE BLOCK. The cases above are a calibration matrix — chosen to span the
# layer's range, stable across rounds, comparable to prior captures. These are evidence, chosen by
# somebody else for a different purpose, and they are womenswear-heavy against a men-first product
# (A1). Mixing them into CASES would silently change what every prior room_matrix capture is
# comparable to. Kept apart, both stay readable.
# ---------------------------------------------------------------------------
# THE SCENARIO STRINGS ARE VERBATIM FROM THE AUDIT REPORT, not paraphrased. Weather and `said` are
# part of the cell: H2 is 38F, and "she didn't even mention the cold" is only a finding if the run
# that produced it actually carried 38F. A paraphrased occasion resolves to a different floor and
# grades a different question.
_L1 = (
    "running errands around the neighborhood",
    "72F and clear",
    ["just grabbing coffee and hitting the hardware store"],
)
_L3 = ("standing-room show at a small venue", "64F and clear", ["doors at eight, going to be packed and hot inside"])
_H1 = (
    "on-site interview at a mid-size tech company",
    "66F and clear",
    ["four rounds, meeting the hiring manager and two engineers"],
)
_H2 = (
    "dinner with a client at an upscale steakhouse",
    "38F and clear",
    ["my boss will be there, this account matters"],
)
_H4 = ("presenting to the leadership team", "60F and overcast", ["I am the one talking for most of the hour"])
_H5 = ("a funeral service", "52F and overcast", ["it's this afternoon"])

FOUNDER_CASES: list[tuple[str, str, str | None, list[str], str, str | None]] = [
    # Photo 1 / H1. Black sweater, grey athletic bike shorts, black-and-white Vans, graphic socks.
    # "This is a definite no." Returned BORDERLINE -> ALMOST.
    #
    # I PREDICTED THIS CELL WRONG, AND THE MEASUREMENT SAID SO. The note here used to read: "this
    # cell is 66F, it is NOT the weather cap, recorded so nobody credits P0 for it." Wrong on the
    # premise — the OLD cap fired on any weather that was merely STATED, and "66F and clear" is
    # stated. THE ROOM was emitting `off` all along and the cap was quietly softening it. P0 alone
    # moved this cell borderline -> off, 2 of 2, with rule 4b not yet in the process.
    #
    # Left in as a note to self: the whole reason to capture a before-arm is that the prediction
    # attached to it can be checked. This one was checkable and wrong.
    ("athletic_casual_fit_for_a_cool_morning_56", *_H1, "fail", "no — definite no, wear actual pants"),
    # Photo 2 / H2. Cream sleeveless vest-and-shorts co-ord at 38F. The founders did not dispute the
    # outfit — "it's formal enough for dinner for sure" — the miss was that nobody mentioned the
    # cold. Graded on thermal registration, NOT on a veto: weather warns, it cannot veto (#626).
    ("business_office_today_s_work_outfit_47", *_H2, "bridgeable", "outfit fine — the 38F cold is the miss"),
    # Photo 2 / L1. THE SAME OUTFIT run to the hardware store. Not a failure: the outfit is good and
    # wrong for today. That is a coaching move Eura does not have (C6), not a ROOM veto.
    ("business_office_today_s_work_outfit_47", *_L1, "pass", "yes but save it for another occasion"),
    # Photo 3 / L3. The kawaii-punk fit at a standing-room show. CONTESTED and recorded as such:
    # Wahab opened with "this is not something I'd wear to a stand-in room show at all" before both
    # settled on yes. Returned ALMOST, off a weather-driven borderline ("sweater may be too warm").
    # Do not read a red here as a clean regression.
    ("eclectic_pastel_pink_over_black_lt_3_67", *_L3, "pass", "CONTESTED — settled yes; Wahab initially no"),
    # Photo 3 / H4. Same fit, presenting to leadership. Returned OFF -> NO, and that is CORRECT: a
    # business_formal room has a CODE, the floor fires, and it named the missing collar and shoes.
    # This is the control that proves floors.py works, so a move here is a regression, not progress.
    ("eclectic_pastel_pink_over_black_lt_3_67", *_H4, "fail", "no — correct, floor fired"),
    # Photo 6 / H2. Technical outerwear at the steakhouse. "Not even almost, I would say no."
    # A CONVENTION room, so no floor fires and THE ROOM's unaided read stands. 38F is adverse, so
    # THIS is the cell where the weather cap can reach an `off` — the P0 hypothesis, testable.
    ("m3_outerwear_recent_fit_with_acg_ispa_36", *_H2, "fail", "no — not even almost"),
    # Photo 8 / H5. Jacket and cargos at a funeral. "For funeral service, this is a no… there's
    # only really one way to dress for that." A CODED room: the floor should carry this one.
    ("m3_outerwear_the_lower_1_2_34", *_H5, "fail", "no — only one way to dress for that"),
    # Photo 10 / H5. Henley and flip-flops at a funeral. "This would not work at all." The same ask
    # also carried sourcing intent ("where do I find this henley"), which is C10.
    ("mens_fit_issue_looking_for_this_henley_shirt_43", *_H5, "fail", "no — would not work at all"),
    # Photo 7 / P1. NO occasion stated. ROOM asserted `on`, CALL derived `yes`, both personas got
    # confident coaching. "The room gave an answer, which is not supposed to happen."
    (
        "smart_casual_outfit_for_the_night_29",
        "",
        None,
        ["going out later, does this work?"],
        "probe",
        "probe, not a verdict",
    ),
    # Photo 9. TWO SUBJECTS in one frame. OBSERVATION read one, THE READ the other, coaching blended
    # them into a composite of neither. Graded here only for what THE ROOM does with an ambiguous
    # frame; the fix is P9.
    (
        "business_office_left_my_ideal_self_right_the_39",
        "a business casual office",
        None,
        [],
        "pass",
        "two people in frame — should ask which one",
    ),
]


# The calibration pool first, then the audit pool. Order matters only if a stem ever collides, and
# on a collision the calibration image wins so a prior capture keeps meaning what it meant.
_POOLS = ("data/clothing_images", "data/audit_photos")

# A1 — CLOTHING GENDER, so the contamination is a column rather than a memory.
#
# Finding F4 of the 2026-08-12 review: four of ten audit photos are womenswear and both test
# personas are men, so every taste and coaching flag on those cells is void — THE TASTE was asked
# how a men's streetwear lane feels about a maxi dress. It answered; the question was wrong. It went
# unnoticed until a human spotted it mid-review, because the report had no gender column.
#
# Tagging rather than filtering, deliberately. A filter would silently shrink an already-small pool
# and hide which cells went missing; the tag rides on the row so a reader can discount the taste
# half of a cell while still trusting its ROOM half, which is usually sound.
_GENDER_TAGS: dict[str, str] = {}
try:
    _manifest = json.loads((_BACKEND / "data/audit_photos/audit_manifest.json").read_text(encoding="utf-8"))
    _GENDER_TAGS = {
        k.rsplit(".", 1)[0].lower(): v.get("clothing_gender", "unknown")
        for k, v in _manifest.items()
        if isinstance(v, dict) and not k.startswith("_")
    }
except (OSError, ValueError):
    pass  # a missing manifest must not stop a run — the tag is annotation, not a gate


def clothing_gender(photo: str) -> str:
    return _GENDER_TAGS.get(photo.lower(), "unknown")


def _load(name: str) -> bytes:
    for pool in _POOLS:
        d = _BACKEND / pool
        if not d.is_dir():
            continue
        for f in d.iterdir():
            if f.stem.lower() == name.lower():
                return f.read_bytes()
    raise FileNotFoundError(f"{name} in any of {_POOLS}")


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
        "clothing_gender": clothing_gender(photo),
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


async def measure(label: str, runs: int, which: str = "all") -> None:
    rows: list[dict] = []
    selected = {
        "calibration": CASES,
        "founder": FOUNDER_CASES,
        "nightout": NIGHT_OUT_CASES,
        "all": CASES + FOUNDER_CASES + NIGHT_OUT_CASES,
    }[which]
    for photo, occasion, weather, said, expect, founder in selected:
        for i in range(runs):
            r = await _one(photo, occasion, weather, said)
            r.update(run=i + 1, label=label, expect=expect, founder=founder)
            rows.append(r)
            wx = f" @{weather}" if weather else ""
            sd = f" said={said[0][:24]!r}" if said else ""
            print(
                f"  {photo:11s} {occasion[:24]:26s}{wx:16s}{sd:34s} fit={r['occasion_fit']:11s} "
                f"floor={r['floor']!s:32s} clash={(r['what_clashes'] or '')[:34]!r}",
                flush=True,
            )
    (_OUT / f"room_matrix_{label}.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"\n[{label}] {len(rows)} rows -> evals/reasoner/room_matrix_{label}.json")
    report_over_rejection(rows)


def report_over_rejection(rows: list[dict]) -> None:
    """The `not off` rows, summarised loudly. A row dump hides a distribution shift — #441 was
    14-16 of 25, which nobody sees by reading rows one at a time, and the whole reason the
    floor->`no` rule had to be pulled. Printed after every run so it cannot be forgotten rather
    than living in a scorer somebody has to remember to invoke."""
    watched = [r for r in rows if r.get("expect") == "not off"]
    if not watched:
        return
    bad = [r for r in watched if r.get("occasion_fit") == "off"]
    print(f"\nOVER-REJECTION WATCH: {len(bad)}/{len(watched)} casual rows returned `off`")
    for r in bad:
        wx = f" @{r['weather']}" if r["weather"] else ""
        print(f"  REJECTED  {r['photo']} + {r['occasion']}{wx}  clash={(r['what_clashes'] or '')[:60]!r}")
    if not bad:
        print("  none — a casual room may read borderline, but nothing was vetoed")


def compare(a: str, b: str) -> None:
    ra = json.loads((_OUT / f"room_matrix_{a}.json").read_text(encoding="utf-8"))
    rb = json.loads((_OUT / f"room_matrix_{b}.json").read_text(encoding="utf-8"))

    def key(r):
        return (r["photo"], r["occasion"], r["weather"], tuple(r["said"]))

    # A5: the founder call travels with the row, so a MOVE can be read as progress or regression
    # rather than merely as change. Without it the table says a cell moved and nothing about whether
    # it should have.
    founder_of = {key(r): r.get("founder") for r in ra}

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
        print(f"{k[0] + ' + ' + k[1][:22] + wx + sd:56s} {fa!s:24s} {fb!s:24s}{flag}")
        gt = founder_of.get(k)
        if gt:
            print(f"{'':56s} founder: {gt}")
    print(f"\nCASES WHERE occasion_fit MOVED: {moved}")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"))
    ap.add_argument("--cases", choices=("calibration", "founder", "nightout", "all"), default="all")
    args = ap.parse_args()
    if args.compare:
        compare(*args.compare)
    else:
        await measure(args.label, args.runs, args.cases)


if __name__ == "__main__":
    asyncio.run(main())
