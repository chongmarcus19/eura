#!/usr/bin/env python
"""Sonnet-only before/after sweep — §5 of EURA_PROMPT_TAIL_STABILISATION_PLAN.

Same 31 scripted packs, same personas, same DB, both arms. Only the prompt
assembly differs: `after` is the working tree, `before` is a clean worktree at
HEAD. Scripted packs mean the USER's words are byte-identical across arms, so
every difference is Eura's.
"""

import argparse, json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PACKS = [
    # opening / discovery
    "baseline",
    "discovery",
    "exploration",
    # formality floors
    "floor",
    "floor_accept",
    "floor_first_turn",
    "bereavement",
    # disagreement / opinion-hold
    "rejection",
    "eura_is_wrong",
    "rejects_taste",
    "correction",
    # closure + accessory sequencing
    "closure",
    "false_closure",
    "endgame_combined",
    # weather
    "cold_weather",
    # emotional handling
    "fit_concern",
    "life_transition",
    # messy / monosyllabic
    "messy",
    "monosyllabic",
    "rushed_user",
    "interrupts",
    # knowledge + trend literacy
    "knowledge",
    "trend_literacy",
    "celebrity_decode",
    "what_do_you_know",
    # commerce
    "should_i_buy",
    "budget_constraint",
    "own_then_buy",
    "post_purchase_doubt",
    # wardrobe grounding
    "warm_closet",
    "owns_it_already",
]
assert len(PACKS) == 31, len(PACKS)

ROOT = Path(__file__).resolve().parent


# Packs that PIN a persona: their scripted user turns name garments only that persona
# owns, and coach_drive refuses the mismatch rather than measure a run where the user
# references a wardrobe he does not have. These nine are also what gives the sweep its
# four non-default taste lanes.
PINNED = {
    "floor_accept": "streetwear",
    "floor_first_turn": "streetwear",
    "false_closure": "old_money",
    "endgame_combined": "old_money",
    "fit_concern": "rugged_casual",
    "what_do_you_know": "old_money",
    "own_then_buy": "old_money",
    "warm_closet": "old_money",
    "owns_it_already": "workwear",
}


def run_one(arm: str, backend: Path, pack: str, out: Path) -> tuple[str, int, str]:
    env = {
        **os.environ,
        "DATABASE_URL": f"postgresql://{os.environ['USER']}@localhost:5432/eura_test",
        # Non-empty sentinels short-circuit auth._hydrate_env, so the uploader raises
        # DriveNotConfigured and publish.py SKIPS cleanly. 62 folders of local
        # regression runs do not belong in the shared Drive.
        "GOOGLE_OAUTH_CLIENT_ID": "disabled",
        # Arms named reorder* run rung 1: conditionals reordered, tail NOT relocated.
        **({"EURA_TAIL_IN_SYSTEM": "1"} if arm.startswith("reorder") else {}),
        # Arms named terra* route persona_response to gpt-5.6-terra via the external shim.
        **(
            {
                "EURA_TERRA_PERSONA": "1",
                "PYTHONPATH": str(ROOT / "shim") + ":" + str(backend),
            }
            if arm.startswith("terra")
            else {}
        ),
        "GOOGLE_OAUTH_CLIENT_SECRET": "disabled",
        "GOOGLE_OAUTH_REFRESH_TOKEN": "disabled",
    }
    t0 = time.time()
    p = subprocess.run(
        [
            str(backend / ".venv311/bin/python"),
            "-m",
            "harness.coach_drive",
            "--persona",
            PINNED.get(pack, "smoke_jordan"),
            "--pack",
            pack,
            "--backend",
            str(backend),
            "--out",
            str(out),
            "--run-id",
            pack,
        ],
        cwd=str(backend.parent),
        env=env,
        capture_output=True,
        text=True,
    )
    tail = (p.stdout or "")[-400:] + (p.stderr or "")[-400:]
    print(f"[{arm}] {pack:<22} rc={p.returncode} {time.time() - t0:5.0f}s", flush=True)
    if p.returncode != 0:
        (out / f"{pack}.err.log").write_text(tail)
    return pack, p.returncode, tail


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True)
    ap.add_argument("--backend", type=Path, required=True)
    ap.add_argument("--jobs", type=int, default=2)
    a = ap.parse_args()

    out = ROOT / f"runs_{a.arm}"
    out.mkdir(parents=True, exist_ok=True)
    todo = [p for p in PACKS if not (out / p / "scorecard.json").exists()]
    print(
        f"arm={a.arm} backend={a.backend} packs={len(todo)}/{len(PACKS)} jobs={a.jobs}",
        flush=True,
    )

    with ThreadPoolExecutor(max_workers=a.jobs) as ex:
        results = list(ex.map(lambda p: run_one(a.arm, a.backend, p, out), todo))

    bad = [(p, t[:200]) for p, rc, t in results if rc != 0]
    print(f"\narm={a.arm} done. failures={len(bad)}")
    for p, t in bad:
        print(f"  !! {p}: {t}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
