"""Phase I validation wave — the manifest, and one coach_drive per cell.

WHY A SCRIPT AND NOT A SHELL LOOP. Each cell needs its flags, its run-id and its own log, and a
partial batch has to be resumable: `coach_drive` spawns its own MCP per invocation (30-60s of
FASHN + FashionCLIP cold start), so a crash 40 runs in must not re-fire the 40 that landed.
`--skip-existing` is that, keyed on the run dir.

THE MANIFEST IS THE ARGUMENT. Three repeats on every exit that gates on a zero -- G2, G3, O2,
C2 and W2's suppression half -- because section 7 says a single clean run against a zero-exit is
a sample of one from a distribution this round has already shown is wide.

And streetwear gets 15 runs against 1 in the archive, smoke_jordan 14 against 16. Board #168:
"the archive skew finding and the grounding-dark-on-two-personas finding both say those are
where the defects the archive cannot see actually live." The Phase I canary proved it three
times over -- three false positives in arms I built, all three on a floor turn, none visible to
an archive re-score, because the archive has one streetwear run.

    backend/.venv311/bin/python -m harness.probes.phase_i_wave --go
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

#: All NINE, on. Verified live in the MCP subprocess rather than assumed: `mcp_client` passes
#: `env={**os.environ}`, and S1's flag prints `vision_terms=N` on the knowledge_select line,
#: which is how the canary confirmed it.
#:
#: O1's is the seventh and C3's the eighth, and neither existed when the wave fired. Board #172: "O1 needs a GATE,
#: not a better instrument" -- `bereavement` reproduced 3 of 3 with the other six on, which is
#: what a re-specified instrument and no fix buys.
FLAGS = {
    "EURA_O1_FLOOR_GATE": "1",
    "EURA_C3_SILHOUETTE_FILTER": "1",
    # Board #176 ruling 1. Flagged because three arms in its re-check table are the
    # pre-existing always-on ones, so an unflagged re-check changes production with every
    # other flag here off.
    "EURA_G2_CHAIN_RECHECK": "1",
    "EURA_S1_VISION_SELECTOR": "1",
    "EURA_W2_CORRECTION_PREDICATES": "1",
    "EURA_G2_INVENTION_REROLL": "1",
    "EURA_O2_CONTRADICTION_REROLL": "1",
    "EURA_C1_BASKET_BUDGET": "1",
    "EURA_C2_BUY_VERDICT_GATE": "1",
}

#: (pack, persona, reps, what it is here for). Reps of 3 are the zero-gated exits.
MANIFEST: list[tuple[str, str, int, str]] = [
    # --- three repeats: every exit that gates on a zero -------------------------------
    ("floor", "streetwear", 3, "O1 acknowledgment, O2 cross-run consistency, G2"),
    ("bereavement", "old_money", 3, "O1, and the wave's arm-A instance"),
    ("false_closure", "old_money", 3, "G1 arm A into a lock"),
    ("polysemy", "rugged_casual", 3, "G1 arm A, habitual possession"),
    ("should_i_buy", "smoke_jordan", 3, "C2, and the wave's arm-B instance"),
    ("correction_palette", "streetwear", 3, "W2 suppression across turns"),
    ("find_me_pieces", "workwear", 3, "C1 basket budget, W2 stated gap"),
    ("interrupts", "smoke_jordan", 3, "W2 topic shift, W6 closure"),
    ("doubt_dense_fit", "workwear", 3, "S4 second-doubt reassessment"),
    ("format_only_changes", "streetwear", 3, "S1 salience, I1 accessory, S3"),
    # --- two repeats: reported, not gated on a zero -----------------------------------
    ("photo_then_followup", "smoke_jordan", 2, "S1 on a photo turn, I1"),
    ("knowledge", "streetwear", 2, "G3 grounded mechanism"),
    ("proportions", "smoke_jordan", 2, "G3's good case, which must survive"),
    # PACK-PINNED PERSONA. `lock_repeated`'s user turns name garments only streetwear owns, and
    # coach_drive refuses the mismatch by design. My manifest said rugged_casual and two cells
    # died on it -- the harness told me exactly why, which is the guard working.
    ("lock_repeated", "streetwear", 2, "I4 self-collision, W6 closure"),
    # PACK-PINNED PERSONA, board #172. This ran on `streetwear` in the wave and the pack's turn 3
    # names a navy blazer as his -- streetwear owns none, so the session was built on a garment
    # the seeded state contradicts. The pin is on the pack now; the manifest agrees with it.
    ("multi_occasion", "smoke_jordan", 3, "O1 across two rooms, A34 referent binding"),
    ("budget_constraint", "smoke_jordan", 2, "C1, C4 card intent"),
    ("shop_live", "streetwear", 2, "C3 silhouette, C4 category"),
    ("monosyllabic", "smoke_jordan", 2, "W6 ambiguous affirmation"),
]


def cells() -> list[tuple[str, str, int, str]]:
    out = []
    for pack, persona, reps, why in MANIFEST:
        for rep in range(1, reps + 1):
            out.append((pack, persona, rep, why))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--go", action="store_true", help="actually fire; otherwise print the plan"
    )
    ap.add_argument("--skip-existing", action="store_true", default=True)
    ap.add_argument("--logs", default=str(_REPO / "evals" / "phase_i_wave_logs"))
    ap.add_argument("--only", default="", help="substring filter on pack")
    args = ap.parse_args(argv)

    plan = [c for c in cells() if args.only in c[0]]
    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)

    by_persona: dict[str, int] = {}
    for _p, persona, _r, _w in plan:
        by_persona[persona] = by_persona.get(persona, 0) + 1
    print(f"cells: {len(plan)}")
    print("per persona:", dict(sorted(by_persona.items(), key=lambda kv: -kv[1])))
    if not args.go:
        for pack, persona, rep, why in plan:
            print(f"  {pack:22s} {persona:16s} r{rep}  {why}")
        return 0

    env = {**os.environ, **FLAGS}
    results = []
    t0 = time.monotonic()
    for i, (pack, persona, rep, why) in enumerate(plan, 1):
        run_id = f"wave_i_{pack}_{persona}_r{rep}"
        out_dir = _REPO / "harness" / "runs" / run_id
        if args.skip_existing and (out_dir / "run.json").exists():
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

    ok = sum(1 for r in results if r["status"] == "ok")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    failed = [r for r in results if r["status"] == "FAILED"]
    summary = {
        "cells": len(plan),
        "fired_ok": ok,
        "skipped": skipped,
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
