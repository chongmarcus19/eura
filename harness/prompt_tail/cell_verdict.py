#!/usr/bin/env python
"""The shipping cell, pooled 2v2, with every delta read against its own noise floor.

Two replicates per configuration. A checkpoint is only a FINDING if it regresses in BOTH
replicates AND by more than that checkpoint moved when a configuration was rerun against
itself. §6.3's unit of comparison, with §7.6's noise discipline on top.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import register_62 as R  # noqa: E402

A, B = ("before", "before2"), ("terra", "terra2")
runs = {a: R.load(a) for a in A + B}
packs = sorted(set.intersection(*(set(r) for r in runs.values())))
rows = list(runs[A[0]][packs[0]])
print(f"SHIPPING CELL — Sonnet+HEAD  vs  terra+new prompt")
print(f"{len(packs)} packs clean in all four runs, 2 replicates per side\n")
print(
    f"{'checkpoint (register ID)':<34}{'Sonnet miss':>13}{'terra miss':>12}{'noise':>8}   verdict"
)

findings = []
for row in rows:
    vals = {
        k: [[runs[a][p][row] for p in packs] for a in grp]
        for k, grp in (("A", A), ("B", B))
    }
    if R.READ in vals["A"][0]:
        continue
    if row.startswith(("VS-C1", "VS-J1", "VS-A8")):
        tot = {
            k: [sum(int(str(x).split("/")[0]) for x in rep) for rep in vals[k]]
            for k in vals
        }
        d = sum(tot["B"]) / 2 - sum(tot["A"]) / 2
        noise = max(abs(tot["A"][0] - tot["A"][1]), abs(tot["B"][0] - tot["B"][1]))
        v = "same" if abs(d) <= noise else ("terra BETTER" if d < 0 else "terra WORSE")
        print(
            f"{row:<34}{str(tot['A']):>13}{str(tot['B']):>12}{noise:>8}   {v}  (count)"
        )
        continue
    miss = {k: [rep.count(R.MISS) for rep in vals[k]] for k in vals}
    noise = max(abs(miss["A"][0] - miss["A"][1]), abs(miss["B"][0] - miss["B"][1]))
    d = sum(miss["B"]) / 2 - sum(miss["A"]) / 2
    both = (miss["B"][0] > miss["A"][0]) and (miss["B"][1] > miss["A"][1])
    if both and abs(d) > noise:
        v, f = "FINDING", True
    elif abs(d) <= noise:
        v, f = "same (inside noise)", False
    else:
        v, f = ("terra better" if d < 0 else "not reproducible"), False
    if f:
        findings.append(row)
    print(f"{row:<34}{str(miss['A']):>13}{str(miss['B']):>12}{noise:>8}   {v}")

print()
print(
    "noise = the largest this checkpoint moved when a configuration was rerun against ITSELF."
)
print("A FINDING must regress in BOTH replicates and by more than that.\n")
print(f"REPRODUCIBLE REGRESSIONS: {findings or 'none'}")
