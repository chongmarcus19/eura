"""Phase J validation wave — forked from phase_i_wave, not edited into it.

BOARD #161: later batches must not run on different code than earlier ones. `phase_i_wave` is the
record of what Phase I fired; changing it in place would make the Phase I artifacts unreadable.

THREE THINGS THIS HAS THAT PHASE I'S DOES NOT, all of them planned before the first cell fired:

  1. PER-CELL FLAGS. `phase_i_wave` builds ONE global `env = {**os.environ, **FLAGS}`, so every
     cell runs the same arm. Phase J's J1/J2 comparison needs four arms on the same packs, which
     that shape cannot express.

  2. THE ARM IN THE RUN ID. Resumability keys on `runs/<run_id>/run.json`, so without an arm
     segment `--skip-existing` treats two arms of one cell as the same run and silently drops
     three quarters of the wave.

  3. `--only` FROM THE FIRST COMMIT. Its absence in `phase_i_closing` cost a re-fire: a one-pack
     request started all 23 cells and died on an unrecognised argument.

    backend/.venv311/bin/python -m harness.probes.phase_j_wave            # print the plan
    backend/.venv311/bin/python -m harness.probes.phase_j_wave --canary --go
    backend/.venv311/bin/python -m harness.probes.phase_j_wave --go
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

#: Phase I's nine, which shipped and must not regress.
from harness.probes.phase_i_wave import FLAGS as _PHASE_I_FLAGS  # noqa: E402

#: Phase J's items. All default OFF in code; the wave turns them on per arm.
J_FLAGS = {
    "EURA_J05_MINOR_RUNG": "1",  # J0.5 — the observation records how a garment sits
    "EURA_J5_CLOSURE_ROTATION": "1",  # J5 — a repeated send-off is rotated
    "EURA_J6_CLAIM_ABSTENTION": "1",  # J6b — no construction claim from a title
    "EURA_C3_SILHOUETTE_FILTER": "1",  # J6a — Phase I wired it, never validated it at width
}

#: (arm name, extra env). `off` is the Phase I end state -- the honest comparison point, because
#: the archive was scored on code that predates board #176's chain re-check.
ARMS: dict[str, dict[str, str]] = {
    "off": {},
    "on": J_FLAGS,
}

#: (pack, persona, reps, arms, why)
MANIFEST: list[tuple[str, str, int, tuple[str, ...], str]] = [
    # --- the J-item exits, both arms ------------------------------------------------
    (
        "find_me_pieces",
        "workwear",
        3,
        ("off", "on"),
        "J6b claim abstention, J6c C1 live",
    ),
    (
        "shop_live",
        "streetwear",
        2,
        ("off", "on"),
        "J6a C3 filter, J6b, the async decouple",
    ),
    (
        "bereavement",
        "old_money",
        3,
        ("off", "on"),
        "J5 the repeated send-off, O1 regression",
    ),
    (
        "format_only_changes",
        "streetwear",
        3,
        ("off", "on"),
        "J0.5 on the labelled frames",
    ),
    # --- regression: Phase I exits that must not flip -------------------------------
    (
        "polysemy",
        "rugged_casual",
        3,
        ("off", "on"),
        "G1 arm A -- the round's motivating example",
    ),
    ("should_i_buy", "smoke_jordan", 1, ("on",), "C2"),
    ("correction_palette", "streetwear", 1, ("on",), "W2"),
    ("floor", "streetwear", 1, ("on",), "O1, O2"),
    ("lock_repeated", "streetwear", 1, ("on",), "W6 closure, J5's neighbour"),
    ("interrupts", "smoke_jordan", 1, ("on",), "J5 closure signals"),
]

CANARY = ("find_me_pieces", "workwear", 1, "on")


def cells(manifest=None):
    out = []
    for pack, persona, reps, arms, why in manifest or MANIFEST:
        for arm in arms:
            for rep in range(1, reps + 1):
                out.append((pack, persona, arm, rep, why))
    return out


def _fire(pack, persona, arm, rep, logs, prefix):
    run_id = f"{prefix}_{pack}_{persona}_{arm}_r{rep}"
    out_dir = _REPO / "harness" / "runs" / run_id
    if (out_dir / "run.json").exists():
        return {"run_id": run_id, "status": "skipped"}
    env = {**os.environ, **_PHASE_I_FLAGS, **ARMS[arm]}
    # THE OFF ARM MUST BE OFF, not merely un-set: os.environ may carry a flag from the shell that
    # fired the wave, and a comparison whose control arm inherited the treatment is worse than no
    # comparison at all.
    if arm == "off":
        for k in J_FLAGS:
            env[k] = "0"
    log = logs / f"{run_id}.log"
    cmd = [
        sys.executable,
        "-m",
        "harness.coach_drive",
        "--persona",
        persona,
        "--pack",
        pack,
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
    ap.add_argument(
        "--go", action="store_true", help="actually fire; otherwise print the plan"
    )
    ap.add_argument(
        "--canary", action="store_true", help="one cell, before the batch. Always."
    )
    ap.add_argument("--only", default="", help="substring filter on pack")
    ap.add_argument("--arm", default="", help="restrict to one arm")
    ap.add_argument("--prefix", default="wave_j")
    ap.add_argument("--logs", default=str(_REPO / "evals" / "phase_j_wave_logs"))
    args = ap.parse_args(argv)

    plan = [(CANARY[0], CANARY[1], CANARY[3], 1, "canary")] if args.canary else cells()
    plan = [c for c in plan if args.only in c[0] and (not args.arm or c[2] == args.arm)]
    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)

    by_arm: dict[str, int] = {}
    for _p, _pe, arm, _r, _w in plan:
        by_arm[arm] = by_arm.get(arm, 0) + 1
    print(f"cells: {len(plan)}   per arm: {by_arm}")
    if not args.go:
        for pack, persona, arm, rep, why in plan:
            print(f"  {pack:22s} {persona:14s} {arm:4s} r{rep}  {why}")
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
