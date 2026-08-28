"""Entry point for both trials, in the shape `pipeline_audit.run` established.

    python -m harness.trials.run --trial latency --reps 20
    python -m harness.trials.run --trial crossed --reps 3
    python -m harness.trials.run --trial latency --dry-run

ONE MODULE, TWO TRIALS, because the box invokes them the same way and the ssh trigger should
not need to know which one it is beyond a flag. Same reason `pipeline_audit.run` takes
`--folders` rather than having a module per family.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from harness.trials.crossed import run_crossed_replay
from harness.trials.latency import run_latency_trial


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trial", required=True, choices=("latency", "crossed"))
    ap.add_argument("--reps", type=int, default=None, help="reps per cell (A3 default 20, A4 default 3)")
    ap.add_argument("--persona", default="test_audit_jordan")
    ap.add_argument("--run-id", default="", help="the id the trigger returned; becomes the Drive filename")
    ap.add_argument("--images", type=int, default=5, help="A4 only: how many of the five images to cross")
    ap.add_argument("--dry-run", action="store_true", help="print the grid and stop before any call")
    args = ap.parse_args()

    if args.trial == "latency":
        result = asyncio.run(
            run_latency_trial(
                run_id=args.run_id, reps=args.reps or 20, persona=args.persona, dry_run=args.dry_run
            )
        )
    else:
        result = asyncio.run(
            run_crossed_replay(
                run_id=args.run_id,
                reps=args.reps or 3,
                persona=args.persona,
                images=args.images,
                dry_run=args.dry_run,
            )
        )
    # The per-cell record is on disk and in Drive; stdout carries the summary only, because
    # this is read out of a log tail rather than parsed.
    slim = {k: v for k, v in result.items() if k != "cells"}
    print(json.dumps(slim, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
