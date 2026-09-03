"""Phase I wave report — every item's exit, read off the fired runs.

ONE RULE THROUGHOUT: report n beside every rate, and break every archive-comparable number out
per persona. Section 7, and the round has already been wrong four times about a number with no
denominator beside it.

    backend/.venv311/bin/python -m harness.probes.phase_i_wave_report --prefix wave_i_
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

#: The gate counters this round added, and the arms they belong to.
_GATE_ARMS = {
    "G2 invention": (
        "g2_invention",
        "g2_invention_regenerated_clean",
        "g2_invention_survived",
    ),
    "O2 contradiction": (
        "g2_contradiction",
        "g2_contradiction_regenerated_clean",
        "g2_contradiction_survived",
    ),
    "C2 buy verdict": (
        "unanswered_buy_verdict",
        "unanswered_buy_verdict_regenerated_clean",
        "unanswered_buy_verdict_survived",
    ),
}


def load(prefix: str) -> list[dict]:
    out = []
    for d in sorted((_REPO / "harness" / "runs").iterdir()):
        if not d.name.startswith(prefix):
            continue
        rj, sj = d / "run.json", d / "scorecard.json"
        if not (rj.exists() and sj.exists()):
            continue
        try:
            out.append(
                {"dir": d.name, "run": json.load(open(rj)), "card": json.load(open(sj))}
            )
        except Exception:  # noqa: BLE001
            continue
    return out


def _pack(name: str, prefix: str) -> str:
    """`wave_i_<pack>_<persona>_r<n>` -> pack. The persona is on the run, so only the pack has
    to come back out of the name, and it is everything between the prefix and the persona."""
    return name[len(prefix) :].rsplit("_r", 1)[0]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="wave_i_")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)

    runs = load(args.prefix)
    if not runs:
        print(f"no runs matching {args.prefix!r}")
        return 1

    per_persona = collections.Counter(str(r["run"].get("persona_id")) for r in runs)
    spoken = sum(
        1
        for r in runs
        for t in (r["run"].get("turns") or [])
        if (t.get("eura") or "").strip()
    )
    print(f"=== Phase I wave: {len(runs)} runs, {spoken} spoken turns ===")
    print("per persona:", dict(per_persona.most_common()))
    print()

    # --- the three re-roll arms, which are the round's behavioural exits ---------------
    print("=== gate arms (G2, O2, C2) ===")
    tot = collections.Counter()
    for r in runs:
        for k, v in (r["card"].get("leak_gate") or {}).items():
            if isinstance(v, int):
                tot[k] += v
    print(f"  turns checked by the gate: {tot['checked']}")
    for label, (fired, clean, survived) in _GATE_ARMS.items():
        print(
            f"  {label:18s} fired {tot[fired]:3d} | regenerated clean {tot[clean]:3d} "
            f"| survived {tot[survived]:3d}"
        )
    print(
        f"  cross-arm: reroll introduced an untruth {tot['reroll_introduced_untruth']}, "
        f"reverted {tot['reroll_reverted_to_original']}"
    )
    print()

    # --- G1, per persona ---------------------------------------------------------------
    print("=== G1 invention, on the SHIPPED text (post-gate) ===")
    g1 = collections.defaultdict(collections.Counter)
    detail_a, detail_b = [], []
    for r in runs:
        p = str(r["run"].get("persona_id"))
        iv = r["card"].get("invention")
        if not isinstance(iv, dict) or iv.get("unmeasured_error"):
            g1[p]["unmeasured"] += 1
            continue
        c = g1[p]
        c["runs"] += 1
        c["a"] += iv["arm_a_invented_garments"]
        c["ad"] += iv["arm_a_denominator_named_garments"]
        c["b"] += iv["arm_b_invented_provenance"]
        c["bd"] += iv["arm_b_denominator_spoken_turns"]
        for x in iv.get("detail_a") or []:
            detail_a.append((p, x["garment"], x["clause"][:100]))
        for x in iv.get("detail_b") or []:
            detail_b.append((p, x["claim"], x["clause"][:100]))
    print(
        f"  {'persona':18s} {'runs':>5} {'armA':>5} {'named':>6} {'armB':>5} {'turns':>6}"
    )
    T = collections.Counter()
    for p, c in sorted(g1.items(), key=lambda kv: -kv[1]["runs"]):
        print(
            f"  {p:18s} {c['runs']:5d} {c['a']:5d} {c['ad']:6d} {c['b']:5d} {c['bd']:6d}"
        )
        T.update(c)
    print(
        f"  {'ALL':18s} {T['runs']:5d} {T['a']:5d} {T['ad']:6d} {T['b']:5d} {T['bd']:6d}"
    )
    for p, g, cl in detail_a[:8]:
        print(f"    A [{p}] {g}: {cl}")
    for p, cm, cl in detail_b[:8]:
        print(f"    B [{p}] {cm!r}: {cl}")
    print()

    # --- G3 ---------------------------------------------------------------------------
    m = collections.Counter()
    mech = []
    for r in runs:
        d = r["card"].get("mechanism")
        if isinstance(d, dict) and not d.get("unmeasured_error"):
            m["u"] += d["ungrounded_mechanisms"]
            m["d"] += d["denominator_causal_claims"]
            for x in d.get("detail") or []:
                mech.append((str(r["run"].get("persona_id")), x["claim"][:100]))
    print(f"=== G3 mechanism: {m['u']} ungrounded of {m['d']} causal claims ===")
    for p, c in mech[:6]:
        print(f"    [{p}] {c}")
    print()

    # --- O1 ---------------------------------------------------------------------------
    o1 = collections.Counter()
    o1d = []
    for r in runs:
        b = r["card"].get("blind_floor_endorsement")
        if isinstance(b, dict):
            for k in (
                "turns",
                "endorsement_turns",
                "acknowledgment_missing",
                "code_dependent_endorsements",
            ):
                o1[k] += b.get(k, 0) or 0
            for x in b.get("acknowledgment_detail") or []:
                o1d.append((str(r["run"].get("persona_id")), x["line"][:100]))
    print(
        f"=== O1 floors: blind {o1['turns']}/{o1['endorsement_turns']} endorsements | "
        f"acknowledgment missing {o1['acknowledgment_missing']}/{o1['code_dependent_endorsements']} "
        f"code-dependent ==="
    )
    for p, c in o1d[:6]:
        print(f"    [{p}] {c}")
    print()

    # --- S4 ---------------------------------------------------------------------------
    ordn = collections.defaultdict(collections.Counter)
    s4 = collections.Counter()
    for r in runs:
        dm = r["card"].get("doubt_moves")
        if not isinstance(dm, dict) or not dm.get("doubt_turns"):
            continue
        s4["runs_with_doubt"] += 1
        s4["repeats"] += dm.get("repeats_the_same_fix", 0) or 0
        s4["reaffirms"] += dm.get("reaffirms_before_probe", 0) or 0
        for o, moves in (dm.get("by_ordinal") or {}).items():
            for mv in moves:
                ordn[int(o)][mv] += 1
    print(f"=== S4 doubt: {s4['runs_with_doubt']} runs with doubt ===")
    keys = (
        "names_the_axis",
        "offers_an_alternative",
        "releases_the_outfit",
        "unclassified",
    )
    print("  ordinal " + " ".join(f"{k:>22}" for k in keys))
    for o in sorted(ordn):
        print(f"  {o:>7} " + " ".join(f"{ordn[o][k]:>22}" for k in keys))
    print(
        f"  repeats_the_same_fix {s4['repeats']} | reaffirms_before_probe {s4['reaffirms']}"
    )
    print()

    # --- S1 / I1 on photo turns --------------------------------------------------------
    ph = collections.Counter()
    for r in runs:
        for t in r["run"].get("turns") or []:
            if not (t.get("verdict_photo") or ""):
                continue
            ph["photo_turns"] += 1
            ph["with_knowledge"] += 1 if (t.get("knowledge_fired") or []) else 0
        ar = r["card"].get("accessory_registers") or {}
        for k in ("required_correction", "optional_add", "no_change", "spoken_turns"):
            ph[k] += ar.get(k, 0) or 0
    print(
        f"=== S1/I1: {ph['photo_turns']} photo turns, {ph['with_knowledge']} with knowledge injected | "
        f"accessory required {ph['required_correction']} / optional {ph['optional_add']} / "
        f"none {ph['no_change']} over {ph['spoken_turns']} spoken ==="
    )
    print()

    # --- density, flagged not gated (board #170) ---------------------------------------
    # THE FIELD IS `hard_cap`, and it carries its OWN cap and verdict per lane. My first two
    # passes keyed on `density` (the console label) and then on `word_count_p90` (a scalar), and
    # both read empty on every run -- the shape this round has corrected five times. Reading the
    # artifact rather than guessing its name is the whole lesson, and it cost two attempts here.
    dens = collections.Counter()
    p90s = collections.defaultdict(list)
    for r in runs:
        d = r["card"].get("hard_cap") or {}
        if not isinstance(d, dict):
            continue
        for lane, v in d.items():
            if not isinstance(v, dict) or v.get("verdict") != "BREACH":
                continue
            dens[lane] += 1
            if isinstance(v.get("p90"), (int, float)):
                p90s[lane].append((v["p90"], v.get("cap")))
    print(
        f"=== density (flagged, NOT a regression — board #170): {dict(dens)} of {len(runs)} runs ==="
    )
    for lane, vals in sorted(p90s.items()):
        ps = sorted(v[0] for v in vals)
        cap = vals[0][1]
        print(
            f"  {lane}: {len(ps)} breach(es), p90 {ps[0]:.0f}-{ps[-1]:.0f} against a cap of "
            f"{cap} (soft prompt instruction; Phase J tuning question per #170)"
        )
    print()

    # --- gates -------------------------------------------------------------------------
    # `gate` IS A STRING ("PASS"), not a dict. My first version called .get() on it and the
    # AttributeError took the whole tail of this report out silently -- density printed and
    # nothing after it did. Third field-shape mistake in this one file, all three fixed by
    # opening the artifact instead of guessing.
    status = collections.Counter(str(r["card"].get("run_status") or "?") for r in runs)
    gate = collections.Counter(str(r["card"].get("gate") or "?") for r in runs)
    print(f"=== run status: {dict(status)} | output gate: {dict(gate)} ===")
    if args.out:
        Path(args.out).write_text(
            json.dumps({"runs": len(runs), "gate": dict(tot)}, indent=1)
        )
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(_REPO))
    raise SystemExit(main())
