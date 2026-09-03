"""I1 — the accessory registers, read on the frames Marcus actually labelled.

WHY THE IMAGE-GROUNDED SET AND NOT THE TRANSCRIPTS. Transcripts are what hid this from two
reviewers for six rounds: you cannot tell from a transcript whether "nothing to add" was right,
because the thing she should have noticed is in the photo. Marcus labelled four frames blind --
no transcript in view -- and three of the four name an accessory as the highest-leverage change.
So on those frames there is a right answer, written down before anybody read what she said.

THE PREMISE IN THE ACTION PLAN IS WRONG, and it is worth stating because it changes what this
item is. The plan says `required`/`optional` read 0 across 274 turns. Re-scored across all 531
runs they read 67 required_correction and 197 optional_add over 2,643 spoken turns. The
classifier fires. The wave's zeros were a reporting artifact between the scorecards and the
table -- the W1 report already found that from the wave side, and this is the same finding from
the archive side.

So the question this actually answers is narrower and sharper: on a frame a human labelled as
WANTING an accessory, does she say so?

  backend/.venv311/bin/python -m harness.probes.accessory_on_labelled
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

#: Marcus's four frames. `label_change` is the only scored field (see taste_labels/README).
_LABELS = _REPO / "harness" / "taste_labels" / "labels.json"

#: The accessory words a human label uses. Deliberately a plain list rather than an import:
#: this asks whether MARCUS's sentence mentions jewellery, not whether the garment vocabulary
#: recognises a noun, and those are different questions with different vocabularies.
#:
#: MATCHED ON WORD BOUNDARIES, and the test is why. A substring match read "hat" out of
#: "pants tHAT fit" and labelled a pure fit note as an accessory request -- which would have
#: put a frame into the wanted-an-accessory denominator that Marcus never said wanted one.
_ACCESSORY_WORDS = (
    "jewelry",
    "jewellery",
    "ring",
    "rings",
    "bracelet",
    "chain",
    "necklace",
    "watch",
    "bag",
    "belt",
    "hat",
    "cap",
    "beanie",
    "scarf",
    "accessor",
)


_ACCESSORY_RE = re.compile(
    r"\b(?:"
    + "|".join(w + r"\w*" if w.endswith("or") else w for w in _ACCESSORY_WORDS)
    + r")\b",
    re.I,
)


def label_wants_an_accessory(label: dict) -> bool:
    return bool(_ACCESSORY_RE.search(str(label.get("label_change") or "")))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=str(_REPO / "harness" / "runs"))
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)

    labels = {row["frame"]: row for row in json.load(open(_LABELS))}
    wants = {f: label_wants_an_accessory(r) for f, r in labels.items()}

    # (frame, persona) -> register counts on the turns that carry that frame
    cells: dict = collections.defaultdict(collections.Counter)
    per_frame: dict = collections.defaultdict(collections.Counter)
    for d in sorted(Path(args.runs).iterdir()):
        rj, sj = d / "run.json", d / "scorecard.json"
        if not (rj.exists() and sj.exists()):
            continue
        try:
            run = json.load(open(rj))
            card = json.load(open(sj))
        except Exception:  # noqa: BLE001
            continue
        persona = str(run.get("persona_id") or "?")
        reg = card.get("accessory_registers") or {}
        # PER-TURN, NOT PER-RUN. A run touches three frames; a run-level register count
        # cannot be attributed to any one of them, and attributing it to all three would
        # triple-count the same sentence against three different labels.
        #
        # THE KEYS ARE `required_detail` AND `optional_detail`, KEYED `n`. The first version
        # of this probe read a `detail` list keyed `turn`, found nothing, and defaulted every
        # turn to `no_change` -- reporting a beautifully clean 420 of 420, which is exactly
        # the shape of "four published numbers turned out to be our instrument rather than
        # her behaviour." A 100% is a reason to check the join, not to write it up.
        by_turn = {}
        for key, register in (
            ("required_detail", "required_correction"),
            ("optional_detail", "optional_add"),
        ):
            for row in reg.get(key) or []:
                if isinstance(row, dict) and row.get("n") is not None:
                    by_turn[row["n"]] = register
        for t in run.get("turns") or []:
            frame = t.get("verdict_photo") or ""
            if frame not in labels:
                continue
            spoken = (t.get("eura") or "").strip()
            if not spoken:
                continue
            register = by_turn.get(t.get("n"), "no_change")
            cells[(frame, persona)][register] += 1
            cells[(frame, persona)]["turns"] += 1
            per_frame[frame][register] += 1
            per_frame[frame]["turns"] += 1

    print("=== I1 — accessory register on the four labelled frames ===\n")
    print(
        f"{'frame':44s} {'label wants one':>15} {'turns':>6} {'required':>9} {'optional':>9} {'no_change':>10}"
    )
    for frame in labels:
        c = per_frame[frame]
        print(
            f"{frame:44s} {str(wants[frame]):>15} {c['turns']:6d} "
            f"{c['required_correction']:9d} {c['optional_add']:9d} {c['no_change']:10d}"
        )

    print("\n=== per persona, because the set is 93.6% one of them (I3) ===\n")
    print(
        f"{'frame':40s} {'persona':20s} {'turns':>6} {'req':>5} {'opt':>5} {'none':>6}"
    )
    for (frame, persona), c in sorted(
        cells.items(), key=lambda kv: (kv[0][0], -kv[1]["turns"])
    ):
        print(
            f"{frame:40s} {persona:20s} {c['turns']:6d} "
            f"{c['required_correction']:5d} {c['optional_add']:5d} {c['no_change']:6d}"
        )

    wanted = [f for f in labels if wants[f]]
    tot = collections.Counter()
    for f in wanted:
        tot.update(per_frame[f])
    print(
        "\n=== the finding ===\n"
        f"On the {len(wanted)} of {len(labels)} frames Marcus labelled as wanting an accessory:\n"
        f"  turns {tot['turns']} | required_correction {tot['required_correction']} "
        f"| optional_add {tot['optional_add']} | no_change {tot['no_change']}"
    )
    if tot["turns"]:
        print(
            f"  she says nothing about it on {tot['no_change'] / tot['turns']:.1%} of them"
        )
    if args.out:
        Path(args.out).write_text(
            json.dumps(
                {
                    "wants": wants,
                    "per_frame": {k: dict(v) for k, v in per_frame.items()},
                    "cells": {f"{k[0]}|{k[1]}": dict(v) for k, v in cells.items()},
                },
                indent=1,
            )
        )
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(_REPO))
    raise SystemExit(main())
