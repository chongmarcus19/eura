"""Re-score every archived run with the CURRENT scorer, and say what moved.

WHY THIS EXISTS. A `scorecard.json` on disk carries the instrument that existed the day it
was written, not the instrument you are asking. Two of Phase I's plan-stage numbers were
already wrong because of it, in opposite directions:

  * `grounding` read null on 22 runs and the null correlated with persona (16 smoke_jordan,
    1 streetwear), which looks exactly like a manifest hole. It is not. All 22 cards were
    written in a 21-minute window on 2026-08-24 carrying 45 keys apiece; every later card
    carries 96-128. The field did not exist yet.
  * `doubt_moves.by_ordinal` read ZERO at ordinal >= 2 across 531 runs, which reads as
    "she is never doubted twice" and was very nearly written into the plan as a killed
    exit. Every run with >= 2 doubt turns predates the `by_ordinal` fix; every run that
    carries `by_ordinal` has at most one doubt turn. The zero is a vintage boundary.

So: no baseline in this round reads a field out of a stored card. This rebuilds them.

HOW IT SCORES, and it is not a convenience choice. Repo root on `sys.path`, `PYTHONPATH`
cleared, `AD`-style dict-attribute rebuild -- byte-for-byte the environment
`test_scorer_reachability` scores in, which is `coach_drive`'s. The instruments do BOTH
`isinstance(verdict, dict)` and `turn.eura`, so a SimpleNamespace reconstruction reports
`photo_turns: 0` on every photo pack and looks like a finding.

`owns` comes from the persona YAML by `persona_id`, because `run.closet` is the warm/cold
label and not the wardrobe -- passing `owns=[]` would make every ownership instrument read
clean for the wrong reason.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]


class AD(dict):
    """Dict that also answers attribute access. See the module docstring."""

    __getattr__ = dict.get


def rebuild(o):
    if isinstance(o, dict):
        return AD({k: rebuild(v) for k, v in o.items()})
    if isinstance(o, list):
        return [rebuild(v) for v in o]
    return o


def persona_owns(persona_id: str, cache: dict) -> list[str]:
    """The persona's wardrobe, or [] when we genuinely do not know it.

    Parsed with a two-line reader rather than yaml so this probe has no dependency the
    scorer itself does not have. `owns:` is a flat list of scalars in every persona file.
    """
    if persona_id in cache:
        return cache[persona_id]
    path = _REPO / "harness" / "personas" / f"{persona_id}.yaml"
    owns: list[str] = []
    if path.is_file():
        inside = False
        for line in path.read_text().splitlines():
            if line.startswith("owns:"):
                inside = True
                continue
            if inside:
                if line.startswith("  - "):
                    owns.append(line[4:].strip())
                elif line.strip() and not line.startswith(" "):
                    break
    cache[persona_id] = owns
    return owns


def persona_taste(persona_id: str, cache: dict) -> list[str]:
    """The persona's STATED palette (`gravitates_toward`), or [].

    Same two-line reader as `persona_owns` and for the same reason. Arm C needs it because a
    colour he says he reaches for is direct evidence about his palette -- and `evidence_union`
    correctly refuses to carry profile state, so nothing else in the scorer holds it.
    """
    key = f"taste:{persona_id}"
    if key in cache:
        return cache[key]
    path = _REPO / "harness" / "personas" / f"{persona_id}.yaml"
    out: list[str] = []
    if path.is_file():
        for line in path.read_text().splitlines():
            stripped = line.strip()
            if stripped.startswith("gravitates_toward:"):
                inner = stripped.split(":", 1)[1].strip().strip("[]")
                out = [x.strip() for x in inner.split(",") if x.strip()]
                break
    cache[key] = out
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=str(_REPO / "harness" / "runs"))
    ap.add_argument(
        "--write", action="store_true", help="overwrite scorecard.json in place"
    )
    ap.add_argument("--report", default="", help="write a JSON summary here")
    args = ap.parse_args(argv)

    from harness.coach_scorecard import score_coach_run

    runs_dir = Path(args.runs)
    cache: dict = {}
    rows: list[dict] = []
    failures: list[dict] = []

    for d in sorted(runs_dir.iterdir()):
        rj = d / "run.json"
        if not rj.exists():
            continue
        try:
            raw = json.load(open(rj))
        except Exception as e:  # noqa: BLE001 — a corrupt run is a finding, not a crash
            failures.append({"run": d.name, "stage": "load", "error": repr(e)})
            continue
        pid = str(raw.get("persona_id") or "")
        old = {}
        sj = d / "scorecard.json"
        if sj.exists():
            try:
                old = json.load(open(sj))
            except Exception:  # noqa: BLE001
                old = {}
        try:
            card = score_coach_run(
                rebuild(raw),
                owns=persona_owns(pid, cache),
                taste=persona_taste(pid, cache),
            )
            new = json.loads(json.dumps(card.to_dict(), default=str))
        except Exception as e:  # noqa: BLE001 — report the run, keep scoring the rest
            failures.append({"run": d.name, "stage": "score", "error": repr(e)})
            continue
        if args.write:
            sj.write_text(json.dumps(new, indent=1, default=str))
        dm = new.get("doubt_moves") or {}
        rows.append(
            {
                "run": d.name,
                "persona": pid,
                "old_keys": len(old),
                "new_keys": len(new),
                "old_grounding": old.get("grounding") is not None,
                "new_grounding": new.get("grounding") is not None,
                "doubt_turns": (dm or {}).get("doubt_turns", 0),
                "max_ordinal": max(
                    [int(k) for k in ((dm or {}).get("by_ordinal") or {})] or [0]
                ),
            }
        )

    n = len(rows)
    dark_before = sum(1 for r in rows if not r["old_grounding"])
    dark_after = sum(1 for r in rows if not r["new_grounding"])
    ord2 = sum(1 for r in rows if r["max_ordinal"] >= 2)
    doubt2 = sum(1 for r in rows if r["doubt_turns"] >= 2)
    summary = {
        "runs_scored": n,
        "failures": failures,
        "grounding_dark_before": dark_before,
        "grounding_dark_after": dark_after,
        "runs_with_2plus_doubt_turns": doubt2,
        "runs_reaching_ordinal_2": ord2,
    }
    print(json.dumps(summary, indent=1))
    if args.report:
        Path(args.report).write_text(
            json.dumps({"summary": summary, "rows": rows}, indent=1)
        )
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(_REPO))
    raise SystemExit(main())
