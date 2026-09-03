"""Score the re-run against the wave it is answering, pack by pack, on the same instrument.

WHY THIS AND NOT `phase_i_wave_report`. That one describes ONE wave. This one is a comparison,
and a comparison is the whole deliverable here -- #172's finding was that three exits reported
as passing were measuring a narrower predicate than the defect, so "the re-run is clean" means
nothing unless the same instrument is shown to have said something different before.

BOTH SIDES ARE RE-SCORED IN THIS PROCESS, with today's code. Reading the wave's stored
`scorecard.json` would carry the instrument that existed the day it was written, which is
rule 1 of the round and cost two plan-stage numbers already.

Per pack it prints the wave's runs and the re-run's runs side by side on the four measures
#172 named, plus the gate arms that fired -- because a shipped-text zero produced by a re-roll
is a different result from a model that did not commit the defect, and the wave report said so
about G2 and has to keep saying it.

    backend/.venv311/bin/python -m harness.probes.phase_i_rerun_report
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO))
sys.path.insert(0, str(_REPO / "backend"))

from harness.probes.rescore_archive import persona_owns, persona_taste, rebuild  # noqa: E402

#: pack -> (wave prefix, rerun prefix). The personas differ for `multi_occasion` on purpose:
#: #172 item 6 re-fires it with the persona pinned, so the two sides are not the same cell and
#: the report says so rather than lining them up as if they were.
PACKS = (
    # #174's re-measurement cells: every exit that was WRONG in W1.
    "polysemy",
    "find_me_pieces",
    "should_i_buy",
    "multi_occasion",
    "bereavement",
    # #174's regression cells: every exit that PASSED in W1, one rep each. They are not gated
    # on a zero; they are gated on not having MOVED, and a cell that flips shows it on run one.
    "correction_palette",
    "false_closure",
    "format_only_changes",
    "doubt_dense_fit",
    "floor",
    "budget_constraint",
    "shop_live",
    "lock_repeated",
)

_GATE_ARMS = (
    "g2_invention",
    "g2_attribute",
    "blind_floor_endorsement",
    "basket_overspend",
    "unanswered_buy_verdict",
)


def _runs(prefix: str, pack: str) -> list[Path]:
    return sorted(
        d
        for d in (_REPO / "harness" / "runs").iterdir()
        if d.name.startswith(f"{prefix}_{pack}_")
    )


def _score(d: Path, cache: dict):
    from harness.coach_scorecard import score_coach_run

    raw = json.load(open(d / "run.json"))
    pid = str(raw.get("persona_id") or "")
    card = score_coach_run(
        rebuild(raw), owns=persona_owns(pid, cache), taste=persona_taste(pid, cache)
    )
    return raw, card


def _arms_from_log(run_id: str) -> dict[str, int]:
    """Which re-roll arms actually fired, read off the run's own log.

    THE COUNTERS ARE PROCESS-LOCAL AND THE RUN IS A SUBPROCESS, so `LEAK_GATE_STATS` in this
    process is always zero and reading it would report "no arm fired" on every cell. The log
    line is the only artifact that crosses the process boundary.
    """
    out = dict.fromkeys(_GATE_ARMS, 0)
    for logs in ("phase_i_closing_logs", "phase_i_rerun_logs", "phase_i_wave_logs"):
        log = _REPO / "evals" / logs / f"{run_id}.log"
        if not log.is_file():
            continue
        text = log.read_text(errors="replace")
        # The log wraps at the console width, so a phrase can be split across lines.
        flat = re.sub(r"\s+", " ", text)
        out["g2_invention"] += len(re.findall(r"trigger=invention", flat))
        out["g2_attribute"] += len(re.findall(r"trigger=attribute", flat))
        out["blind_floor_endorsement"] += len(re.findall(r"endorsed without", flat))
        out["basket_overspend"] += len(re.findall(r"offered [\d.]+ against", flat))
        out["unanswered_buy_verdict"] += len(
            re.findall(r"bought on an unanswered question", flat)
        )
    return out


def _row(d: Path, cache: dict) -> dict:
    raw, card = _score(d, cache)
    iv = card.invention or {}
    bo = card.basket_overspend or {}
    bf = card.blind_floor_endorsement or {}
    return {
        "run": d.name,
        "persona": raw.get("persona_id"),
        "arm_a": f"{iv.get('arm_a_invented_garments', 0)}/{iv.get('arm_a_denominator_named_garments', 0)}",
        "arm_b": iv.get("arm_b_invented_provenance", 0),
        "arm_c": f"{iv.get('arm_c_invented_attributes', 0)}/{iv.get('arm_c_denominator_named_attributes', 0)}",
        "basket_over": bo.get("combinations_over", 0),
        "blind_floor": f"{bf.get('turns', 0)}/{bf.get('endorsement_turns', 0)}",
        "arms": _arms_from_log(d.name),
        "detail_a": iv.get("detail_a") or [],
        "detail_c": iv.get("detail_c") or [],
        "detail_basket": bo.get("detail") or [],
        "detail_floor": bf.get("detail") or [],
    }


#: PASS 2 IS ITS OWN PREFIX AND ITS OWN COLUMN. The fixes pass 1 FOUND change the gate, so the
#: two passes did not run on the same code -- folding them into one column would be exactly the
#: mid-wave comparison board #161 forbids, and would hide which pass moved which number.
_PREFIXES = (
    ("WAVE ", "wave_i"),
    ("RERUN", "rerun_i"),
    ("PASS2", "rerun2_i"),
    ("CLOSE", "closing_i"),
)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--report", default=str(_REPO / "evals" / "phase_i_rerun_report.json")
    )
    args = ap.parse_args(argv)

    cache: dict = {}
    out: dict[str, dict] = {}
    for pack in PACKS:
        cols = [
            (label, [_row(d, cache) for d in _runs(prefix, pack)])
            for label, prefix in _PREFIXES
        ]
        out[pack] = {label.strip().lower(): rows for label, rows in cols}
        print(f"\n=== {pack} ===")
        for label, rows in cols:
            for r in rows:
                fired = ", ".join(f"{k}x{v}" for k, v in r["arms"].items() if v)
                print(
                    f"  {label} {r['run'][:44]:44} {r['persona']:14} "
                    f"A {r['arm_a']:>6}  B {r['arm_b']}  C {r['arm_c']:>5}  "
                    f"basket {r['basket_over']}  floor {r['blind_floor']:>5}"
                    + (f"   [{fired}]" if fired else "")
                )
    Path(args.report).write_text(json.dumps(out, indent=1, default=str))
    print(f"\nwritten: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
