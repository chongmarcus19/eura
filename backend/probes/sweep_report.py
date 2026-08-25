"""Read a sweep directory and print one line per run, plus what each run licenses.

    backend/.venv311/bin/python -m probes.sweep_report evals/predication_r1_sweep

X5's statuses and X1's licensing exist so a reader can tell a clean run from one that
merely finished. That is only true if something prints them together, which is what this
does — the design log's own rule that a value computed and never surfaced is not
finished.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    root = Path(argv[1] if len(argv) > 1 else "evals/predication_r1_sweep")
    rows = []
    for d in sorted(root.iterdir()):
        card = d / "scorecard.json"
        if not card.is_file():
            rows.append((d.name, "?", "INCOMPLETE", "no scorecard", "", d.name))
            continue
        s = json.loads(card.read_text(encoding="utf-8"))
        rows.append(
            (
                s.get("pack") or "(no pack)",
                s.get("persona_id", "?"),
                s.get("gate", "?"),
                s.get("run_status", "?"),
                (s.get("gate_reason") or "")[:52],
                d.name,
            )
        )

    print(f"{'pack':30} {'persona':14} {'gate':11} {'run status':34} reason")
    for pack, persona, gate, status, reason, _ in sorted(rows):
        print(f"{pack:30} {persona:14} {gate:11} {status:34} {reason}")

    print()
    gates = [r[2] for r in rows]
    print(
        f"{len(rows)} run(s): {gates.count('PASS')} PASS, {gates.count('FAIL')} FAIL, {gates.count('UNVERIFIED')} UNVERIFIED"
    )
    unlicensed = [r[0] for r in rows if r[3] not in ("valid completion", "product-gate failure")]
    if unlicensed:
        print(f"naturalness metrics NOT licensed for: {', '.join(sorted(set(unlicensed)))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
