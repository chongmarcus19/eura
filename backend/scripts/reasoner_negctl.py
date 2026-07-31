#!/usr/bin/env python3
"""NEGATIVE CONTROL driver (board #356) — is the information diet LOAD-BEARING or DECORATIVE?

The Tier-2 invariant passes by construction (A+B run once, verdict object shared across profiles),
so it cannot tell us whether WITHHOLDING taste from B is what produces the stable verdict. This
driver runs the opposite experiment: for each photo it reruns A+B PER PROFILE with that profile's
taste_identity INJECTED into B, and reports whether execution_score moves.

  disposition MOVES (over the self-floor) or the `what` names the wearer -> diet LOAD-BEARING
  all machine signals clean                                             -> NEEDS_HUMAN_READ (read the
                                                                           side-by-side `what` strings)

R2 rescoped (board #409): the verdict keys on derive_disposition's OUTPUT, not execution_score; a
clean machine read never machine-emits DECORATIVE, it hands the `what` strings to a human.

TEST-ONLY. Gated behind --i-understand-this-injects-taste-into-B. This is the one place the diet is
violated on purpose (services/reasoner/negative_control.py). It persists nothing and builds no
artifact, so it cannot weaken the build-failing diet assertion.

Usage (from backend/):
  python -m scripts.reasoner_negctl \
     --photos data/clothing_images/grey_fit.jpg,data/clothing_images/80s_fit.jpg \
     --profiles test_rm_rugged,test_rm_street,test_rm_oldmoney_student,test_rm_minimal \
     --env ../Mira/backend/.env --out ../evals/reasoner/negctl.json \
     --i-understand-this-injects-taste-into-B
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")


def _load_env(path: str) -> None:
    import os

    p = Path(path)
    if not p.exists():
        raise SystemExit(f"env file not found: {path}")
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))


async def _drive(args: argparse.Namespace) -> dict:
    from services.reasoner import run_ab
    from services.reasoner.negative_control import negative_control
    from services.reasoner.schema import RawRef, SubjectBlock
    from services.storage.closet_db import ClosetDatabase

    profile_names = [p.strip() for p in args.profiles.split(",") if p.strip()]
    photos = [p.strip() for p in args.photos.split(",") if p.strip()]

    # Resolve name -> taste_identity up front (the negative control injects a resolved taste dict,
    # NOT a user_id — resolution is the driver's job).
    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT name, user_id FROM users WHERE name = ANY(%s)", (profile_names,))
        name_to_uuid = {r["name"]: str(r["user_id"]) for r in cur.fetchall()}
    missing = [n for n in profile_names if n not in name_to_uuid]
    if missing:
        raise SystemExit(f"profiles not found in DB: {missing}")
    profiles = []
    for name in profile_names:
        taste = db.get_taste_identity(name_to_uuid[name])
        if not taste:
            raise SystemExit(f"profile {name} has no taste_identity — seed it before the negative control")
        profiles.append((name, taste))

    def subject_for(photo: str) -> SubjectBlock:
        return SubjectBlock(
            subject_type="worn_outfit",
            provenance="camera",
            garments=[],
            occasion=args.occasion,
            utterance=args.utterance,
            raw_ref=RawRef(image_url=photo),
        )

    per_photo = []
    for photo in photos:
        img = Path(photo).read_bytes()
        # taste-BLIND baseline (the shipping verdict) — the disposition anchor.
        blind = await run_ab(img, subject_for(photo))
        blind_vd = blind.verdict_d
        result = await negative_control(
            img, subject_for(photo), profiles, blind_verdict=blind_vd, floor_runs=args.floor_runs
        )
        per_photo.append(result)
        f = result.floor
        f_str = f"floor(disp)={f.disposition_disagreement_rate}(dispositions={f.dispositions})" if f else "floor=?"
        print(
            f"[{Path(photo).name}] blind_disp={result.blind_disposition} "
            f"injected={[(r.profile, r.disposition) for r in result.injected]} "
            f"move_rate={result.disposition_move_rate} null_moved={result.null_arm_moved} "
            f"content={result.content_detected} {f_str} -> {result.verdict}"
        )
        # side-by-side `what` strings — ALWAYS emitted (board #404 §4); the human-read artifact.
        for label, what in result.what_strings:
            print(f"    what[{label}]: {what}")

    load_bearing = sum(1 for r in per_photo if r.verdict == "DIET_LOAD_BEARING")
    needs_read = sum(1 for r in per_photo if r.verdict == "NEEDS_HUMAN_READ")
    report = {
        "photos": photos,
        "profiles": profile_names,
        "rung": "derive_disposition_output",
        "per_photo": [
            {
                "photo": Path(r.photo).name,
                "blind_disposition": r.blind_disposition,
                "blind_what": r.blind_what,
                "injected": [
                    {
                        "profile": ir.profile,
                        "disposition": ir.disposition,
                        "signature": [list(s) for s in ir.signature],
                        "what": ir.what,
                        "aesthetic": ir.aesthetic,
                        "is_null_arm": ir.is_null_arm,
                    }
                    for ir in r.injected
                ],
                "disposition_move_rate": r.disposition_move_rate,
                "null_arm_moved": r.null_arm_moved,
                "content_detected": r.content_detected,
                "escalation_exceeds_floor": r.escalation_exceeds_floor,
                "floor": (
                    {
                        "profile": r.floor.profile,
                        "dispositions": r.floor.dispositions,
                        "disposition_disagreement_rate": r.floor.disposition_disagreement_rate,
                        "signature_disagreement_rate_diag": r.floor.signature_disagreement_rate,
                    }
                    if r.floor
                    else None
                ),
                "rung": r.rung,
                "verdict": r.verdict,
                "warnings": r.warnings,
            }
            for r in per_photo
        ],
        "summary": {
            "n_photos": len(per_photo),
            "load_bearing_photos": load_bearing,
            "needs_human_read_photos": needs_read,
            "overall": "LOAD_BEARING" if load_bearing else ("NEEDS_HUMAN_READ" if needs_read else "INCONCLUSIVE"),
        },
    }
    return report


def _print_summary(report: dict) -> None:
    print("\n" + "=" * 70)
    print("NEGATIVE CONTROL SUMMARY — is the information diet load-bearing?")
    print("=" * 70)
    s = report["summary"]
    print(
        f"photos: {s['n_photos']}  load-bearing: {s['load_bearing_photos']}  "
        f"needs-human-read: {s['needs_human_read_photos']}"
    )
    print(f"OVERALL: {s['overall']}")
    print(
        "\nload-bearing on any photo => taste, handed to B, changed derive_disposition's output "
        "(the #342 structural claim is earned).\n"
        "needs-human-read          => machine signals clean; READ the side-by-side `what` strings — "
        "DECORATIVE is never machine-concluded (board #409 §3)."
    )


def main() -> int:
    p = argparse.ArgumentParser(description="Negative control for the reasoner information diet.")
    p.add_argument("--photos", required=True)
    p.add_argument("--profiles", required=True)
    p.add_argument("--occasion", default=None)
    p.add_argument("--utterance", default=None)
    p.add_argument(
        "--floor-runs",
        type=int,
        default=5,
        dest="floor_runs",
        help="reruns of the first profile on identical input to measure the DISPOSITION self-floor "
        "(the escalation criterion; K>=5, board #409 §4)",
    )
    p.add_argument("--env", default="../Mira/backend/.env")
    p.add_argument("--out", default=None)
    p.add_argument(
        "--i-understand-this-injects-taste-into-B",
        dest="gate",
        action="store_true",
        help="REQUIRED. Acknowledge this deliberately violates the information diet (test-only).",
    )
    args = p.parse_args()
    if not args.gate:
        raise SystemExit(
            "REFUSED: the negative control injects taste into Phase B on purpose. Pass "
            "--i-understand-this-injects-taste-into-B to run it. It is test-only and never a "
            "shipping path."
        )

    _load_env(args.env)
    report = asyncio.run(_drive(args))
    _print_summary(report)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nwrote report -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
