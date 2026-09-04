"""Board #197 conversation-design wave — forked from `phase_j_wave`, not edited into it.

BOARD #161: later batches must not run on different code than earlier ones, and `phase_j_wave`
is the record of what Phase J fired. This is a new round, a new prefix and a new file.

WHAT #197 ASKS FOR, and it is a narrower instrument than the Phase I/J waves: six named packs,
one per conversation-design fix, n >= 3, before and after, and "the measure is whether the
specific interaction problem is gone, not a blended number". So this probe does not score. It
fires cells and `cd_wave_report` reads them, per fix, with the falsifier beside every rate.

THE PHASE K ARM IS PRODUCTION DEFAULTS, not "every K flag on" (Marcus, 2026-09-03). The handoff
measured `EURA_K1_FIT_IN_READ` and `EURA_K1_FIT_RUBRIC` as no-better-or-worse, so arming them
here would fold two known-failed changes into the arm that has to answer for the CD fixes.
`EURA_K1_FOCUSED_FIT` defaults ON in `services/reasoner/config.py` and stays on.

BOTH ARMS RUN ON THIS TREE. The off arm forces every CD flag to "0" rather than leaving it
un-set, because `os.environ` may carry one from the shell that fired the wave and a comparison
whose control arm inherited the treatment is worse than no comparison at all.

    backend/.venv311/bin/python -m harness.probes.cd_wave                          # print the plan
    backend/.venv311/bin/python -m harness.probes.cd_wave --canary --arm off --go
    backend/.venv311/bin/python -m harness.probes.cd_wave --arm off --go           # the baseline
    backend/.venv311/bin/python -m harness.probes.cd_wave --arm on  --go
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

#: Phase I's nine, which shipped and must not regress. Imported rather than restated -- two flag
#: lists is two things to drift, and this round has already paid for that once.
from harness.probes.phase_i_wave import FLAGS as _PHASE_I_FLAGS  # noqa: E402

#: Phase J's, at their PRODUCTION state: all four are off in prod and stay off here. Stated
#: explicitly rather than omitted, so the arm is readable off this file alone.
_PHASE_J_FLAGS = {
    "EURA_J05_MINOR_RUNG": "0",
    "EURA_J5_CLOSURE_ROTATION": "0",
    "EURA_J6_CLAIM_ABSTENTION": "0",
    "EURA_C3_SILHOUETTE_FILTER": "1",  # Phase I wired it; it is on in prod
}

#: Phase K's, at their PRODUCTION state. `EURA_K1_FOCUSED_FIT` is Marcus's call and defaults ON
#: in config.py; the other three are off and measured (handoff sections 4 and 5).
_PHASE_K_FLAGS = {
    "EURA_K1_FOCUSED_FIT": "1",
    "EURA_K1_FIT_IN_READ": "0",
    "EURA_K1_FIT_RUBRIC": "0",
    "EURA_K3_UNSEEN_FIX_GUARD": "0",
    "EURA_K2_WEIGHTING": "baseline",
}

#: Board #197's six MINUS CD2, plus the one bug the Step 0 diagnosis found. All default OFF.
#:
#: CD2 (doubt loop) was built, measured 0/3 on `doubt_dense_fit`, and DROPPED at board #200: "a
#: real stylist who already approved the outfit holds her ground and keeps coaching. The user
#: second-guessing is not a defect worth adding 1s of latency to fix." Its pack leaves the
#: manifest with it -- there is no other fix that cell answers for.
#:
#: `EURA_CD5_BRAND_TOKEN_GUARD` is NOT one of #197's six. It is the `_brands_in` capitalised-token
#: bug: `preserve_meaning` reads "What" as a brand and reverts `suppress_repeat_question` on
#: essentially every question, which is why `multi_occasion` asks for the dress code three times.
#: It is flagged rather than shipped unflagged so the two arms differ ONLY by flags -- landing it
#: between the baseline and the treatment is exactly the mid-wave code change board #161 forbids.
CD_FLAGS = {
    "EURA_CD1_ACCESSORY_EARNED": "1",
    "EURA_CD3_SENDOFF_REGISTER": "1",
    "EURA_CD4_LOW_INFO_DEFAULT": "1",
    "EURA_CD5_OCCASION_SCOPED_STATE": "1",
    "EURA_CD5_BRAND_TOKEN_GUARD": "1",
    "EURA_CD6_CLOSURE_FAST_PATH": "1",
    # Board #202, both found by the validation wave rather than by #197.
    "EURA_CD7_SHOE_VOCAB": "1",  # the bare-plural footwear the outfit gate could not see
    "EURA_CD8_CLOSED_TURN_CLOSES": "1",  # CD6's second half: the closed turn must close
    "EURA_CD9_DENIM_BOTTOM": "1",  # board #204 -- denim is a bottom, unless it heads a top
}

ARMS: dict[str, dict[str, str]] = {"off": {}, "on": CD_FLAGS}

#: (pack, persona, reps, arms, which fix this cell answers for)
#:
#: PERSONA PINS ARE NOT NEGOTIABLE. `multi_occasion` pins `smoke_jordan` (board #172 -- turn 3
#: asserts a navy blazer as his, and the Phase I wave ran it on `streetwear`, who owns none) and
#: `lock_repeated` pins `streetwear`. `coach_drive.drive()` raises ScenarioError on a mismatch.
MANIFEST: list[tuple[str, str, int, tuple[str, ...], str]] = [
    (
        "interrupts",
        "smoke_jordan",
        3,
        ("off", "on"),
        "CD6 -- 'ok good. that works' must close",
    ),
    ("lock_repeated", "streetwear", 3, ("off", "on"), "CD3 -- 'Have fun tonight.' x3"),
    (
        "bereavement",
        "old_money",
        3,
        ("off", "on"),
        "CD3 register + CD1 solemn suppressor",
    ),
    (
        "monosyllabic",
        "smoke_jordan",
        3,
        ("off", "on"),
        "CD4 default + CD1 low-info suppressor",
    ),
    (
        "multi_occasion",
        "smoke_jordan",
        3,
        ("off", "on"),
        "CD5 scoped state + the repeat ask",
    ),
]

#: One cell, before the batch. Always. `interrupts` because it is the cheapest pack (5 turns, no
#: photo) and it is CD6's cell, which every other fix depends on.
CANARY = ("interrupts", "smoke_jordan", 1, "off")


def cells(manifest=None):
    out = []
    for pack, persona, reps, arms, why in manifest or MANIFEST:
        for arm in arms:
            for rep in range(1, reps + 1):
                out.append((pack, persona, arm, rep, why))
    return out


def _env_for(arm: str) -> dict[str, str]:
    env = {**os.environ, **_PHASE_I_FLAGS, **_PHASE_J_FLAGS, **_PHASE_K_FLAGS}
    # Every CD flag is named on BOTH arms -- "0" on the control, the arm's value on the treatment.
    # Leaving them un-set on the control would let a shell export leak into the baseline.
    for k in CD_FLAGS:
        env[k] = "0"
    env.update(ARMS[arm])
    return env


def _fire(pack, persona, arm, rep, logs, prefix):
    run_id = f"{prefix}_{pack}_{persona}_{arm}_r{rep}"
    out_dir = _REPO / "harness" / "runs" / run_id
    if (out_dir / "run.json").exists():
        return {"run_id": run_id, "status": "skipped"}
    log = logs / f"{run_id}.log"
    cmd = [
        sys.executable,
        "-m",
        "harness.coach_drive",
        "--persona",
        persona,
        "--pack",
        pack,
        # NOT OPTIONAL: it defaults to the EC2 box path and dies with FileNotFoundError here.
        "--backend",
        str(_REPO / "backend"),
        "--run-id",
        run_id,
    ]
    with open(log, "w") as fh:
        proc = subprocess.run(
            cmd, cwd=str(_REPO), env=_env_for(arm), stdout=fh, stderr=subprocess.STDOUT
        )
    landed = (out_dir / "run.json").exists()
    return {
        "run_id": run_id,
        # A zero return code is not enough on its own -- a run can exit clean and land nothing.
        "status": "ok" if (proc.returncode == 0 and landed) else "FAILED",
        "rc": proc.returncode,
        "log": str(log),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--go", action="store_true", help="actually fire; otherwise print the plan"
    )
    ap.add_argument(
        "--canary", action="store_true", help="one cell, before the batch. Always."
    )
    # `--only` FROM THE FIRST COMMIT. Its absence in phase_i_closing cost a re-fire: a one-pack
    # request started all 23 cells and died on an unrecognised argument.
    ap.add_argument("--only", default="", help="substring filter on pack")
    ap.add_argument("--arm", default="", help="restrict to one arm")
    ap.add_argument(
        "--prefix",
        default="cd",
        help="NEW prefix per pass; never re-fire under an old one",
    )
    ap.add_argument("--logs", default=str(_REPO / "evals" / "cd_wave_logs"))
    args = ap.parse_args(argv)

    plan = [(CANARY[0], CANARY[1], CANARY[3], 1, "canary")] if args.canary else cells()
    plan = [c for c in plan if args.only in c[0] and (not args.arm or c[2] == args.arm)]
    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)

    by_arm: dict[str, int] = {}
    for _p, _pe, arm, _r, _w in plan:
        by_arm[arm] = by_arm.get(arm, 0) + 1
    print(f"cells: {len(plan)}   per arm: {by_arm}   prefix: {args.prefix}")
    if not args.go:
        for pack, persona, arm, rep, why in plan:
            print(f"  {pack:18s} {persona:14s} {arm:4s} r{rep}  {why}")
        return 0

    t0, results = time.monotonic(), []
    for i, (pack, persona, arm, rep, _why) in enumerate(plan, 1):
        print(f"[{i}/{len(plan)}] {pack}/{persona}/{arm} r{rep} ...", flush=True)
        r = _fire(pack, persona, arm, rep, logs, args.prefix)
        results.append(r)
        print(
            f"      -> {r['status']} ({(time.monotonic() - t0) / 60:.1f} min)",
            flush=True,
        )

    failed = [r for r in results if r["status"] == "FAILED"]
    summary = {
        "prefix": args.prefix,
        "cells": len(plan),
        "ok": sum(1 for r in results if r["status"] == "ok"),
        "skipped": sum(1 for r in results if r["status"] == "skipped"),
        "failed": len(failed),
        "failures": failed[:10],
        "minutes": round((time.monotonic() - t0) / 60, 1),
    }
    (logs / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.path.insert(0, str(_REPO))
    raise SystemExit(main())
