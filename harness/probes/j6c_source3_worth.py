"""J6c — what was source 3 actually worth, and do Phase I's numbers survive?

THE REVIEW'S GAP 5 ASKED THE RIGHT QUESTION AND ASSUMED THE WRONG CODE PATH. The wave report
rules the "your darkest jeans" near-miss clean because "the user says jeans himself earlier in
the session, so source 3 grounds it". J6c establishes that `history_said` was empty on every
LIVE turn -- so the concern was that the ruling had no basis and arm A was silent because it was
blind.

It is not. `coach_scorecard` builds its OWN evidence union and feeds it `history=_hist`, which it
accumulates per turn (coach_scorecard.py:4700). The HARNESS has always had source 3. The
PRODUCTION gate (persona_client._reroll_if_leaked) never did. Two code paths, one predicate --
exactly the harness-vs-production distinction that has to be checked before a harness observation
is used to diagnose production.

So Phase I's measured arm A/B/C numbers stand. What ran degraded is the live GATE, and this probe
measures the size of that degradation the only way available offline: re-score the archive with
history in the union (what the harness did, and what production does now) against without it
(what production actually ran on all of Phase I).

    backend/.venv311/bin/python -m harness.probes.j6c_source3_worth
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=str(_REPO / "harness" / "runs"))
    ap.add_argument("--out", default=str(_REPO / "evals" / "j6c_source3_worth.json"))
    args = ap.parse_args(argv)

    sys.path.insert(0, str(_REPO))
    sys.path.insert(0, str(_REPO / "backend"))
    from controller.invention import invented_garments

    from harness import grounding as _g

    def _is_prescription(s: str) -> bool:
        return _g._stance_of(s) == "prescription"

    tally = {"with_history": 0, "without_history": 0, "named": 0, "turns": 0, "runs": 0}
    swung: list[dict] = []
    for rj in sorted(Path(args.runs).glob("*/run.json")):
        try:
            doc = json.loads(rj.read_text())
        except Exception:  # noqa: BLE001
            continue
        tally["runs"] += 1
        hist: list[dict] = []
        for t in doc.get("turns") or []:
            spoken = ((t or {}).get("eura") or "").strip()
            said = (t or {}).get("said") or ""
            if spoken:
                tally["turns"] += 1
                common = {
                    "verdict": t.get("verdict"),
                    "said": said,
                    "state": t.get("conversation_state"),
                }
                u_with = _g.evidence_union(**common, history=hist)
                u_without = _g.evidence_union(**common, history=[])
                kw = {
                    "garment_nouns": _g.GROUNDING_GARMENT_NOUNS,
                    "is_prescription": _is_prescription,
                }
                a_with = invented_garments(spoken, evidence_terms=u_with, **kw)
                a_without = invented_garments(spoken, evidence_terms=u_without, **kw)
                tally["named"] += len(
                    invented_garments(spoken, evidence_terms=set(), **kw)
                )
                tally["with_history"] += len(a_with)
                tally["without_history"] += len(a_without)
                if len(a_without) > len(a_with):
                    swung.append(
                        {
                            "run": rj.parent.name,
                            "n": t.get("n"),
                            "eura": spoken[:190],
                            "extra_flags_without_source3": [
                                r.get("garment") if isinstance(r, dict) else str(r)
                                for r in a_without
                            ],
                        }
                    )
            hist.append({"said": said})

    extra = tally["without_history"] - tally["with_history"]
    print(json.dumps(tally, indent=1))
    print(f"\nTURNS THAT FLAG ONLY WITHOUT SOURCE 3: {len(swung)}")
    print(f"EXTRA ARM-A HITS WITHOUT SOURCE 3     : {extra}")
    if tally["with_history"]:
        print(
            f"i.e. production's live gate saw {extra} more 'inventions' than the harness did, "
            f"a {extra / tally['with_history']:.0%} inflation on a base of {tally['with_history']}"
        )
    for s in swung[:8]:
        print(
            f"\n  {s['run']} T{s['n']}  -> {s['extra_flags_without_source3']}\n    {s['eura'][:150]}"
        )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"tally": tally, "swung": swung}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
