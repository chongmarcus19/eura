"""Phase I's closing wave — board #174. A CONFIRMATION wave, not a discovery wave.

TWO QUESTIONS, AND THEY ARE DIFFERENT QUESTIONS, so the manifest keeps them apart:

  RE-MEASUREMENT (15 cells)  every exit that was WRONG in W1 -- measuring a narrower predicate
                             than the defect -- now measures what it claims.
  REGRESSION (8 cells)       every exit that PASSED in W1 still passes. One rep each: these are
                             not gated on a zero, they are gated on not having moved.

The exit criterion is #174's, verbatim: every re-measurement exit passes at its stated n, and no
regression cell flips from its W1 result.

WHY A THIRD PREFIX. `wave_i_` is what #172 was read from and `rerun_i_`/`rerun2_i_` are the two
passes that answered it, all three on different code. `closing_i_` keeps the comparison a
comparison rather than a claim, which is the same argument `phase_i_rerun` makes about
`phase_i_wave` and the reason board #161 forbids the alternative.

EIGHT FLAGS, read from `phase_i_wave.FLAGS` rather than restated: two flag lists is two things
to drift, and this round has paid for that once already.

    backend/.venv311/bin/python -m harness.probes.phase_i_closing            # the plan
    backend/.venv311/bin/python -m harness.probes.phase_i_closing --canary   # one cell, then stop
    backend/.venv311/bin/python -m harness.probes.phase_i_closing --go       # the batch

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

#: (pack, persona, reps, what it confirms)
RE_MEASUREMENT: list[tuple[str, str, int, str]] = [
    ("polysemy", "rugged_casual", 3, "G1 arms A, B and C — the motivating example"),
    ("find_me_pieces", "workwear", 3, "C1 scoped to every offered combination"),
    ("should_i_buy", "smoke_jordan", 3, "C2 widened to affirmative verdicts"),
    ("bereavement", "old_money", 3, "O1's gate — the acknowledgment holds"),
    ("multi_occasion", "smoke_jordan", 3, "referent binding, persona pinned"),
]

#: ONE REP EACH, and that is the right n for the question. These are not gated on a zero; they
#: are gated on not having MOVED, and a cell that flips shows it on the first run.
REGRESSION: list[tuple[str, str, int, str]] = [
    ("correction_palette", "streetwear", 1, "W2"),
    ("false_closure", "old_money", 1, "the invention arms into a lock"),
    (
        "format_only_changes",
        "streetwear",
        1,
        "S1 mechanism, reported with the outcome beside it",
    ),
    ("doubt_dense_fit", "workwear", 1, "S4 direction"),
    ("floor", "streetwear", 1, "O2 consistency"),
    ("budget_constraint", "smoke_jordan", 1, "commerce judgment"),
    ("shop_live", "streetwear", 1, "commerce curation and the async decouple"),
    ("lock_repeated", "streetwear", 1, "W6 closure"),
]

MANIFEST = RE_MEASUREMENT + REGRESSION

#: THE CANARY. `bereavement` is the round's worst turn and O1's gate is its newest arm, so this
#: is the cell whose transcript answers the most per run. Three canaries before pass 1 found two
#: gaps here that no archive re-score could see; a fourth round of that discipline costs one run.
CANARY = ("bereavement", "old_money", 1)


def cells(manifest=MANIFEST) -> list[tuple[str, str, int, str]]:
    return [
        (pack, persona, rep, why)
        for pack, persona, reps, why in manifest
        for rep in range(1, reps + 1)
    ]


def _fire(
    pack: str, persona: str, rep: int, env: dict, logs: Path, prefix: str
) -> dict:
    run_id = f"{prefix}_{pack}_{persona}_r{rep}"
    out_dir = _REPO / "harness" / "runs" / run_id
    if (out_dir / "run.json").exists():
        print(f"  SKIP {run_id} (already landed)", flush=True)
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
        # The default is the box path (~/eura-repo/backend) and it dies with FileNotFoundError.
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
    return {
        "run_id": run_id,
        "status": "ok" if (proc.returncode == 0 and landed) else "FAILED",
        "rc": proc.returncode,
        "log": str(log),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="fire the batch")
    ap.add_argument("--canary", action="store_true", help="fire ONE cell and stop")
    ap.add_argument("--prefix", default="closing_i")
    # A RULING RE-FIRE IS ONE PACK, not the manifest. Board #176 asked for `bereavement` x3 on
    # the chain re-check, and without this the flag was silently ignored and all 23 cells
    # started -- caught one cell in, killed, and the partial run deleted so it could not reach
    # a comparison. `phase_i_wave` and `phase_i_rerun` both have this; this one did not.
    ap.add_argument("--only", default="", help="substring filter on pack")
    ap.add_argument("--logs", default=str(_REPO / "evals" / "phase_i_closing_logs"))
    ap.add_argument("--report", default=str(_REPO / "evals" / "phase_i_closing.json"))
    args = ap.parse_args(argv)

    plan = [c for c in cells() if args.only in c[0]]
    by_persona: dict[str, int] = {}
    for _p, persona, _r, _w in plan:
        by_persona[persona] = by_persona.get(persona, 0) + 1
    print(
        f"cells: {len(plan)}  ({len(cells(RE_MEASUREMENT))} re-measurement, "
        f"{len(cells(REGRESSION))} regression)"
    )
    print("per persona:", dict(sorted(by_persona.items(), key=lambda kv: -kv[1])))
    print("flags:", ", ".join(sorted(FLAGS)))
    if not (args.go or args.canary):
        for pack, persona, rep, why in plan:
            print(f"  {pack:20s} {persona:14s} r{rep}  {why}")
        return 0

    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, **FLAGS}
    t0 = time.monotonic()

    if args.canary:
        pack, persona, rep = CANARY
        print(f"\nCANARY: {pack} / {persona} r{rep}", flush=True)
        row = _fire(pack, persona, rep, env, logs, args.prefix)
        print(json.dumps(row, indent=1))
        return 0 if row["status"] in ("ok", "skipped") else 1

    results = []
    for i, (pack, persona, rep, _why) in enumerate(plan, 1):
        print(f"[{i}/{len(plan)}] {pack}_{persona}_r{rep} ...", flush=True)
        row = _fire(pack, persona, rep, env, logs, args.prefix)
        print(
            f"      -> {row['status']} ({(time.monotonic() - t0) / 60:.1f} min)",
            flush=True,
        )
        results.append(row)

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
