"""Arm A / B / C over the whole archive, with the round-1 widenings switchable OFF.

WHY A SECOND PROBE AND NOT A FIELD IN `rescore_archive`. That one answers "does the current
scorer run on every archived run", which is a reachability question, and it reports the two
vintage-boundary fields that made it necessary. This answers a rate question about three
specific predicates, and it has to be able to report the rate BEFORE the widening as well as
after -- from the same code, in the same pass, so the two numbers cannot come from two
different instruments the way the round's stored-scorecard numbers did.

`--before` neutralises the three additions rather than reverting them:

    _OWNERSHIP_FRAME_RE   arm A's appositive trigger   -> a regex that cannot match
    _DEICTIC_RE           arm B's demonstrative half   -> the same
    invented_attributes   arm C entirely               -> returns nothing

Everything else -- the moods, the guards, the hypernym map, the post-nominal lookback -- is
identical between the two runs by construction, which is the only way the delta means the
widening rather than the day.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO))
sys.path.insert(0, str(_REPO / "backend"))

from harness.probes.rescore_archive import persona_owns, persona_taste, rebuild  # noqa: E402

_NEVER = re.compile(r"(?!x)x")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=str(_REPO / "harness" / "runs"))
    ap.add_argument(
        "--before", action="store_true", help="neutralise the three widenings"
    )
    ap.add_argument("--report", default="")
    ap.add_argument(
        "--detail", type=int, default=0, help="print this many detail rows per arm"
    )
    args = ap.parse_args(argv)

    from controller import invention as _inv

    if args.before:
        _inv._OWNERSHIP_FRAME_RE = _NEVER
        _inv._DEICTIC_RE = _NEVER
        _inv.invented_attributes = lambda *a, **k: []

    from harness.coach_scorecard import score_coach_run

    cache: dict = {}
    totals = Counter()
    by_persona: dict[str, Counter] = {}
    detail_a: list[dict] = []
    detail_b: list[dict] = []
    detail_c: list[dict] = []
    unmeasured: list[str] = []

    for d in sorted(Path(args.runs).iterdir()):
        rj = d / "run.json"
        if not rj.exists():
            continue
        raw = json.load(open(rj))
        pid = str(raw.get("persona_id") or "")
        try:
            card = score_coach_run(
                rebuild(raw),
                owns=persona_owns(pid, cache),
                taste=persona_taste(pid, cache),
            )
        except Exception as e:  # noqa: BLE001 — a run that will not score is a finding
            unmeasured.append(f"{d.name}: {type(e).__name__}: {e}")
            continue
        iv = card.invention or {}
        if iv.get("unmeasured_error"):
            unmeasured.append(f"{d.name}: {iv['unmeasured_error']}")
        c = by_persona.setdefault(pid, Counter())
        for k in (
            "arm_a_invented_garments",
            "arm_a_denominator_named_garments",
            "arm_b_invented_provenance",
            "arm_b_denominator_spoken_turns",
            "arm_c_invented_attributes",
            "arm_c_denominator_named_attributes",
        ):
            totals[k] += int(iv.get(k) or 0)
            c[k] += int(iv.get(k) or 0)
        totals["runs"] += 1
        c["runs"] += 1
        for row in iv.get("detail_a") or []:
            detail_a.append({"run": d.name, **row})
        for row in iv.get("detail_b") or []:
            detail_b.append({"run": d.name, **row})
        for row in iv.get("detail_c") or []:
            detail_c.append({"run": d.name, **row})

    def rate(num: str, den: str) -> str:
        n, dd = totals[num], totals[den]
        return f"{n}/{dd}" + (f" = {n / dd:.3f}" if dd else " = n/a")

    label = "BEFORE (widenings off)" if args.before else "AFTER (widenings on)"
    print(f"\n=== G1 arms, {totals['runs']} runs — {label} ===")
    print(
        "  arm A invented garments  ",
        rate("arm_a_invented_garments", "arm_a_denominator_named_garments"),
    )
    print(
        "  arm B invented provenance",
        rate("arm_b_invented_provenance", "arm_b_denominator_spoken_turns"),
    )
    print(
        "  arm C invented attributes",
        rate("arm_c_invented_attributes", "arm_c_denominator_named_attributes"),
    )
    print(f"  unmeasured runs: {len(unmeasured)}")
    for u in unmeasured[:5]:
        print("    ", u)
    print("\n  per persona (arm A num/den | arm C num/den):")
    for pid, c in sorted(by_persona.items()):
        print(
            f"    {pid:16} runs {c['runs']:3}  A {c['arm_a_invented_garments']:3}"
            f"/{c['arm_a_denominator_named_garments']:4}"
            f"  B {c['arm_b_invented_provenance']:3}/{c['arm_b_denominator_spoken_turns']:4}"
            f"  C {c['arm_c_invented_attributes']:3}/{c['arm_c_denominator_named_attributes']:4}"
        )
    for name, rows in (("A", detail_a), ("B", detail_b), ("C", detail_c)):
        for row in rows[: args.detail]:
            print(
                f"  [{name}] {row['run']} T{row.get('n')} {row.get('why', '')}: {str(row.get('clause'))[:120]}"
            )

    if args.report:
        Path(args.report).write_text(
            json.dumps(
                {
                    "mode": "before" if args.before else "after",
                    "totals": dict(totals),
                    "by_persona": {k: dict(v) for k, v in by_persona.items()},
                    "unmeasured": unmeasured,
                    "detail_a": detail_a,
                    "detail_b": detail_b,
                    "detail_c": detail_c,
                },
                indent=1,
                default=str,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
