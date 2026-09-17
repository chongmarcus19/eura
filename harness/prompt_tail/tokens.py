#!/usr/bin/env python
"""What the change actually costs, from the sweep's own usage records.

Every harness turn writes `usage` with input_tok / output_tok / cache_read / cache_write,
so the arms already measured this — no new run needed. Sonnet 4.6 list prices; cache write
is 1.25x input at the 5m TTL this repo defaults to, cache read is 0.1x.
"""

import json, sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IN, OUT = 3.00 / 1e6, 15.00 / 1e6
WRITE, READ = IN * 1.25, IN * 0.10

ARMS = {
    "HEAD": ("before", "before2"),
    "rung1 reorder only": ("reorder", "reorder2"),
    "rung3 reorder+relocate": ("after", "after2"),
}


def usage(arm):
    tot = defaultdict(int)
    turns = 0
    for f in sorted((ROOT / f"runs_{arm}").glob("*/run.json")):
        for t in json.loads(f.read_text()).get("turns") or []:
            u = t.get("usage") or {}
            if u.get("provider") != "anthropic":
                continue
            turns += 1
            for k in ("input_tok", "output_tok", "cache_read", "cache_write"):
                tot[k] += u.get(k) or 0
    return tot, turns


print(
    f"{'configuration':<24}{'turns':>6}{'uncached in':>13}{'cache read':>12}{'cache write':>12}{'$/turn':>10}{'vs HEAD':>9}"
)
base = None
for name, arms in ARMS.items():
    tot, turns = defaultdict(int), 0
    for a in arms:
        t, n = usage(a)
        for k, v in t.items():
            tot[k] += v
        turns += n
    cost = (
        tot["input_tok"] * IN
        + tot["output_tok"] * OUT
        + tot["cache_read"] * READ
        + tot["cache_write"] * WRITE
    )
    per = cost / turns
    base = base or per
    print(
        f"{name:<24}{turns:>6}{tot['input_tok'] // turns:>13,}{tot['cache_read'] // turns:>12,}"
        f"{tot['cache_write'] // turns:>12,}{per:>10.4f}{base / per:>8.2f}x"
    )

print(
    "\nper-turn averages. 'uncached in' is what is paid at FULL input price every turn."
)
