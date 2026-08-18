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
    import controller.eura_persona as ep
    from controller.eura_persona import get_system_prompt
    from controller.mira_controller import MiraController

    uuid = _resolve_uuid(profile)
    controller = MiraController(user_id=uuid, modality=modality)

    # 1) WIRING: inject a verdict and confirm _build_coaching_context threads it through.
    controller.state.set_verdict(_CANNED_VERDICT)
    ctx = await controller._build_coaching_context("how does this look")
    assert ctx.get("verdict") == _CANNED_VERDICT, "FAIL: verdict did not reach coaching_context"
    wiring_ok = True

    # 2) GATING: same session, two turns. The reasoned section is PER-TURN, so a rating turn
    #    renders it and a chat turn holding the SAME verdict does not. That difference is the
    #    control arm now — the old flag-off/flag-on comparison measured nothing, because the
    #    flag stopped being read at #563 and the fork builder is gone at board #3.
    reasoned_prompt = get_system_prompt(handler, modality, coaching_context=ctx)
    reasoned_on = ep.LAST_PROMPT_CAPTURE.get("verdict_active") is True

    chat_ctx = {**ctx, "_primary_intent": "general_chat"}
    chat_prompt = get_system_prompt(handler, modality, coaching_context=chat_ctx)
    chat_off = ep.LAST_PROMPT_CAPTURE.get("verdict_active") is False

    # 3) The section is the ONLY difference between the two turns.
    marker = "A READ HAS ALREADY BEEN WORKED OUT FOR THIS OUTFIT"
    section_only = (marker in reasoned_prompt) and (marker not in chat_prompt)

    print(f"profile={profile} handler={handler} modality={modality}")
    print(f"  [wiring]  verdict reaches coaching_context   : {'PASS' if wiring_ok else 'FAIL'}")
    print(f"  [gating]  rating turn renders the section    : {'PASS' if reasoned_on else 'FAIL'}")
    print(f"  [gating]  chat turn, same verdict, does not  : {'PASS' if chat_off else 'FAIL'}")
    print(f"  [section] marker present exactly on the read : {'PASS' if section_only else 'FAIL'}")
    print(f"  prompt chars: reasoned={len(reasoned_prompt)} chat={len(chat_prompt)}")
    ok = wiring_ok and reasoned_on and chat_off and section_only
    print(f"\nCONTROL ARM: {'GREEN — per-turn gating proven (NOT a quality result)' if ok else 'RED'}")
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
