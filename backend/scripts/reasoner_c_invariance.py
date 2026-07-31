#!/usr/bin/env python3
"""C-INVARIANCE CONTROL driver (board #407 §6) — does taste VETO in Phase C? It must not.

The negative control proves taste does not reach B. This mirror proves taste does not VETO in C: it
holds ONE verdict fixed (A+B once) and reruns C across N taste profiles, asserting the disposition and
break set are INVARIANT while fixes/wording/alignment are FREE to vary (#394 §5). Reports the fixes
side by side so a human sees whether the variation is wording/ranking (correct) or judgement (a leak).

TEST-ONLY. Gated behind --i-understand-this-is-a-control. Persists nothing.

Usage (from backend/):
  python -m scripts.reasoner_c_invariance \
     --photo data/clothing_images/80s_fit.jpg \
     --profiles test_rm_rugged,test_rm_street,test_rm_oldmoney_student,test_rm_minimal \
     --env <repo>/backend/.env --i-understand-this-is-a-control
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _load_env(path: str) -> None:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"env file not found: {path}")
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))


async def _drive(photo: str, profile_names: list[str], occasion: str | None, utterance: str | None) -> int:
    from services.reasoner import run_ab
    from services.reasoner.c_invariance import c_invariance_control
    from services.reasoner.schema import RawRef, SubjectBlock
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT name, user_id FROM users WHERE name = ANY(%s)", (profile_names,))
        name_to_uuid = {r["name"]: str(r["user_id"]) for r in cur.fetchall()}
    missing = [n for n in profile_names if n not in name_to_uuid]
    if missing:
        raise SystemExit(f"profiles not found: {missing}")

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        garments=[],
        occasion=occasion,
        utterance=utterance,
        raw_ref=RawRef(image_url=photo),
    )
    img = Path(photo).read_bytes()

    # A+B ONCE — the fixed verdict every profile's C shares.
    ab = await run_ab(img, subject)
    profiles = [(name, name_to_uuid[name]) for name in profile_names]
    result = await c_invariance_control(ab, subject, profiles, session_id=Path(photo).name)

    print(
        f"[{Path(photo).name}] fixed verdict: disposition={result.verdict_disposition} signature={result.verdict_signature}"
    )
    print(f"  -> {result.verdict}")
    if result.violations:
        for v in result.violations:
            print(f"  VIOLATION: {v}")
    print("  side-by-side (FREE to vary — alignment / ranked fixes / enhancement):")
    for profile, alignment, fixes, enhancement in result.side_by_side:
        print(f"    [{profile}] align={alignment} fixes={fixes} enhancement={enhancement!r}")
    for w in result.warnings:
        print(f"  warning: {w}")
    return 0 if result.invariant_held else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="C-invariance control: taste must not veto in Phase C.")
    ap.add_argument("--photo", required=True)
    ap.add_argument("--profiles", required=True)
    ap.add_argument("--occasion", default=None)
    ap.add_argument("--utterance", default=None)
    ap.add_argument("--env", default="../Mira/backend/.env")
    ap.add_argument(
        "--i-understand-this-is-a-control",
        dest="gate",
        action="store_true",
        help="REQUIRED. Acknowledge this is a test-only control that reruns C per profile.",
    )
    args = ap.parse_args()
    if not args.gate:
        raise SystemExit("REFUSED: pass --i-understand-this-is-a-control to run the C-invariance control.")
    _load_env(args.env)
    names = [p.strip() for p in args.profiles.split(",") if p.strip()]
    return asyncio.run(_drive(args.photo, names, args.occasion, args.utterance))


if __name__ == "__main__":
    raise SystemExit(main())
