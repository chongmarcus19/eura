"""The #197 validation wave — five CD flags on, Phase K production defaults, one arm.

BOARD #200 SET THE COMPOSITION: "all six CD flags minus CD2 (so five), plus Phase K production
defaults (K1_FOCUSED_FIT on, the rest off). Canary first. Every transcript read by a human."

WHY A SEPARATE FILE FROM `cd_wave`. That one is the record of the before/after that decided each
fix, and it fires two arms over the five packs the fixes were AIMED at. This wave has a different
job and needs a different manifest: it asks whether the whole package holds up on conversations
nobody built it for. Editing `cd_wave` in place would make its artifacts unreadable (board #161).

ONE ARM, ON. The before/after is already done and reported; re-firing the control here would
double the cost to re-answer a question that has an answer. What this cannot therefore do is
attribute a regression to a specific flag — if a regression pack comes back wrong, the next step
is a paired re-fire of THAT pack, not a re-read of this one.

THE MANIFEST IS TWO HALVES.

  THE FIVE FIX CELLS, n=3. Same packs, same personas as the before/after, so the wave's
  transcripts sit beside the ones the report quotes.

  THIRTEEN REGRESSION CELLS, n=1. Packs the CD fixes were NOT aimed at, chosen where a CD fix
  plausibly reaches: anything that ends in a send-off (CD3), anything with a closure or lock
  signal (CD6), anything low-verbal (CD4), anything two-occasion (CD5), and the accessory packs
  that are CD1's falsifier in the wild. `rejection` is in twice over -- it is the pack where
  accessories are explicitly refused, which is the one place CD1 must NOT go quiet.

    backend/.venv311/bin/python -m harness.probes.cd_validation                  # print the plan
    backend/.venv311/bin/python -m harness.probes.cd_validation --canary --go
    backend/.venv311/bin/python -m harness.probes.cd_validation --go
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

from harness.probes.cd_wave import _PHASE_J_FLAGS, _PHASE_K_FLAGS  # noqa: E402
from harness.probes.cd_wave import CD_FLAGS as _CD_FLAGS  # noqa: E402
from harness.probes.phase_i_wave import FLAGS as _PHASE_I_FLAGS  # noqa: E402

#: (pack, persona, reps, why)
#:
#: PERSONA PINS ARE ENFORCED BY `coach_drive.drive()`, which raises ScenarioError on a mismatch --
#: mid-wave, on the cell, after the cells before it have already cost their model calls. Two of
#: these were wrong when the manifest was first written (`false_closure` and `lock_as_request` are
#: both pinned to old_money) and `_check_pins` below caught them before a single cell fired. It
#: runs on every invocation, including the plan-only one.
MANIFEST: list[tuple[str, str, int, str]] = [
    # --- the five fix cells, n=3 ------------------------------------------------------
    ("interrupts", "smoke_jordan", 3, "CD6 -- the closure must close"),
    ("lock_repeated", "streetwear", 3, "CD3 -- the repeated send-off"),
    ("bereavement", "old_money", 3, "CD3 register + CD1 solemn suppressor"),
    ("monosyllabic", "smoke_jordan", 3, "CD4 default + CD1 low-info suppressor"),
    ("multi_occasion", "smoke_jordan", 3, "CD5 scoped state + the repeat ask"),
    # --- regression, n=1 each ---------------------------------------------------------
    # CD1's falsifier in the wild: accessories must still be OFFERED where they earn it, and
    # must still stay gone once refused.
    ("rejection", "streetwear", 1, "CD1 -- refused accessories must not return"),
    (
        "endgame_combined",
        "old_money",
        1,
        "CD1/CD3 -- lock, then the accessory beat and the close",
    ),
    ("proportions", "workwear", 1, "CD1 -- a read that genuinely wants an accessory"),
    # CD3/CD6 reach every turn that ends in a send-off or a close.
    ("closure", "streetwear", 1, "CD3/CD6 -- the closure pack itself"),
    ("false_closure", "old_money", 1, "CD6 -- a close that is not one"),  # pinned
    ("lock_as_request", "old_money", 1, "CD6 -- a lock is not a close"),  # pinned
    ("floor", "streetwear", 1, "O1/O2 regression under the new closure routing"),
    # CD4 reaches any sparse or evasive user.
    (
        "messy",
        "rugged_casual",
        1,
        "CD4 -- vague and self-contradictory, NOT low-information",
    ),
    (
        "rushed_user",
        "smoke_jordan",
        1,
        "CD4 -- short because he is in a hurry, not because he has nothing",
    ),
    (
        "discovery",
        "old_money",
        1,
        "CD4 -- the turns that are SUPPOSED to ask questions",
    ),
    # CD5 reaches anything carrying more than one occasion or a recap.
    ("occasion_switch", "workwear", 1, "CD5 -- one occasion replaced by another"),
    (
        "recap_unresolved",
        "old_money",
        1,
        "CD5 -- a recap whose ownership is unresolved",
    ),
    # The commerce path touches the same rewriter chain CD3 and CD5 edited.
    ("should_i_buy", "smoke_jordan", 1, "C2 + the preserve_meaning brand guard"),
]

CANARY = ("interrupts", "smoke_jordan", 1, "canary")


def _check_pins(manifest=None) -> list[str]:
    """Every pinned pack must get its pinned persona, and every pack must exist.

    Checked HERE rather than discovered by `coach_drive` on the cell, because a ScenarioError
    twenty cells in has already spent the model calls for the nineteen before it.
    """
    from harness.coach_drive import PACKS

    problems = []
    for pack, persona, _reps, _why in manifest or MANIFEST:
        spec = PACKS.get(pack)
        if spec is None:
            problems.append(f"{pack}: no such pack")
            continue
        pinned = spec.get("persona")
        if pinned and pinned != persona:
            problems.append(f"{pack}: pinned to {pinned}, manifest says {persona}")
    return problems


def cells(manifest=None):
    return [
        (p, persona, rep, why)
        for p, persona, reps, why in (manifest or MANIFEST)
        for rep in range(1, reps + 1)
    ]


def _env() -> dict[str, str]:
    """Five CD flags ON. CD2 is not in `CD_FLAGS` any more -- it was removed at board #200."""
    env = {
        **os.environ,
        **_PHASE_I_FLAGS,
        **_PHASE_J_FLAGS,
        **_PHASE_K_FLAGS,
        **_CD_FLAGS,
    }
    assert "EURA_CD2_DOUBT_NEW_OBSERVATION" not in _CD_FLAGS, (
        "CD2 is dead; it must not arm here"
    )
    return env


