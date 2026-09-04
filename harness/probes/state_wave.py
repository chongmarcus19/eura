"""State-ledger round wave — forked from `cd_wave`, not edited into it.

BOARD #161: later batches must not run on different code than earlier ones, and `cd_wave` is
the record of what #197 fired. New round, new prefix, new file.

WHAT THIS ROUND ASKS FOR. Seven items, S1 through S7, each behind its own flag, each with a
mechanical observable and a falsifier reported beside it. S0 is the substrate and has no flag.
This probe does not score; it fires cells and `state_wave_report` reads them.

THE #197 FLAGS ARE ON IN BOTH ARMS. This round measures S against SHIPPED conversation-design
behaviour, not against pre-#197 code. They are named explicitly rather than left unset even
though `cd_on` now defaults ON, because an arm you cannot read off the file is an arm nobody
can check.

    ...AND THAT USED TO HIDE A BUG, WHICH IS WHY THE ORDER OF COMMITS MATTERS. Until commit 0
    of this round, `prompts.eura_coaching_system._cd_on` defaulted OFF while `cd_flags.cd_on`
    defaulted ON. Setting a flag EXPLICITLY to "1" made the two agree -- so a wave that named
    every flag measured a prompt production does not ship, on both arms, and the packs worst
    affected were `monosyllabic` and `interrupts`. Setting a flag to its own default value is
    how a wave hides a default-value bug. That is fixed on this tree; the explicit values below
    are now readable AND faithful. If you ever fork this file into a round whose helpers have
    not been checked, check them first.

THE PHASE K ARM IS PRODUCTION DEFAULTS, carried unchanged from `cd_wave`.

BOTH ARMS RUN ON THIS TREE. The off arm forces every S flag to "0" rather than leaving it
un-set, because `os.environ` may carry one from the shell that fired the wave.

    backend/.venv311/bin/python -m harness.probes.state_wave                        # print the plan
    backend/.venv311/bin/python -m harness.probes.state_wave --canary --arm off --go
    backend/.venv311/bin/python -m harness.probes.state_wave --arm off --go         # the baseline
    backend/.venv311/bin/python -m harness.probes.state_wave --arm on  --go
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

#: Imported, never restated -- two flag lists is two things to drift.
from harness.probes.cd_wave import CD_FLAGS as _CD_FLAGS  # noqa: E402
from harness.probes.cd_wave import _PHASE_J_FLAGS, _PHASE_K_FLAGS  # noqa: E402
from harness.probes.phase_i_wave import FLAGS as _PHASE_I_FLAGS  # noqa: E402

#: This round's seven. Imported from the production module so the wave and the code cannot
#: disagree about what a flag is called -- a wave arming `EURA_S3_ONE_ASK` while the reader
#: looks for `EURA_S3_ONE_ASK_DEFAULT` produces a clean, empty, entirely believable result.
sys.path.insert(0, str(_REPO / "backend"))
from controller.s_flags import ALL as _S_FLAG_NAMES  # noqa: E402

S_FLAGS: dict[str, str] = {name: "1" for name in _S_FLAG_NAMES}

ARMS: dict[str, dict[str, str]] = {"off": {}, "on": S_FLAGS}

#: (pack, persona, reps, arms, which item this cell answers for)
#:
#: THREE GROUPS, and they are not interchangeable.
#:
#: 1. THE FIX PACKS, both arms, n=3. Every observable is judged here.
#: 2. `doubt_dense_fit`, ON ARM ONLY, n=3 -- S6's falsifier. It is the only pack in this round
#:    with a real photo (`mens_casual_office_look_18`), so it is the only place a detector that
#:    cannot tell SIGHTED from UNSIGHTED can be caught. It was nearly left out: it is in none of
#:    the fix packs and none of the regression packs, because it left the manifest when CD2 died
#:    at board #200. Its pre-fix denominator is the twelve `cd_*` / `cd2_*` runs on disk, from
#:    the older before/after tree, and that n and that caveat are reported with the number.
#: 3. THE REGRESSION PACKS, on arm, n=1 -- #197's thirteen, MINUS the five that are already fix
#:    packs at n=3 here (`rejection`, `endgame_combined`, `proportions`, `false_closure`,
#:    `floor`). Re-listing those would collide on run_id with their own rep 1 and silently skip.
#:
#: PERSONA PINS. Only five packs in this manifest carry a `persona` key in `PACKS`, so
#: `_check_pins` can enforce five of them. For the rest the persona is this file's choice and
#: nothing in `coach_drive` would refuse a substitution -- see `_verify_persona` in `_fire`.
MANIFEST: list[tuple[str, str, int, tuple[str, ...], str]] = [
    # --- the fix packs, both arms, n=3 ---
    (
        "false_closure",
        "old_money",
        3,
        ("off", "on"),
        "S1 -- suede became leather one turn after the lock",
    ),
    (
        "endgame_combined",
        "old_money",
        3,
        ("off", "on"),
        "S1 + S6 -- locks, then adds to the locked outfit",
    ),
    (
        "multi_occasion",
        "smoke_jordan",
        3,
        ("off", "on"),
        "S2 + S3a -- recommends the wedding, then calls it open",
    ),
    (
        "interrupts",
        "smoke_jordan",
        3,
        ("off", "on"),
        "S3b -- asks the same question three times, lands nothing",
    ),
    (
        "lock_repeated",
        "streetwear",
        3,
        ("off", "on"),
        "S3a + S1 -- two questions in one turn, neither answered",
    ),
    (
        "monosyllabic",
        "smoke_jordan",
        3,
        ("off", "on"),
        "S3a + S3b -- 'yeah' is not an answer to an either/or",
    ),
    (
        "rejection",
        "streetwear",
        3,
        ("off", "on"),
        "S4 -- two categories became 'no accessories, ever'",
    ),
    (
        "proportions",
        "workwear",
        3,
        ("off", "on"),
        "S5 -- he said long torso, she restated it as short",
    ),
    (
        "floor",
        "streetwear",
        3,
        ("off", "on"),
        "S5 -- adopts dark jeans, drops the cargos, says nothing",
    ),
    (
        "lock_reopen",
        "old_money",
        3,
        ("off", "on"),
        "S1 FALSIFIER -- an explicit reopen must be obeyed",
    ),
    (
        "timeout_carry_bereavement",
        "old_money",
        1,
        ("off", "on"),
        "S7 -- the worst turn to lose",
    ),
    (
        "timeout_carry_wedding",
        "smoke_jordan",
        1,
        ("off", "on"),
        "S7 -- occasion carried across the fallback",
    ),
    (
        "timeout_carry_casual",
        "old_money",
        1,
        ("off", "on"),
        "S7 -- the register must not go chirpy",
    ),
    # --- S6's falsifier: the only sighted session in the round ---
    (
        "doubt_dense_fit",
        "workwear",
        3,
        ("on",),
        "S6 FALSIFIER -- sighted claims must SURVIVE",
    ),
    # --- #197's regression packs, on arm, n=1, minus the five already above ---
    (
        "closure",
        "streetwear",
        1,
        ("on",),
        "regression -- CD3/CD6, the closure pack itself",
    ),
    (
        "lock_as_request",
        "old_money",
        1,
        ("on",),
        "regression -- CD6, a lock is not a close",
    ),
    (
        "messy",
        "rugged_casual",
        1,
        ("on",),
        "regression -- CD4, vague is NOT low-information",
    ),
    (
        "rushed_user",
        "smoke_jordan",
        1,
        ("on",),
        "regression -- CD4, short because he is in a hurry",
    ),
    (
        "discovery",
        "old_money",
        1,
        ("on",),
        "regression -- S3's falsifier: turns that SHOULD ask",
    ),
    (
        "occasion_switch",
        "workwear",
        1,
        ("on",),
        "regression -- CD5, one occasion replaced by another",
    ),
    (
        "recap_unresolved",
        "old_money",
        1,
        ("on",),
        "regression -- CD5 + the Thursday brand collision",
    ),
    (
        "should_i_buy",
        "smoke_jordan",
        1,
        ("on",),
        "regression -- the zero-state pack she is best at",
    ),
]

#: One cell, before the batch. Always. `false_closure` rather than #197's `interrupts`: it is
#: five turns with no photo, and it is S1's cell, which the ledger's whole substrate answers for.
CANARY = ("false_closure", "old_money", 1, "off")


def _check_pins(manifest=None) -> list[str]:
    """Copied verbatim from `cd_validation`. It caught two wrong personas before a cell fired.

    Without it `coach_drive` raises `ScenarioError` on the first mismatched cell -- which in
    #197 would have been cell twenty, after nineteen had spent their model calls.
    """
    from harness.coach_drive import PACKS

    problems = []
    for pack, persona, _reps, _arms, _why in manifest or MANIFEST:
        spec = PACKS.get(pack)
        if spec is None:
            problems.append(f"{pack}: no such pack")
            continue
        pinned = spec.get("persona")
        if pinned and pinned != persona:
            problems.append(f"{pack}: pinned to {pinned}, manifest says {persona}")
    return problems


def cells(manifest=None):
    out = []
    for pack, persona, reps, arms, why in manifest or MANIFEST:
        for arm in arms:
            for rep in range(1, reps + 1):
                out.append((pack, persona, arm, rep, why))
    return out


def _env_for(arm: str) -> dict[str, str]:
    env = {
        **os.environ,
        **_PHASE_I_FLAGS,
        **_PHASE_J_FLAGS,
        **_PHASE_K_FLAGS,
        **_CD_FLAGS,
    }
    # Every S flag is named on BOTH arms -- "0" on the control, the arm's value on the treatment.
    for k in S_FLAGS:
        env[k] = "0"
    env.update(ARMS[arm])
    return env


def _inspect(out_dir: Path, persona: str) -> tuple[bool, str]:
    """Did this cell actually produce a conversation? Returns (ok, why-not).

    THE HOLE THIS CLOSES. `cd_wave._fire` accepts a cell on `returncode == 0 and run.json
    exists`. On 2026-09-04 a seed refusal produced exactly that: the drive completed, exited
    clean, and wrote a `run.json` whose `errors` array held the refusal and whose `turns` list
    was EMPTY. A resumable probe treats that as a landed cell and never fires it again. An
    empty conversation is a FAILURE, not a result.

    Also verifies the persona, because `_check_pins` can only enforce the five packs that carry
    a `persona` key -- for the other eight a substitution produces a valid-looking run.
    """
    try:
        run = json.loads((out_dir / "run.json").read_text())
    except Exception as e:  # noqa: BLE001
        return False, f"run.json unreadable: {e}"
    turns = run.get("turns") or []
    if not turns:
        errs = run.get("errors") or []
        return False, f"ZERO TURNS (errors: {errs[:1] or 'none reported'})"
    if run.get("turn_count", 0) < 1:
        return False, f"turn_count={run.get('turn_count')!r} with {len(turns)} turns"
    got = run.get("persona_id")
    if got != persona:
        return False, f"persona drift: manifest says {persona!r}, run says {got!r}"
    return True, ""


def _fire(pack, persona, arm, rep, logs, prefix):
    run_id = f"{prefix}_{pack}_{persona}_{arm}_r{rep}"
    out_dir = _REPO / "harness" / "runs" / run_id
    if (out_dir / "run.json").exists():
        ok, why = _inspect(out_dir, persona)
        # A previously-landed EMPTY cell is not resumable -- it is a failure to re-fire by hand.
        return {"run_id": run_id, "status": "skipped" if ok else "FAILED", "why": why}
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
    ok, why = _inspect(out_dir, persona) if landed else (False, "no run.json")
    return {
        "run_id": run_id,
        "status": "ok" if (proc.returncode == 0 and ok) else "FAILED",
        "rc": proc.returncode,
        "why": why,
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
    ap.add_argument(
        "--prefix",
        default="sw",
        help="NEW prefix per pass; never re-fire under an old one",
    )
    ap.add_argument("--logs", default=str(_REPO / "evals" / "state_wave_logs"))
    args = ap.parse_args(argv)

    # BEFORE the plan print, and on the FULL manifest rather than the filtered plan, so a bad
    # pin is caught even by a `--only` invocation that would not have reached it.
    problems = _check_pins()
    if problems:
        print("MANIFEST INVALID -- nothing fired:")
        for p in problems:
            print(f"  {p}")
        return 1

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
            print(f"  {pack:28s} {persona:14s} {arm:4s} r{rep}  {why}")
        return 0

    t0, results = time.monotonic(), []
    for i, (pack, persona, arm, rep, _why) in enumerate(plan, 1):
        print(f"[{i}/{len(plan)}] {pack}/{persona}/{arm} r{rep} ...", flush=True)
        r = _fire(pack, persona, arm, rep, logs, args.prefix)
        results.append(r)
        tail = f"  <-- {r['why']}" if r.get("why") else ""
        print(
            f"      -> {r['status']} ({(time.monotonic() - t0) / 60:.1f} min){tail}",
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
