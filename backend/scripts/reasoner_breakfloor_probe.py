#!/usr/bin/env python3
"""Break-set self-floor probe (board #404 §1, #402 §3 / #400 R2 match rule).

Answers the gate CD set BEFORE R2: R2 moves the diet verdict onto the break set on the assumption
that break sets are STABLE where the scalar (execution_score) is not — the rerun that scored 7 then 4
on identical input is the case in point. This runs the SAME profile K times (taste-injected, like the
negative control's noise-floor arm) on ONE photo and reports, per run, the (mechanic, severity)
multiset SIGNATURE plus the `what` strings and score. If the signature holds while the score moves,
R2 is sound and its self-floor is low. If the signature also moves, R2's single-run comparison
inherits the same problem and the design must switch to comparing distributions over K runs.

K defaults to 5 (#404 §5: two samples is a lower bound on noise, not a measurement).

Usage (from backend/):
  python -m scripts.reasoner_breakfloor_probe --photo data/clothing_images/grey_fit.jpg \
     --profile test_rm_rugged --env <repo>/backend/.env --k 5
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections import Counter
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


def _signature(breaks: list[dict]) -> tuple[tuple[str, str], ...]:
    """The R2 match-rule signature: sorted multiset of (mechanic, severity). Drops id (nonce) and
    what (prose) — both noisy, neither carries diet signal the signature does not already hold."""
    return tuple(sorted((str(b.get("mechanic")), str(b.get("severity"))) for b in breaks))


async def _drive(photo: str, profile: str, k: int, blind: bool) -> int:
    from services.reasoner import run_ab
    from services.reasoner.negative_control import run_ab_taste_injected
    from services.reasoner.schema import RawRef, SubjectBlock
    from services.storage.closet_db import ClosetDatabase

    # blind arm = the SHIPPING taste-blind verdict (board #407 §3): compare its break signature to the
    # taste-injected arm's. Blind with NO occasion break while injected reliably produces one is the
    # diet proven load-bearing on the clean signal.
    taste = None
    if not blind:
        db = ClosetDatabase()
        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT user_id FROM users WHERE name = %s", (profile,))
            row = cur.fetchone()
        if not row:
            raise SystemExit(f"profile not found: {profile}")
        taste = db.get_taste_identity(str(row["user_id"]))
        if not taste:
            raise SystemExit(f"profile {profile} has no taste_identity")

    subject = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        garments=[],
        occasion=None,
        utterance=None,
        raw_ref=RawRef(image_url=photo),
    )
    img = Path(photo).read_bytes()

    arm = "BLIND (shipping, taste-blind)" if blind else f"INJECTED (taste of {profile})"
    print(f"arm: {arm}")
    sigs: list[tuple] = []
    for i in range(k):
        if blind:
            vd = (await run_ab(img, subject)).verdict_d
        else:
            vd = await run_ab_taste_injected(img, subject, taste)
        breaks = vd.get("breaks") or []
        sig = _signature(breaks)
        sigs.append(sig)
        whats = [str(b.get("what"))[:80] for b in breaks]
        print(f"  run {i + 1}: signature={sig} whats={whats}")

    counts = Counter(sigs)
    modal, modal_n = counts.most_common(1)[0]
    disagreement = 1 - modal_n / len(sigs)
    print(f"\n{profile} x {Path(photo).name}, K={k} identical reruns:")
    print(f"  distinct signatures: {len(counts)}")
    print(f"  modal signature (x{modal_n}/{k}): {modal}")
    print(f"  DISAGREEMENT RATE (break-set self-floor): {disagreement:.2f}")
    if len(counts) == 1:
        print("  -> SIGNATURE STABLE. R2 as specified is sound; single-run comparison works.")
    else:
        print("  -> SIGNATURE MOVED. R2's single-run comparison inherits the noise problem — STOP and")
        print("     switch to distribution-over-K comparison per arm (board #404 §1 contingency).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--photo", required=True)
    ap.add_argument("--profile", default="test_rm_rugged")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--blind", action="store_true", help="run the shipping taste-blind arm (board #407 §3)")
    ap.add_argument("--env", default="../Mira/backend/.env")
    args = ap.parse_args()
    _load_env(args.env)
    return asyncio.run(_drive(args.photo, args.profile, args.k, args.blind))


if __name__ == "__main__":
    raise SystemExit(main())
