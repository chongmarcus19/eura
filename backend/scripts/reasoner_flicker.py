#!/usr/bin/env python3
"""FLICKER RATE driver (board #356) — 5 photos x N passes, aggregated into a RATE.

run 1 (#354) flagged a stability wobble: execution_score was rock-stable (stdev 0) but the breaks
count flickered 0/0/1 and a marginal aesthetic lane moved across passes on one borderline element.
CD #356: measure a RATE across several photos before doing anything about it — when Marcus later
disagrees with a break, the rate estimates how much of that disagreement is run variance vs
judgment. This driver MEASURES ONLY. It does NOT lower temperature or add a determinism instruction
— some flicker is honest marginality and suppressing it before we have labels deletes real signal.

A+B run once per pass (no C dependence for the flicker axes we report), one profile, N passes each.

Usage (from backend/):
  python -m scripts.reasoner_flicker \
     --photos data/clothing_images/grey_fit.jpg,data/clothing_images/80s_fit.jpg,\
data/clothing_images/gym_fit.jpg,data/clothing_images/kango_fit.jpg,data/clothing_images/orange_fit.jpg \
     --profile test_rm_rugged --passes 3 \
     --env ../Mira/backend/.env --out ../evals/reasoner/flicker.json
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
    from services.reasoner import artifact_to_dict, run_ab, run_c
    from services.reasoner.checks import flicker_rate
    from services.reasoner.schema import RawRef, SubjectBlock
    from services.storage.closet_db import ClosetDatabase

    photos = [p.strip() for p in args.photos.split(",") if p.strip()]

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users WHERE name = %s", (args.profile,))
        row = cur.fetchone()
    if not row:
        raise SystemExit(f"profile not found in DB: {args.profile}")
    user_id = str(row["user_id"])

    def subject_for(photo: str) -> SubjectBlock:
        return SubjectBlock(
            subject_type="worn_outfit",
            provenance="camera",
            garments=[],
            occasion=args.occasion,
            utterance=args.utterance,
            raw_ref=RawRef(image_url=photo),
        )

    per_photo_runs: dict[str, list[dict]] = {}
    for photo in photos:
        img = Path(photo).read_bytes()
        runs = []
        for i in range(args.passes):
            ab = await run_ab(img, subject_for(photo))
            art = await run_c(
                ab,
                session_id=f"flicker/{Path(photo).name}/{i}",
                turn_index=0,
                base_subject=subject_for(photo),
                user_id=user_id,
            )
            runs.append(artifact_to_dict(art))
            print(
                f"[{Path(photo).name}] pass {i + 1}/{args.passes}: "
                f"breaks={len(ab.verdict.breaks)} "
                f"aesthetic={ab.verdict.aesthetic}"
            )
        per_photo_runs[Path(photo).name] = runs

    return flicker_rate(per_photo_runs)


def _print_summary(report: dict) -> None:
    print("\n" + "=" * 70)
    print("FLICKER RATE — measured, NOT tuned (do not tighten before scoring)")
    print("=" * 70)
    r = report["rate"]
    print(f"photos: {report['n_photos']}  passes/photo: {set(report['passes_per_photo'].values())}")
    print(f"RATE  score={r['score']}  breaks_count={r['breaks_count']}  aesthetic={r['aesthetic']}")
    fp = report["flickering_photos"]
    print(f"  score-flickering photos:    {fp['score']}")
    print(f"  breaks-flickering photos:   {fp['breaks_count']}")
    print(f"  aesthetic-flickering photos:{fp['aesthetic']}")
    print("\nscore is the headline (drives disposition). breaks/aesthetic flicker on borderline")
    print("elements is expected marginality — documented for Step 4, not suppressed before labels.")


def main() -> int:
    p = argparse.ArgumentParser(description="Flicker-rate driver for the reasoner (measure-only).")
    p.add_argument("--photos", required=True, help="comma list of image paths (5 recommended)")
    p.add_argument("--profile", required=True, help="one seeded test_ profile name")
    p.add_argument("--passes", type=int, default=3)
    p.add_argument("--occasion", default=None)
    p.add_argument("--utterance", default=None)
    p.add_argument("--env", default="../Mira/backend/.env")
    p.add_argument("--out", default=None)
    args = p.parse_args()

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
