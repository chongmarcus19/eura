#!/usr/bin/env python3
"""Run-1 drive harness (board #352): run the reasoner over local photos x seeded profiles and
run the Tier-1 mechanical checks + the Tier-2 invariant + a stability probe. CODE drives these
to green ALONE before Marcus scores rows.

A+B run ONCE per photo; C runs per profile (Tier 2 / §11 cache). Nothing here is Tier 3 (taste
judgment) — those checks are the founder's and are deliberately absent.

Usage (from backend/):
  python -m scripts.reasoner_run1 \
     --photos data/clothing_images/grey_fit.jpg,data/clothing_images/biz_casul.jpg \
     --profiles test_rm_rugged,test_rm_street,test_rm_oldmoney_student,test_rm_minimal \
     --stability-photo data/clothing_images/grey_fit.jpg --stability-n 3 \
     --env ../Mira/backend/.env --out ../evals/reasoner/run1.json [--persist]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")


def _load_env(path: str) -> None:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"env file not found: {path}")
    import os

    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))


async def _drive(args: argparse.Namespace) -> dict:
    from services.reasoner import artifact_to_dict, run_ab, run_c, store_artifact
    from services.reasoner.checks import run_tier1, stability, tier2_invariant
    from services.reasoner.schema import RawRef, SubjectBlock
    from services.storage.closet_db import ClosetDatabase

    profile_names = [p.strip() for p in args.profiles.split(",") if p.strip()]
    photos = [p.strip() for p in args.photos.split(",") if p.strip()]

    # Seeded profiles are addressed by NAME on the CLI, but taste_identity + closet_items are keyed
    # by the UUID user_id (the prod contract). Resolve name -> uuid up front.
    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT name, user_id FROM users WHERE name = ANY(%s)", (profile_names,))
        name_to_uuid = {r["name"]: str(r["user_id"]) for r in cur.fetchall()}
    missing = [n for n in profile_names if n not in name_to_uuid]
    if missing:
        raise SystemExit(f"profiles not found in DB: {missing}")
    profiles = [(n, name_to_uuid[n]) for n in profile_names]

    def subject_for(name: str) -> SubjectBlock:
        return SubjectBlock(
            subject_type="worn_outfit",
            provenance="camera",
            garments=[],
            occasion=args.occasion,
            utterance=args.utterance,
            raw_ref=RawRef(image_url=name),
        )

    results: list[tuple[str, str, dict]] = []
    a_accuracy: dict[str, list] = {}
    for photo in photos:
        img = Path(photo).read_bytes()
        ab = await run_ab(img, subject_for(photo))
        a_accuracy[photo] = [
            {"role": g.role, "description": g.description, "colors": g.colors} for g in ab.perception.garments
        ]
        print(
            f"[A+B] {Path(photo).name}: "
            f"breaks={len(ab.verdict.breaks)} aesthetic={ab.verdict.aesthetic} "
            f"B_know={len(ab.verdict.knowledge_fired)}/{ab.verdict.knowledge_considered}"
        )
        for pname, puuid in profiles:
            art = await run_c(
                ab, session_id=Path(photo).name, turn_index=0, base_subject=subject_for(photo), user_id=puuid
            )
            d = artifact_to_dict(art)
            results.append((photo, pname, d))
            fb = art.fit_block
            sub = sum(1 for f in fb.fixes if f.source == "substitute_from_closet")
            print(
                f"    [C] {pname}: disp={art.derived.disposition} align={fb.direction_alignment.aligned} "
                f"fixes={len(fb.fixes)}(sub={sub}) C_know={len(fb.knowledge_fired)}"
            )
            if args.persist:
                store_artifact(art)

    # --- Tier 1
    tier1 = {f"{Path(ph).name}/{pr}": run_tier1(d) for ph, pr, d in results}
    tier1_fail = {k: v for k, v in tier1.items() if v}

    # --- Tier 2 per photo
    by_photo: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for ph, pr, d in results:
        by_photo[Path(ph).name].append((pr, d))
    tier2 = {photo: tier2_invariant(group) for photo, group in by_photo.items()}

    # --- Stability
    stab = None
    if args.stability_photo:
        img = Path(args.stability_photo).read_bytes()
        runs = []
        for _i in range(args.stability_n):
            ab = await run_ab(img, subject_for(args.stability_photo))
            art = await run_c(
                ab,
                session_id="stability",
                turn_index=0,
                base_subject=subject_for(args.stability_photo),
                user_id=profiles[0][1],
            )
            runs.append(artifact_to_dict(art))
        stab = stability(runs)

    report = {
        "photos": photos,
        "profiles": profile_names,
        "a_accuracy": a_accuracy,
        "tier1_fail": tier1_fail,
        "tier2": tier2,
        "stability": stab,
        "n_artifacts": len(results),
    }
    return report


def _print_summary(report: dict) -> None:
    print("\n" + "=" * 70)
    print("RUN-1 SUMMARY")
    print("=" * 70)
    t1 = report["tier1_fail"]
    print(f"TIER 1: {'GREEN — all checks pass' if not t1 else f'{len(t1)} artifact(s) with failures:'}")
    for k, v in t1.items():
        print(f"  {k}:")
        for check, probs in v.items():
            for pr in probs:
                print(f"    [{check}] {pr}")
    print("\nTIER 2 (invariant, per photo):")
    for photo, probs in report["tier2"].items():
        print(f"  {photo}: {'GREEN' if not probs else 'FAIL'}")
        for pr in probs:
            print(f"    {pr}")
    if report["stability"]:
        s = report["stability"]
        print(
            f"\nSTABILITY ({s['n']} runs): disposition={s['disposition']} breaks={s['breaks_count']} "
            f"top_fix_distinct={s['top_fix_distinct']}"
        )
    print("\nA-ACCURACY (eyeball A's garments vs the photo):")
    for photo, garments in report["a_accuracy"].items():
        print(f"  {Path(photo).name}: {[g['role'] + ':' + g['description'][:40] for g in garments]}")


def main() -> int:
    p = argparse.ArgumentParser(description="Run-1 Tier-1/Tier-2 drive harness for the reasoner.")
    p.add_argument("--photos", required=True, help="comma list of image paths")
    p.add_argument("--profiles", required=True, help="comma list of seeded test_ user ids")
    p.add_argument("--occasion", default=None)
    p.add_argument("--utterance", default=None)
    p.add_argument("--stability-photo", default=None, help="one photo run N times (same profile) for variance")
    p.add_argument("--stability-n", type=int, default=3)
    p.add_argument("--env", default="../Mira/backend/.env", help="path to a .env with OPENAI/ANTHROPIC/DB creds")
    p.add_argument("--out", default=None, help="write the JSON report here")
    p.add_argument("--persist", action="store_true", help="store artifacts to verdict_artifacts")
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