def _fire(pack, persona, rep, logs, prefix):
    run_id = f"{prefix}_{pack}_{persona}_r{rep}"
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
        "--backend",
        str(_REPO / "backend"),
        "--run-id",
        run_id,
    ]
    with open(log, "w") as fh:
        proc = subprocess.run(
            cmd, cwd=str(_REPO), env=_env(), stdout=fh, stderr=subprocess.STDOUT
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
    ap.add_argument(
        "--prefix",
        default="cdv",
        help="NEW prefix per pass; never re-fire under an old one",
    )
    ap.add_argument("--logs", default=str(_REPO / "evals" / "cd_validation_logs"))
    args = ap.parse_args(argv)

    plan = [(CANARY[0], CANARY[1], 1, "canary")] if args.canary else cells()
    plan = [c for c in plan if args.only in c[0]]
    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)

    problems = _check_pins()
    if problems:
        print("MANIFEST INVALID — nothing fired:")
        for line in problems:
            print(f"  {line}")
        return 1

    armed = sorted(k for k in _CD_FLAGS)
    print(f"cells: {len(plan)}   prefix: {args.prefix}")
    print(f"armed: {', '.join(armed)}")
    if not args.go:
        for pack, persona, rep, why in plan:
            print(f"  {pack:20s} {persona:14s} r{rep}  {why}")
        return 0

    t0, results = time.monotonic(), []
    for i, (pack, persona, rep, _why) in enumerate(plan, 1):
        print(f"[{i}/{len(plan)}] {pack}/{persona} r{rep} ...", flush=True)
        r = _fire(pack, persona, rep, logs, args.prefix)
        results.append(r)
        print(
            f"      -> {r['status']} ({(time.monotonic() - t0) / 60:.1f} min)",
            flush=True,
        )

    failed = [r for r in results if r["status"] == "FAILED"]
    summary = {
        "prefix": args.prefix,
        "armed": armed,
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
