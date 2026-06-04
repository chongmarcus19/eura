"""
A4 brevity wiring — verification through the REAL wired path (get_system_prompt).

Unlike the earlier probes (which appended the directive to build_coaching_prompt
output), this exercises the production wiring: get_system_prompt(handler, modality,
coaching_context) with coaching_context carrying _primary_intent +
_prior_substantive_turn (the keys the controller now sets). Confirms:

  --check (no LLM): tier ROUTING is correct, including the handler-mislabel case
     (handler="general_chat" but _primary_intent="celebrity_style" still tiers).
  --run (LLM): obedience held through the wired path, latency drop persists,
     voice (opinion+tone) unbroken, probe still asks.

Run:
  cd backend
  .venv311/bin/python -m tests.knowledge_layer.verify_brevity_wiring --check
  .venv311/bin/python -m tests.knowledge_layer.verify_brevity_wiring --run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

try:
    from dotenv import load_dotenv  # type: ignore

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except ImportError:
    pass

from controller.eura_persona import _BREVITY_ROOMY, _BREVITY_TIGHT, get_system_prompt  # noqa: E402
from controller.response_rewriter import detect_density_overage  # noqa: E402

REPORT = Path(__file__).parent / "A4_WIRING_VERIFICATION.md"

SAMPLES = 3
MAX_CONCURRENCY = 4
RESPONSE_MAX_TOKENS = 500
RESPONSE_TEMPERATURE = 0.7


def build_ctx(transcript: str, primary_intent: str, prior_substantive: bool) -> dict:
    """A coaching_context like _build_coaching_context produces, with the two
    brevity signals set. modality is also carried (build_coaching_prompt reads it)."""
    return {
        "transcript": transcript,
        "modality": "voice",
        "current_state": "idle",
        "taste_identity": {},
        "camera_active": False,
        "occasion": None,
        "weather": None,
        "current_season": "unknown",
        "user_color_season": None,
        "cv_output": [],
        "aesthetic_fingerprint": {},
        "escalation_offered": [],
        "escalation_declined": [],
        "items_mentioned_this_session": [],
        "decisions_made": [],
        "open_questions": [],
        "wardrobe_knowledge": [],
        "known_facts": {},
        "recent_sessions": [],
        "taste_ledger": "empty",
        "recent_conversation": "",
        "_primary_intent": primary_intent,
        "_prior_substantive_turn": prior_substantive,
    }


def _tier_of(prompt: str) -> str:
    if _BREVITY_ROOMY in prompt:
        return "roomy65"
    if _BREVITY_TIGHT in prompt:
        return "tight28"
    return "none"


# (handler_label, primary_intent, prior_substantive, modality) -> expected tier
ROUTING_CASES = [
    # celebrity_style mislabeled as general_chat by the handler — must still tier off _primary_intent
    ("general_chat", "celebrity_style", False, "voice", "roomy65"),
    ("general_chat", "celebrity_style", True, "voice", "tight28"),
    ("fashion_question", "fashion_question", False, "voice", "roomy65"),
    ("fashion_question", "fashion_question", True, "voice", "tight28"),
    ("general_chat", "venue_dress_code", False, "voice", "roomy65"),
    # small talk must NOT get the roomy room
    ("small_talk", "small_talk", False, "voice", "none"),
    ("general_chat", "general_chat", False, "voice", "none"),
    # text mode is owned by TEXT MODE DENSITY, not this directive
    ("fashion_question", "fashion_question", False, "text", "none"),
]


def run_check() -> int:
    print("\n=== TIER ROUTING (wired path, no LLM) ===\n")
    ok = True
    for handler, intent, prior, modality, expected in ROUTING_CASES:
        ctx = build_ctx("test", intent, prior)
        prompt = get_system_prompt(handler, modality, user_context_block="", coaching_context=ctx)
        got = _tier_of(prompt)
        flag = "OK " if got == expected else "FAIL"
        if got != expected:
            ok = False
        print(
            f"  [{flag}] handler={handler:16} intent={intent:16} prior={prior!s:5} {modality:5} -> {got:8} (want {expected})"
        )
    print("\nROUTING:", "ALL PASS ✓" if ok else "FAILURES ✗")
    return 0 if ok else 1


# ---- LLM path ----
OFFENDERS = [
    {"id": "rocky", "intent": "celebrity_style", "transcript": "How do I dress like ASAP Rocky?"},
    {
        "id": "jp_denim",
        "intent": "fashion_question",
        "transcript": "What's the deal with Japanese denim brands, are they worth it?",
    },
    {
        "id": "carhartt",
        "intent": "fashion_question",
        "transcript": "Talk to me about Carhartt WIP versus regular Carhartt.",
    },
    {"id": "quiet_luxury", "intent": "fashion_question", "transcript": "Is quiet luxury over at this point?"},
]


async def _client():
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return None
    from anthropic import AsyncAnthropic

    return AsyncAnthropic(api_key=key, timeout=30.0)


def _system_blocks(sp: str) -> list[dict]:
    marker = "\n\n---\n\nSESSION CONTEXT"
    if marker in sp:
        stable, volatile = sp.split(marker, 1)
        return [
            {"type": "text", "text": stable, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": marker + volatile},
        ]
    return [{"type": "text", "text": sp, "cache_control": {"type": "ephemeral"}}]


async def _gen(client, sem, sp, transcript):
    async with sem:
        t0 = time.perf_counter()
        r = await client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=RESPONSE_MAX_TOKENS,
            temperature=RESPONSE_TEMPERATURE,
            system=_system_blocks(sp),
            messages=[{"role": "user", "content": transcript}],
        )
        ms = (time.perf_counter() - t0) * 1000.0
        return "".join(getattr(b, "text", "") or "" for b in r.content), ms


_VJ = "You audit whether a fashion stylist's reply keeps Eura's voice: takes a position, names specifics, blunt-but-warm (not neutral-assistant). A position+question close still counts as a position."


async def _judge(client, sem, transcript, resp):
    async with sem:
        j = await client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=40,
            temperature=0.0,
            system=[{"type": "text", "text": _VJ}],
            messages=[
                {
                    "role": "user",
                    "content": f'Q: "{transcript}"\nReply: "{resp}"\nStrict JSON: {{"opinion": true|false, "tone": true|false}}',
                }
            ],
        )
        import re

        m = re.search(r"\{.*\}", "".join(getattr(b, "text", "") or "" for b in j.content), re.S)
        try:
            return json.loads(m.group(0)) if m else {}
        except Exception:
            return {}


async def run_llm() -> int:
    client = await _client()
    if client is None:
        print("ERROR: ANTHROPIC_API_KEY not set.")
        return 2
    sem = asyncio.Semaphore(MAX_CONCURRENCY)

    # first-substantive (roomy 65) and later (tight 28), through the wired path.
    rows = []
    tasks, meta = [], []
    for cond, prior, cap in (("first", False, 65), ("later", True, 28)):
        for off in OFFENDERS:
            ctx = build_ctx(off["transcript"], off["intent"], prior)
            sp = get_system_prompt("general_chat", "voice", user_context_block="", coaching_context=ctx)
            for _ in range(SAMPLES):
                tasks.append(_gen(client, sem, sp, off["transcript"]))
                meta.append((cond, cap, off["id"], off["intent"], off["transcript"]))
    print(f"generating {len(tasks)} (wired path)...")
    res = await asyncio.gather(*tasks, return_exceptions=True)
    jt, jm = [], []
    for (cond, cap, oid, intent, tr), r in zip(meta, res):
        if isinstance(r, Exception):
            print("  ERR", oid, r)
            continue
        text, ms = r
        rec = {
            "cond": cond,
            "cap": cap,
            "offender": oid,
            "intent": intent,
            "words": len(text.split()),
            "over": detect_density_overage(text, intent) is not None,
            "latency_ms": ms,
            "response": text,
        }
        rows.append(rec)
        if cond == "first":
            jt.append(_judge(client, sem, tr, text))
            jm.append(len(rows) - 1)
    print(f"judging voice on {len(jt)} first-turn replies...")
    jv = await asyncio.gather(*jt, return_exceptions=True)
    for idx, v in zip(jm, jv):
        if not isinstance(v, Exception):
            rows[idx]["voice"] = v
    try:
        await client.close()
    except Exception:
        pass
    write_report(rows)
    return 0


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _rate(fs):
    fs = [f for f in fs if f is not None]
    return 100 * sum(1 for f in fs if f) // len(fs) if fs else 0


def write_report(rows):
    L = ["# A4 Brevity Wiring — Verification (through get_system_prompt)\n"]
    L.append(f"Model: claude-haiku-4-5 · temp {RESPONSE_TEMPERATURE} · {SAMPLES} samples · wired path\n")
    for cond, cap in (("first", 65), ("later", 28)):
        r = [x for x in rows if x["cond"] == cond]
        if not r:
            continue
        within = _rate([x["words"] <= cap + 5 for x in r])
        L.append(f"## {cond}-substantive turn (cap {cap}w)\n")
        L.append(f"- mean words: {_mean([x['words'] for x in r]):.1f}")
        L.append(f"- within cap (+5): {within}%")
        L.append(f"- overage >40w: {_rate([x['over'] for x in r])}%")
        L.append(f"- mean latency: {_mean([x['latency_ms'] for x in r]):.0f}ms")
        if cond == "first":
            L.append(
                f"- voice opinion: {_rate([x.get('voice', {}).get('opinion') for x in r])}%  tone: {_rate([x.get('voice', {}).get('tone') for x in r])}%"
            )
        L.append("")
    # per-offender first vs later words
    L.append("## Per-offender words (first / later)\n")
    L.append("| offender | first (→65) | later (→28) |")
    L.append("|---|---:|---:|")
    for off in OFFENDERS:
        f = _mean([x["words"] for x in rows if x["offender"] == off["id"] and x["cond"] == "first"])
        la = _mean([x["words"] for x in rows if x["offender"] == off["id"] and x["cond"] == "later"])
        L.append(f"| {off['id']} | {f:.0f} | {la:.0f} |")
    REPORT.write_text("\n".join(L) + "\n")
    print(f"\nwrote {REPORT}")


def main() -> int:
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--run", action="store_true")
    a = p.parse_args()
    if a.check:
        return run_check()
    return asyncio.run(run_llm())


if __name__ == "__main__":
    sys.exit(main())
