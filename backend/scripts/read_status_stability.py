"""IS `status` ITSELF A COIN FLIP? — board #639 -> #640, the query that gates the Round 2 choice.

WHY IT EXISTS. Round 1 measured that break SEVERITY is unstable: the same kango trouser hem came back
minor ten times and major once, and the label tracked which verb the model reached for (softening ->
minor 10/10, weakening -> major 1/1). It also found that the answer looks like it is already in the
object — every break names a mechanic, every mechanic carries a THREE-value status
(working|minor|broken), and status agreed with severity on 19 of 20 breaks.

So #640 ruled: define the boundary once on STATUS, then DERIVE severity from it. Two undefined words
collapse into one defined one.

THAT RULING HAS A LOAD-BEARING ASSUMPTION AND THIS SCRIPT IS THE ONLY THING THAT TESTS IT. If `status`
is ITSELF unstable at the minor/broken boundary, deriving severity from it RELOCATES the coin flip
rather than removing it — the disposition would still move run to run, just through a different field,
and Round 2 would ship looking correct and change nothing. #640 ruling: run this FIRST, post the
number, then implement.

WHY READ-ONLY AND NOT THE FULL VOICE CAPTURE. mechanics come from THREAD A and nothing downstream
writes them, so THE READ alone is the right instrument: it isolates the variable, and at ~12s a call
instead of ~25s it buys more runs for less. run_verdict(image, subject, None, "") is the shipping
shape — perception=None, because THE READ has run BESIDE OBSERVATION since #508 and passing a handrail
would measure a configuration production does not run.

WHAT IT REPORTS. Per (photo, mechanic), the status distribution across N runs. A mechanic that is
unanimous across runs is stable. The number that matters is the UNSTABLE-AT-THE-BOUNDARY count: how
often a single mechanic returns both `minor` and `broken` across runs of the identical input. Working
vs non-working instability is reported separately — it is a different question and a milder one.

Run:  python -m scripts.read_status_stability --runs 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_OUT = _BACKEND / "evals/reasoner"

# The five from read_field_cost plus green_linen, which emitted a proportion break in the Round 1
# voice capture and would otherwise be the one photo with a known non-working mechanic left unsampled.
#
# THE UTTERANCE IS PART OF THE CONFIGURATION AND LEAVING IT OUT COST THIS SCRIPT ITS FIRST ANSWER.
# build_verdict_prompt (prompts.py:174) puts `What the wearer said: ...` into THE READ's prompt when
# subject.utterance is set, and the voice capture always sets it. The first run of this script did
# not, and over 5 runs x 7 cases it returned `broken` ZERO times — a boundary that is never reached
# cannot be measured for stability, so the 0-unstable result it produced was vacuous rather than
# reassuring. Re-run with the utterance the voice arm uses, the same cell reached `broken`. Match the
# configuration you intend to reason about; the same lesson as read_field_cost's perception=None note.
CASES = [
    ("biz_casul", "a business casual office", "how does this look"),
    ("kango_fit", "a gallery opening", "how does this look"),
    ("kango_fit", "a corporate office", "is this ok for work"),
    ("80s_fit", "a concert with friends", "does this work"),
    ("tuxedo", "a black tie gala", "how do I look"),
    ("black_tank", "a dinner date", "how do I look"),
    ("green_linen", "a night out", "how's this"),
]

# THE OVER-CALL WATCH SET (board #650). Run with --only overcall.
#
# WHY IT EXISTS. Round 2's criterion is being rewritten around PHYSICAL descriptors — fabric caught
# underfoot, visible strain, a garment not staying put — precisely because the previous, intent-
# anchored version let a stated direction ABSORB real defects and graded them `working` 75% of the
# time. The mirror failure of a physical criterion is OVER-CALLING: Eura declaring deliberate volume
# broken, which reads as she does not understand the aesthetic. #648 named that as the failure this
# product can least afford, and we had exactly ONE founder label to detect it with.
#
# MARCUS RULED ON kango_fit: "it drapes a little with the pants but I don't think it's a problem or
# overtly excessive." So hems at ground level on a deliberate wide leg are DRAPE, not damage, and any
# `broken` on that cell is over-calling. THAT RULING KILLED THE FIRST DRAFT OF THE DESCRIPTOR, which
# said "fabric reaching the ground" and would have graded kango broken.
#
# The four below are the same physical situation under different photographs, found by reading every
# image in data/clothing_images rather than by asking for new ones. Each has fabric at or near the
# floor by DESIGN. They are labelled by ANALOGY to Marcus's kango ruling, not by an independent
# founder call — which is a real limitation and is why the board post asks him to confirm or correct
# them. flannel is included for a different reason: its denim is DELIBERATELY DISTRESSED, so it is
# the adversarial case for the "worn or frayed" clause specifically.
#
# ANY `broken` ON THESE CELLS IS OVER-CALLING. That is the whole point of the set: unlike the harm
# metric, it has an unambiguous right answer and does not depend on adjudicating a boundary case.
OVERCALL_CASES = [
    ("kango_fit", "a gallery opening", "how does this look"),  # founder-labelled minor
    ("grey_fit", "a gallery opening", "how does this look"),  # wide leg, hems pooling on pavement
    ("orange_fit", "a coffee run", "how's this"),  # wide leg, hems fully covering the shoes
    ("tan_hoodie", "running errands", "does this work"),  # long trousers stacking hard at the ankle
    ("flannel", "a night out", "how does this look"),  # DELIBERATELY distressed denim
]

_MECHANICS = ("proportion", "color", "fit", "layering")


def _load(name: str) -> bytes:
    for f in (_BACKEND / "data/clothing_images").iterdir():
        if f.stem.lower() == name.lower():
            return f.read_bytes()
    raise FileNotFoundError(name)


async def _one(photo: str, occasion: str, said: str) -> dict:
    from services.reasoner import phases
    from services.reasoner.schema import RawRef, SubjectBlock

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion=occasion,
        utterance=said,
        raw_ref=RawRef(),
        situational_context=[said],
    )
    vb, _run = await phases.run_verdict(_load(photo), subject, None, "")
    mechanics = vb.get("mechanics") if isinstance(vb.get("mechanics"), dict) else {}
    breaks = vb.get("breaks") if isinstance(vb.get("breaks"), list) else []
    return {
        "photo": photo,
        "occasion": occasion,
        "said": said,
        # The proposed criterion (#643) anchors `broken` on "the outfit stops reading as the
        # direction_read you just wrote". That makes direction_read LOAD-BEARING for severity, so its
        # own run-to-run stability stops being a curiosity and becomes a precondition: a criterion
        # anchored to a moving reference inherits the movement. Recorded so the after-arm can measure
        # it instead of assuming it.
        "direction_read": vb.get("direction_read"),
        "intent": vb.get("intent"),
        # THE FULL MECHANICS BLOCK (#640: "not just what the advisor block renders"). The advisor
        # block drops the assessment of every WORKING mechanic, so a capture taken through it can
        # never see a working->non-working flip at all. Status AND assessment, all four, always.
        "mechanics": {
            m: {
                "status": str((mechanics.get(m) or {}).get("status") or "").lower(),
                "assessment": (mechanics.get(m) or {}).get("assessment"),
            }
            for m in _MECHANICS
        },
        "breaks": [
            {
                "mechanic": b.get("mechanic"),
                "severity": str(b.get("severity") or "").lower(),
                "what": b.get("what"),
            }
            for b in breaks
            if isinstance(b, dict)
        ],
    }


def _report(rows: list[dict], runs: int) -> dict:
    """Per (photo, occasion, mechanic): the status distribution across runs."""
    dist: dict[tuple, Counter] = defaultdict(Counter)
    for r in rows:
        for m, note in r["mechanics"].items():
            dist[(r["photo"], r["occasion"], m)][note["status"]] += 1

    boundary_unstable, working_unstable, stable = [], [], 0
    for key, counter in sorted(dist.items()):
        labels = set(counter)
        if len(labels) == 1:
            stable += 1
            continue
        # THE NUMBER #640 ASKED FOR: minor and broken BOTH returned for one mechanic on identical
        # input. This is the flip that would survive derivation and keep moving the disposition.
        if {"minor", "broken"} <= labels:
            boundary_unstable.append((key, dict(counter)))
        else:
            # working <-> non-working. Milder: it changes whether a break exists at all, not which
            # side of the severity boundary it lands on. Reported apart so the two are not summed.
            working_unstable.append((key, dict(counter)))

    sev: dict[tuple, Counter] = defaultdict(Counter)
    for r in rows:
        for b in r["breaks"]:
            sev[(r["photo"], r["occasion"], b["mechanic"])][b["severity"]] += 1

    return {
        "runs_per_case": runs,
        "mechanic_slots": len(dist),
        "stable": stable,
        "boundary_unstable": [{"case": list(k), "statuses": v} for k, v in boundary_unstable],
        "working_unstable": [{"case": list(k), "statuses": v} for k, v in working_unstable],
        "severity_by_mechanic": [{"case": list(k), "severities": dict(v)} for k, v in sorted(sev.items())],
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    # #642: the before/after arms run ONLY the susceptible cells. Everything else in the matrix
    # is already unanimous, so including it can only dilute the flip rate we are measuring.
    ap.add_argument("--only", default="", help="substring filter on photo or occasion")
    ap.add_argument("--label", default="", help="suffix for the output file")
    args = ap.parse_args()

    # --only overcall selects the OVER-CALL WATCH SET; anything else is a substring filter.
    pool = OVERCALL_CASES if args.only == "overcall" else CASES
    cases = [c for c in pool if args.only in ("", "overcall") or args.only in c[0] or args.only in c[1]]
    if not cases:
        raise SystemExit(f"--only {args.only!r} matched no case")

    rows: list[dict] = []
    for photo, occasion, said in cases:
        for i in range(args.runs):
            try:
                r = await _one(photo, occasion, said)
            except Exception as e:
                print(f"  {photo:11s} run{i + 1} FAILED {type(e).__name__}: {e}", flush=True)
                continue
            r["run"] = i + 1
            rows.append(r)
            st = " ".join(f"{m[:4]}={r['mechanics'][m]['status'][:6]}" for m in _MECHANICS)
            bk = ",".join(f"{b['mechanic']}:{b['severity']}" for b in r["breaks"]) or "-"
            print(f"  {photo:11s} {occasion[:20]:22s} run{i + 1} {st}  breaks={bk}", flush=True)

    if not rows:
        print("no rows")
        return

    rep = _report(rows, args.runs)
    print(f"\n=== STATUS STABILITY, {args.runs} runs x {len(CASES)} cases ===")
    print(f"  mechanic slots         {rep['mechanic_slots']}  (case x mechanic)")
    print(f"  unanimous across runs  {rep['stable']}")
    print(f"  UNSTABLE AT THE minor/broken BOUNDARY  {len(rep['boundary_unstable'])}   <- the number #640 asked for")
    if args.only == "overcall":
        broken = sum(1 for r in rows for v in r["mechanics"].values() if v["status"] == "broken")
        slots = sum(len(r["mechanics"]) for r in rows)
        print(f"  *** OVER-CALLS: `broken` on a known-minor cell  {broken} of {slots} slots ***")
        for r in rows:
            for m, v in r["mechanics"].items():
                if v["status"] == "broken":
                    print(f"      {r['photo']} r{r['run']} {m}: {(v['assessment'] or '')[:96]}")
    for row in rep["boundary_unstable"]:
        print(f"      {row['case']}  {row['statuses']}")
    print(f"  unstable working<->non-working         {len(rep['working_unstable'])}   (milder, different question)")
    for row in rep["working_unstable"]:
        print(f"      {row['case']}  {row['statuses']}")

    name = f"read_status_stability{'_' + args.label if args.label else ''}.json"
    (_OUT / name).write_text(json.dumps({"summary": rep, "rows": rows}, indent=2), encoding="utf-8")
    print(f"\n-> evals/reasoner/{name}")


if __name__ == "__main__":
    asyncio.run(main())
