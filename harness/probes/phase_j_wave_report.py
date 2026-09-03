"""Phase J wave report — scored off the runs, never off a stored scorecard field.

THE ROUND'S RULE: a stored card carries the instrument that existed the day it was written, and
two of Phase I's plan-stage numbers were wrong from stored cards in opposite directions. So every
number here is recomputed in one process from `run.json`.

PAIRED BY ARM. The J-items ran `off` and `on` on the same packs, personas and reps, so the number
that matters is the DELTA and not either absolute -- the archive baseline was produced on code
that predates board #176's chain re-check, so archive-vs-wave was never a clean comparison.

    backend/.venv311/bin/python -m harness.probes.phase_j_wave_report
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

FIT_WORDS = (
    "hem",
    "stack",
    "pool",
    "waist",
    "break",
    "sits",
    "cuff",
    "ankle",
    "wrist",
    "shoulder seam",
)


def _load(prefix: str):
    out = []
    for rj in sorted((_REPO / "harness" / "runs").glob(f"{prefix}_*/run.json")):
        try:
            doc = json.loads(rj.read_text())
        except Exception:  # noqa: BLE001
            continue
        name = rj.parent.name
        m = re.match(rf"{prefix}_(.+?)_([a-z_]+?)_(off|on)_r(\d+)$", name)
        if not m:
            continue
        out.append(
            {
                "run": name,
                "pack": m.group(1),
                "persona": m.group(2),
                "arm": m.group(3),
                "rep": int(m.group(4)),
                "doc": doc,
            }
        )
    return out


def _score(rows):
    sys.path.insert(0, str(_REPO))
    sys.path.insert(0, str(_REPO / "backend"))
    from controller.product_claims import unsupported_claims
    from controller.response_rewriter import detect_self_repetition

    from harness.taste_labels.topic_recall import score_turn

    per_arm: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        arm = r["arm"]
        per_arm[arm]["runs"] += 1
        prior: list[str] = []
        for t in r["doc"].get("turns") or []:
            sp = (t.get("eura") or "").strip()
            if not sp:
                continue
            per_arm[arm]["turns"] += 1

            # J0.5 — does the OBSERVATION record how a garment sits?
            v = t.get("verdict")
            if isinstance(v, dict) and v.get("perception"):
                per_arm[arm]["photo_turns"] += 1
                fds = " ".join(
                    str(x).lower()
                    for g in (v["perception"].get("garments") or [])
                    for x in (g.get("fit_descriptors") or [])
                ).lower()
                if any(w in fds for w in FIT_WORDS):
                    per_arm[arm]["obs_records_fit"] += 1
                vb = v.get("verdict_block") or {}
                if vb.get("breaks"):
                    per_arm[arm]["breaks_emitted"] += 1

            # N3 — signed label-topic recall on a labelled frame.
            frame = t.get("verdict_photo") or ""
            if frame:
                s = score_turn(sp, frame)
                if s["primary"]:
                    per_arm[arm]["n3_scored"] += 1
                    per_arm[arm]["n3_hit"] += int(s["primary_hit"])

            # J5 — whole-response verbatim repeats still shipping.
            reps = detect_self_repetition(sp, prior)
            if reps:
                sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+", sp) if x.strip()]
                if not [x for x in sents if x not in reps]:
                    per_arm[arm]["whole_response_repeat"] += 1
            prior.append(sp)

            # J6b — construction claims a retrieved row cannot support.
            prods = t.get("products") or []
            if prods:
                per_arm[arm]["product_turns"] += 1
                if unsupported_claims(sp, prods):
                    per_arm[arm]["unsupported_claim_turns"] += 1
    return per_arm


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="wave_j")
    ap.add_argument("--out", default=str(_REPO / "evals" / "phase_j_wave_report.json"))
    args = ap.parse_args(argv)

    rows = _load(args.prefix)
    if not rows:
        print("no runs found")
        return 1
    per_arm = _score(rows)

    def rate(arm, num, den):
        d = per_arm[arm][den]
        return f"{per_arm[arm][num]}/{d}" + (
            f" = {per_arm[arm][num] / d:.1%}" if d else ""
        )

    print(
        f"runs: {len(rows)}   "
        + "  ".join(f"{a}:{per_arm[a]['runs']}" for a in sorted(per_arm))
    )
    print(f"\n{'metric':38s} {'off':>22s} {'on':>22s}")
    for label, num, den in (
        ("J0.5 observation records fit", "obs_records_fit", "photo_turns"),
        ("J0.5 verdict emitted a break", "breaks_emitted", "photo_turns"),
        ("N3 primary-topic hit", "n3_hit", "n3_scored"),
        ("J5 whole-response repeat shipped", "whole_response_repeat", "turns"),
        ("J6b unsupported claim turns", "unsupported_claim_turns", "product_turns"),
    ):
        print(f"{label:38s} {rate('off', num, den):>22s} {rate('on', num, den):>22s}")

    doc = {a: dict(c) for a, c in per_arm.items()}
    Path(args.out).write_text(json.dumps(doc, indent=1))
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
