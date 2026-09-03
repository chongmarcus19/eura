"""The five packs board #172 asked to see again, on the fixes, with the wave left intact.

WHAT #172 ASKED FOR, in its order:

  1. arm A appositive, arm B deictic, arm C attributes  ->  re-run polysemy x3
  2. C1 scoped to every offered combination             ->  re-run find_me_pieces x3
  3. C2 widened to affirmative verdicts                 ->  re-run should_i_buy x3
  6. multi_occasion re-fired with the persona pinned    ->  x3, now on smoke_jordan

and the handoff's own remaining item, which #172 closes with: O1 needs a GATE, and
`bereavement` is 3 of 3 across two waves. That is the fifth pack and it is the one the round is
actually for.

A SEPARATE RUN-ID PREFIX, and it is not cosmetic. `phase_i_wave` writes `wave_i_<pack>_...` and
skips a cell whose `run.json` already landed, so re-firing through it would either skip
everything or overwrite the evidence #172 was read from. `rerun_i_` keeps both on disk, which is
the only way the before/after is a comparison rather than a claim -- the same argument
`g1_arms_baseline --before` makes about the archive.

EIGHT FLAGS ON, the wave's six plus O1's gate and C3's filter, both of which did not exist when
the wave fired. Read from `phase_i_wave.FLAGS` rather than restated here: two flag lists is two
things to drift, and this round has already paid for that once.

    backend/.venv311/bin/python -m harness.probes.phase_i_rerun          # print the plan
    backend/.venv311/bin/python -m harness.probes.phase_i_rerun --go     # fire it

Resumable: a cell whose `run.json` already landed is skipped.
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
sys.path.insert(0, str(_REPO))

from harness.probes.phase_i_wave import FLAGS  # noqa: E402

#: (pack, persona, reps, which item of #172 this answers)
MANIFEST: list[tuple[str, str, int, str]] = [
    (
        "polysemy",
        "rugged_casual",
        3,
        "#172.1 — arm A appositive, arm C palette and attribute",
    ),
    (
        "find_me_pieces",
        "workwear",
        3,
        "#172.2 — every offered combination, not the final basket",
    ),
    (
        "should_i_buy",
        "smoke_jordan",
        3,
        "#172.3 — affirmative verdicts, not imperative verbs",
    ),
    (
        "multi_occasion",
        "smoke_jordan",
        3,
        "#172.6 — persona pinned; A34 referent binding",
    ),
    (
        "bereavement",
        "old_money",
        3,
        "O1's gate — 3 of 3 across two waves, and the round's worst turn",
    ),
]


def cells() -> list[tuple[str, str, int, str]]:
    return [
        (pack, persona, rep, why)
        for pack, persona, reps, why in MANIFEST
        for rep in range(1, reps + 1)
    ]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--go", action="store_true", help="actually fire; otherwise print the plan"
    )
    ap.add_argument("--logs", default=str(_REPO / "evals" / "phase_i_rerun_logs"))
    ap.add_argument("--only", default="", help="substring filter on pack")
    ap.add_argument("--report", default=str(_REPO / "evals" / "phase_i_rerun.json"))
    # A SECOND PASS NEEDS A SECOND PREFIX, for the reason the first one needed one at all: the
    # fixes the first pass FOUND change the gate, so pass 1 and pass 2 did not run on the same
    # code and lining them up under one id would be the mid-wave comparison board #161 forbids.
    ap.add_argument("--prefix", default="rerun_i")
    args = ap.parse_args(argv)

    plan = [c for c in cells() if args.only in c[0]]
    print(f"cells: {len(plan)}")
    print("flags:", ", ".join(sorted(FLAGS)))
    if not args.go:
        for pack, persona, rep, why in plan:
            print(f"  {pack:20s} {persona:14s} r{rep}  {why}")
        return 0

    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, **FLAGS}
    results = []
    t0 = time.monotonic()
    for i, (pack, persona, rep, _why) in enumerate(plan, 1):
        run_id = f"{args.prefix}_{pack}_{persona}_r{rep}"
        out_dir = _REPO / "harness" / "runs" / run_id
        if (out_dir / "run.json").exists():
            print(f"[{i}/{len(plan)}] SKIP {run_id} (already landed)", flush=True)
            results.append({"run_id": run_id, "status": "skipped"})
            continue
        log = logs / f"{run_id}.log"
        print(f"[{i}/{len(plan)}] {run_id} ...", flush=True)
        cmd = [
            sys.executable,
            "-m",
            "harness.coach_drive",
            "--persona",
            persona,
            "--pack",
            pack,
            # THE BOX PATH IS THE DEFAULT AND IT IS NOT THIS MACHINE. `coach_drive` defaults
            # --backend to ~/eura-repo/backend and dies with FileNotFoundError.
            "--backend",
            str(_REPO / "backend"),
            "--run-id",
            run_id,
        ]
        with open(log, "w") as fh:
            proc = subprocess.run(
                cmd, cwd=str(_REPO), env=env, stdout=fh, stderr=subprocess.STDOUT
            )
        landed = (out_dir / "run.json").exists()
        status = "ok" if (proc.returncode == 0 and landed) else "FAILED"
        print(
            f"      -> {status} ({(time.monotonic() - t0) / 60:.1f} min elapsed)",
            flush=True,
        )
        results.append(
            {"run_id": run_id, "status": status, "rc": proc.returncode, "log": str(log)}
        )

    failed = [r for r in results if r["status"] == "FAILED"]
    summary = {
        "cells": len(plan),
        "fired_ok": sum(1 for r in results if r["status"] == "ok"),
        "skipped": sum(1 for r in results if r["status"] == "skipped"),
        "failed": len(failed),
        "failures": failed[:10],
        "minutes": round((time.monotonic() - t0) / 60, 1),
    }
    Path(args.report).write_text(
        json.dumps({"summary": summary, "runs": results}, indent=1)
    )
    print(json.dumps(summary, indent=1))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
