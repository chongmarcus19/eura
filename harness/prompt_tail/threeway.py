#!/usr/bin/env python
"""HEAD vs reorder-only (rung 1) vs reorder+relocate (rung 3), on ONE pack set.

All three configurations, two runs each, restricted to the packs clean in all six runs so
the arms are comparable to each other and not just to HEAD. `spread` is the largest
within-configuration range across the three — the floor below which a delta is unmeasured.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from aggregate import contaminated, load, pool  # noqa: E402

ARMS = {
    "HEAD": ("before", "before2"),
    "rung1 reorder": ("reorder", "reorder2"),
    "rung3 relocate": ("after", "after2"),
}
RATES = {
    "density breaches": "density (class,pack) measured",
    "over-cap turns": "spoken turns",
}


def main() -> int:
    runs = {a: load(a) for group in ARMS.values() for a in group}
    common = set.intersection(*(set(r) for r in runs.values()))
    clean = sorted(
        p for p in common if not any(contaminated(r[p]) for r in runs.values())
    )
    print(f"{len(clean)} packs clean in all SIX runs\n")

    pooled = {
        g: [pool({p: runs[a][p] for p in clean}) for a in arms]
        for g, arms in ARMS.items()
    }
    keys = [k for k in pooled["HEAD"][0] if k != "packs"]

    head = pooled["HEAD"]
    print(f"{'instrument':<34}{'HEAD':>14}{'rung1':>14}{'rung3':>14}{'Δ1':>7}{'Δ3':>7}")
    for k in keys:
        cols, means = [], {}
        for g in ARMS:
            v = [pooled[g][i][k] for i in (0, 1)]
            means[g] = sum(v) / 2
            cols.append(f"[{v[0]},{v[1]}]")
        spread = max(abs(pooled[g][0][k] - pooled[g][1][k]) for g in ARMS)
        d1, d3 = (
            means["rung1 reorder"] - means["HEAD"],
            means["rung3 relocate"] - means["HEAD"],
        )

        def mark(d):
            return f"{d:+.1f}" + ("*" if abs(d) > spread else " ")

        if means["HEAD"] == means["rung1 reorder"] == means["rung3 relocate"]:
            continue
        print(
            f"{k:<34}{cols[0]:>14}{cols[1]:>14}{cols[2]:>14}{mark(d1):>7}{mark(d3):>7}"
        )
    print("\n* = moved further than any configuration moved on a rerun of itself.")
    print("Rows identical across all three are omitted.")
    for k, denom in RATES.items():
        for g in ARMS:
            n = sum(pooled[g][i][k] for i in (0, 1))
            d = sum(pooled[g][i][denom] for i in (0, 1))
            print(f"{k} rate — {g:<16}{n}/{d} = {n / d:.1%}" if d else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
