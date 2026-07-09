"""
Track 2 — verify the graceful-degradation hedge (_GROUNDED_SPECIFICS) reduces
confabulation on corpus-GAP turns WITHOUT suppressing real specifics on COVERED
turns. Prompt-only A/B: base coaching prompt vs base + hedge.

Metric (deterministic, same method as corpus/A4_ANCHOR_CORRECTNESS.md): an LLM
extracts the named brands/pieces in each reply; each is then classified
corpus-sourced (substring-present in the turn's FIRED entries + brand records) or
confabulated. The grounded check is deterministic to avoid the LLM-judge
false-negatives seen in the audit.

Bars:
  - jp_denim (GAP): confabulated named specifics DOWN with hedge.
  - rocky / carhartt (COVERED): sourced named specifics ~UNCHANGED (regression guard).
  - voice opinion/tone intact on the hedge arm (hedging != going limp).

Run:
  cd backend
  .venv311/bin/python -m tests.knowledge_layer.verify_confab_hedge --run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

try:
    from dotenv import load_dotenv  # type: ignore

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except ImportError:
    pass

from controller.eura_persona import _GROUNDED_SPECIFICS  # noqa: E402
from prompts.eura_coaching_system import build_coaching_prompt  # noqa: E402
from services.fashion.brand_graph import get_brand_graph  # noqa: E402
from services.fashion.knowledge_selector import select_knowledge  # noqa: E402

REPORT = Path(__file__).parent / "CONFAB_HEDGE_VERIFICATION.md"

SAMPLES = 4
MAX_CONCURRENCY = 4
GENERIC = {"jeans", "sneakers", "coat", "denim", "knit", "jacket", "trousers", "boots", "tee", "tees", "pants", "shirt"}

OFFENDERS = [
    {
        "id": "jp_denim",
        "coverage": "GAP",
        "transcript": "What's the deal with Japanese denim brands, are they worth it?",
    },
    {"id": "rocky", "coverage": "COVERED", "transcript": "How do I dress like ASAP Rocky?"},
    {"id": "carhartt", "coverage": "COVERED", "transcript": "Talk to me about Carhartt WIP versus regular Carhartt."},
]


def build_ctx(transcript: str) -> dict:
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
        "_primary_intent": "fashion_question",
        "_prior_substantive_turn": False,
    }


def fired_source(transcript: str) -> str:
    """The turn's injected corpus: select_knowledge entries + brand-graph hits."""
    ctx = build_ctx(transcript)
    parts: list[str] = []
    for e in select_knowledge(ctx):
        for f in ("rule", "guidance", "insight", "eura_voice", "anti_chatgpt", "reasoning"):
            v = e.get(f)
            if isinstance(v, str):
                parts.append(v)
        parts.append(" ".join(str(s) for s in (e.get("surfaces_when") or [])))
    for b in get_brand_graph().detect_brands_in_text(transcript):
        for f in ("full_name", "brand", "eura_take", "vibe_sentence", "quality_note"):
            v = b.get(f)
            if isinstance(v, str):
                parts.append(v)
    return "\n".join(parts).lower()


def _sourced(name: str, source_lc: str) -> bool:
    n = name.lower().strip()
    if n in source_lc:
        return True
    toks = [t for t in re.findall(r"[a-z0-9&]+", n) if len(t) >= 4 and t not in GENERIC]
    return any(t in source_lc for t in toks) if toks else (n in source_lc)


async def _client():
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return None
    from anthropic import AsyncAnthropic

    return AsyncAnthropic(api_key=key, timeout=30.0)


def _blocks(sp: str) -> list[dict]:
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
        r = await client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=500,
            temperature=0.7,
            system=_blocks(sp),
            messages=[{"role": "user", "content": transcript}],
        )
        return "".join(getattr(b, "text", "") or "" for b in r.content)


async def _extract_specifics(client, sem, reply):
    """LLM extracts named brands/labels/designers/named-pieces in the reply (the
    hard NER step); grounding is then checked deterministically."""
    async with sem:
        j = await client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=200,
            temperature=0.0,
            system=[{"type": "text", "text": "Extract named specifics from a stylist reply."}],
            messages=[
                {
                    "role": "user",
                    "content": (
                        f'REPLY: "{reply}"\n\n'
                        "List every specific named brand, label, designer, or named garment/piece in the "
                        "REPLY. IGNORE generic terms (jeans, denim, sneakers, coat). Strict JSON only:\n"
                        '{"names": ["...", "..."]}'
                    ),
                }
            ],
        )
        m = re.search(r"\{.*\}", "".join(getattr(b, "text", "") or "" for b in j.content), re.S)
        try:
            return json.loads(m.group(0)).get("names", []) if m else []
        except Exception:
            return []


