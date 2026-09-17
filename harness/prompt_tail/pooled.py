#!/usr/bin/env python
"""Two runs per arm, pooled — the only way to read a small delta at this noise level.

HEAD against itself moved eight pack gate verdicts and fourteen ungrounded phrases, so a
one-run-per-cell comparison cannot distinguish a rule that changed weight from a sampling
draw. This pools both replicates per arm and reports, per instrument, the WITHIN-ARM
spread beside the BETWEEN-ARM delta. A delta smaller than the spread is not a finding.
"""

import json, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from aggregate import DENSITY_CLASSES, contaminated, load, pool  # noqa: E402

import os

BEFORE = tuple(os.environ.get("A_ARMS", "before,before2").split(","))
AFTER = tuple(os.environ.get("B_ARMS", "after,after2").split(","))


def main() -> int:
    runs = {a: load(a) for a in BEFORE + AFTER}
    print(f"A={BEFORE}  vs  B={AFTER}")
    common = set.intersection(*(set(r) for r in runs.values()))
    dirty = {p for p in common for r in runs.values() if contaminated(r[p])}
    clean = sorted(common - dirty)
    print(
        f"{len(clean)} packs clean in ALL FOUR runs ({len(dirty)} excluded for infra fallback)\n"
    )

    pooled = {a: pool({p: runs[a][p] for p in clean}) for a in runs}
    keys = [k for k in pooled["before"] if k != "packs"]

    print(f"{'instrument':<34}{'before':>16}{'after':>16}{'Δ mean':>9}{'verdict':>12}")
    for k in keys:
        b = [pooled[a][k] for a in BEFORE]
        f = [pooled[a][k] for a in AFTER]
        bm, fm = sum(b) / 2, sum(f) / 2
        spread = max(abs(b[0] - b[1]), abs(f[0] - f[1]))  # within-arm run-to-run range
        delta = fm - bm
        verdict = "SIGNAL" if abs(delta) > spread else "noise"
        if delta == 0:
            verdict = "flat"
        print(f"{k:<34}{str(b):>16}{str(f):>16}{delta:>+9.1f}{verdict:>12}")
    print(
        "\nverdict = |Δ mean| vs the larger within-arm range. SIGNAL means the change moved it"
    )
    print("further than either arm moved on a rerun of itself.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
