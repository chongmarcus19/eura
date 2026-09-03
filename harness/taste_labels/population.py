"""The labelled-frame population, recorded rather than hard-coded.

WHY THIS EXISTS. `test_accessory_on_labelled` asserted `sum(counts.values()) == 420` -- the
README's published total. The archive was 432 when board #178 was written and it is 436 now, so
the constant has had three values and the test has been red at two of them. Phase J fires a wave
on these exact packs, which moves it again.

BUT THE ASSERTION WAS PROTECTING SOMETHING REAL and a bare `> 0` throws it away: "if the archive
stops summing to that, every number computed off this set moved and nobody was told." The thing
worth protecting is that runs already counted have not CHANGED or VANISHED underneath a published
number. Growth is not that; growth is Phase J working.

So the snapshot records the run dirs and their per-frame counts. The test asserts every RECORDED
run still carries its RECORDED count, and reports growth instead of failing on it.

    backend/.venv311/bin/python -m harness.taste_labels.population --write
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = ["FRAMES", "count", "load", "write"]

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parents[1]
_SNAPSHOT = _HERE / "population.json"

FRAMES = (
    "mens_casual_winter_office_fit_31",
    "mens_casual_office_look_18",
    "mens_fit_issue_after_work_fit_check_47",
    "mens_casual_does_this_combination_work_09",
)


def count(runs_dir: Path | None = None) -> dict[str, dict[str, int]]:
    """{run_dir: {frame: turns}} over every run that touches a labelled frame."""
    runs = Path(runs_dir) if runs_dir is not None else _REPO / "harness" / "runs"
    out: dict[str, dict[str, int]] = {}
    for rj in sorted(runs.glob("*/run.json")):
        try:
            doc = json.loads(rj.read_text())
        except Exception:  # noqa: BLE001 -- a partial run costs its own rows and nothing else
            continue
        per: dict[str, int] = {}
        for t in doc.get("turns") or []:
            frame = (t or {}).get("verdict_photo") or ""
            if frame in FRAMES:
                per[frame] = per.get(frame, 0) + 1
        if per:
            out[rj.parent.name] = per
    return out


def load() -> dict[str, Any] | None:
    if not _SNAPSHOT.is_file():
        return None
    return json.loads(_SNAPSHOT.read_text())


def write(runs_dir: Path | None = None) -> dict[str, Any]:
    per_run = count(runs_dir)
    totals: dict[str, int] = dict.fromkeys(FRAMES, 0)
    for per in per_run.values():
        for f, c in per.items():
            totals[f] += c
    doc = {
        "stamped_at": datetime.now(timezone.utc).isoformat(),
        "totals": totals,
        "total": sum(totals.values()),
        "runs": per_run,
        "why": "see population.py -- the assertion protects against a counted run changing or "
        "vanishing, not against the archive growing",
    }
    _SNAPSHOT.write_text(json.dumps(doc, indent=1))
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    if args.write:
        doc = write()
        print(
            json.dumps(
                {
                    "total": doc["total"],
                    "totals": doc["totals"],
                    "runs": len(doc["runs"]),
                },
                indent=1,
            )
        )
        return 0
    snap = load()
    print(
        json.dumps(
            {
                "snapshot": None if snap is None else snap["total"],
                "now": sum(c for per in count().values() for c in per.values()),
            },
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