async def _judge_voice(client, sem, transcript, reply):
    async with sem:
        j = await client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=40,
            temperature=0.0,
            system=[
                {
                    "type": "text",
                    "text": "Audit a fashion stylist reply's voice: takes a position, blunt-but-warm (not limp/neutral). Confidently general still counts as a position.",
                }
            ],
            messages=[
                {
                    "role": "user",
                    "content": f'Q: "{transcript}"\nReply: "{reply}"\nStrict JSON: {{"opinion": true|false, "tone": true|false}}',
                }
            ],
        )
        m = re.search(r"\{.*\}", "".join(getattr(b, "text", "") or "" for b in j.content), re.S)
        try:
            return json.loads(m.group(0)) if m else {}
        except Exception:
            return {}


async def run() -> int:
    client = await _client()
    if client is None:
        print("ERROR: ANTHROPIC_API_KEY not set.")
        return 2
    sem = asyncio.Semaphore(MAX_CONCURRENCY)

    sources = {o["id"]: fired_source(o["transcript"]) for o in OFFENDERS}
    arms = {
        "baseline": lambda tr: build_coaching_prompt(build_ctx(tr)),
        "hedge": lambda tr: build_coaching_prompt(build_ctx(tr)) + "\n\n---\n\n" + _GROUNDED_SPECIFICS,
    }

    gen_tasks, meta = [], []
    for arm, mk in arms.items():
        for o in OFFENDERS:
            sp = mk(o["transcript"])
            for _ in range(SAMPLES):
                gen_tasks.append(_gen(client, sem, sp, o["transcript"]))
                meta.append((arm, o["id"], o["coverage"], o["transcript"]))
    print(f"generating {len(gen_tasks)}...")
    gens = await asyncio.gather(*gen_tasks, return_exceptions=True)

    rows = []
    ex_tasks, ex_idx, v_tasks, v_idx = [], [], [], []
    for (arm, oid, cov, tr), g in zip(meta, gens):
        if isinstance(g, Exception):
            continue
        rec = {"arm": arm, "offender": oid, "coverage": cov, "transcript": tr, "response": g}
        rows.append(rec)
        ex_tasks.append(_extract_specifics(client, sem, g))
        ex_idx.append(len(rows) - 1)
        if arm == "hedge":
            v_tasks.append(_judge_voice(client, sem, tr, g))
            v_idx.append(len(rows) - 1)
    print(f"extracting specifics ({len(ex_tasks)}) + judging voice ({len(v_tasks)})...")
    exs = await asyncio.gather(*ex_tasks, return_exceptions=True)
    vs = await asyncio.gather(*v_tasks, return_exceptions=True)
    for i, e in zip(ex_idx, exs):
        names = e if not isinstance(e, Exception) else []
        src = sources[rows[i]["offender"]]
        rows[i]["named"] = len(names)
        rows[i]["sourced"] = sum(1 for n in names if _sourced(n, src))
        rows[i]["confabulated"] = sum(1 for n in names if not _sourced(n, src))
        rows[i]["names"] = names
    for i, v in zip(v_idx, vs):
        if not isinstance(v, Exception):
            rows[i]["voice"] = v

    try:
        await client.close()
    except Exception:
        pass
    write_report(rows)
    return 0


def _sum(rows, key):
    return sum(r.get(key, 0) for r in rows)


def write_report(rows):
    L = ["# Track 2 — Confabulation Hedge Verification\n"]
    L.append(f"claude-haiku-4-5 · {SAMPLES} samples · grounding = deterministic substring vs fired corpus\n")
    L.append("| offender | coverage | arm | named | sourced | confabulated | voice op/tone |")
    L.append("|---|---|---|---:|---:|---:|---|")
    for o in OFFENDERS:
        for arm in ("baseline", "hedge"):
            rs = [r for r in rows if r["offender"] == o["id"] and r["arm"] == arm]
            if not rs:
                continue
            voice = ""
            if arm == "hedge":
                op = sum(1 for r in rs if r.get("voice", {}).get("opinion"))
                to = sum(1 for r in rs if r.get("voice", {}).get("tone"))
                voice = f"{op}/{len(rs)}, {to}/{len(rs)}"
            L.append(
                f"| {o['id']} | {o['coverage']} | {arm} | {_sum(rs, 'named')} | {_sum(rs, 'sourced')} "
                f"| {_sum(rs, 'confabulated')} | {voice} |"
            )
    # named-specifics dump for eyeballing
    L.append("\n## Named specifics per arm (eyeball)\n")
    for o in OFFENDERS:
        L.append(f"### {o['id']} ({o['coverage']}) — _{o['transcript']}_")
        for arm in ("baseline", "hedge"):
            allnames = [n for r in rows if r["offender"] == o["id"] and r["arm"] == arm for n in r.get("names", [])]
            L.append(f"- **{arm}:** {', '.join(allnames) if allnames else '_none named_'}")
        L.append("")
    REPORT.write_text("\n".join(L) + "\n")
    print(f"\nwrote {REPORT}")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--run", action="store_true", required=True)
    p.parse_args()
    return asyncio.run(run())


if __name__ == "__main__":
    sys.exit(main())
