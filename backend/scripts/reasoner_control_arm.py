#!/usr/bin/env python3
"""Zero-strip control-arm proof (board #381 Q3-inverted, #383 §5): fork ON + verdict PRESENT is
byte-identical to prod, through a REAL controller turn. Proves ROUTING and INERTNESS only — at zero
strips nothing consumes the verdict, so inertness is ALL this can prove (it is NOT a quality result).

Deterministic + offline: assembles the coaching system prompt via the real _build_coaching_context
(which threads state.get_verdict() into the context) + get_system_prompt, with the flag off then on.
No LLM call, no photo. Needs DB only (seeded profile -> uuid + tier1 load).

Usage (from backend/):
  python -m scripts.reasoner_control_arm --profile test_rm_rugged --env ../Mira/backend/.env
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# A complete-enough canned verdict artifact (truthy dict; never a partial — B failure would yield
# None). Content is irrelevant at zero strips: nothing reads it yet. That is the point.
_CANNED_VERDICT = {
    "artifact_id": "control-arm",
    "schema_version": "1.0",
    "verdict_block": {
        "aesthetic": ["workwear"],
        "whats_carrying_it": "the boot-cut proportion",
        "occasion_read": "weekend casual",
        "verdict": {"judgment": "solid within its own lane"},
        "breaks": [{"id": "b1", "mechanic": "color", "what": "belt fights the palette", "severity": "minor"}],
    },
    "fit_block": {"fixes": [{"rank": 1, "fix": "swap to a brown work belt"}]},
}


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


def _resolve_uuid(profile: str) -> str:
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT user_id FROM users WHERE name = %s", (profile,))
        row = cur.fetchone()
    if not row:
        raise SystemExit(f"profile not found in DB: {profile}")
    return str(row["user_id"])


async def _drive(profile: str, handler: str, modality: str) -> int:
    from controller.eura_persona import get_system_prompt
    from controller.mira_controller import MiraController

    uuid = _resolve_uuid(profile)
    controller = MiraController(user_id=uuid, modality=modality)

    # 1) WIRING: inject a verdict and confirm _build_coaching_context threads it through.
    controller.state.set_verdict(_CANNED_VERDICT)
    ctx = await controller._build_coaching_context("how does this look")
    assert ctx.get("verdict") == _CANNED_VERDICT, "FAIL: verdict did not reach coaching_context"
    wiring_ok = True

    # 2) ROUTING + INERTNESS: same context, flag off vs on -> byte-identical prompt.
    os.environ.pop("EURA_COACHING_FORK_ENABLED", None)
    prod_prompt = get_system_prompt(handler, modality, coaching_context=ctx)

    os.environ["EURA_COACHING_FORK_ENABLED"] = "1"
    fork_prompt = get_system_prompt(handler, modality, coaching_context=ctx)

    # 3) ROUTING engaged: prove the fork branch actually ran (not just equal output by luck).
    import prompts.eura_coaching_fork as ecf

    engaged = {"n": 0}
    real = ecf.build_coaching_prompt_fork
    ecf.build_coaching_prompt_fork = lambda c: (engaged.__setitem__("n", engaged["n"] + 1), real(c))[1]
    try:
        _ = get_system_prompt(handler, modality, coaching_context=ctx)  # flag still on
    finally:
        ecf.build_coaching_prompt_fork = real
    os.environ.pop("EURA_COACHING_FORK_ENABLED", None)

    identical = prod_prompt == fork_prompt
    print(f"profile={profile} handler={handler} modality={modality}")
    print(f"  [wiring]   verdict reaches coaching_context : {'PASS' if wiring_ok else 'FAIL'}")
    print(f"  [routing]  fork branch engaged (flag on)    : {'PASS' if engaged['n'] == 1 else 'FAIL'}")
    print(f"  [inertness] fork prompt == prod prompt      : {'PASS' if identical else 'FAIL'}")
    print(f"  prompt chars: prod={len(prod_prompt)} fork={len(fork_prompt)}")
    if not identical:
        # Localize the first divergence for debugging.
        for i, (a, b) in enumerate(zip(prod_prompt, fork_prompt)):
            if a != b:
                print(f"  first diff at char {i}: prod={prod_prompt[i : i + 40]!r} fork={fork_prompt[i : i + 40]!r}")
                break
    ok = wiring_ok and engaged["n"] == 1 and identical
    print(f"\nCONTROL ARM: {'GREEN — routing + inertness proven (NOT a quality result)' if ok else 'RED'}")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="test_rm_rugged")
    ap.add_argument("--handler", default="rating")
    ap.add_argument("--modality", default="voice")
    ap.add_argument("--env", default="../Mira/backend/.env")
    args = ap.parse_args()
    _load_env(args.env)
    return asyncio.run(_drive(args.profile, args.handler, args.modality))


if __name__ == "__main__":
    raise SystemExit(main())
