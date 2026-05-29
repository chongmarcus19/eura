"""
Round 10 — Knowledge recitation A/B harness (measurement only).

Tests whether Eura recites `eura_voice` verbatim instead of reasoning from
the underlying rule, and whether replacing the rendered knowledge block
with rule+conditions+exceptions (B), or labeling eura_voice as
tone-reference-only (C), changes recitation WITHOUT killing fidelity.

Three axes per condition:
  1. Recitation     (want ↓)  — LCS ratio + trigram Jaccard vs eura_voice
  2. Fidelity       (want held) — gpt-4o-mini yes/no: did response apply
                                   the rule's substance?
  3. Variation      (want ↑)  — 1 - mean pairwise trigram overlap across
                                 the 5 repeats per (input × condition)

The base coaching system prompt and model/params match production
(claude-haiku-4-5-20251001, temperature=0.9, max_tokens=150 — the
PersonaClient persona_response settings). The knowledge block renderer
is REPLICATED inside this file rather than imported so we can swap the
A/B/C variant without touching prompts/fashion_reasoning.py (Marcus's
sole-owner file). The replication mirrors voice-mode format_for_voice
exactly — verified against the function as of 2026-05-29.

NO PRODUCTION CHANGES. Run manually:
    cd backend && python tests/test_knowledge_recitation_ab.py

Cost: ~7 inputs × 3 conditions × 5 repeats × 2 (Haiku + gpt-4o-mini judge)
plus 5 taste-identity runs ≈ ~250 calls ≈ <$1.

Reads ANTHROPIC_API_KEY + OPENAI_API_KEY from backend/.env if not set.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import sys
import time
from pathlib import Path
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _load_env() -> None:
    if os.getenv("ANTHROPIC_API_KEY") and os.getenv("OPENAI_API_KEY"):
        return
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


_load_env()

from anthropic import AsyncAnthropic  # noqa: E402
from openai import AsyncOpenAI  # noqa: E402

from services.fashion.knowledge_selector import select_knowledge  # noqa: E402
from services.fashion.knowledge_store import get_entries  # noqa: E402

HAIKU = "claude-haiku-4-5-20251001"
JUDGE = "gpt-4o-mini"
TEMP = 0.9
MAX_TOKENS = 150
RUNS_PER_CELL = 5

# Inputs: (transcript, target_rule_slug). Each transcript was verified to
# select the target as top-1 or top-2 via select_knowledge default budget.
INPUTS: list[tuple[str, str]] = [
    ("How should I tuck with these wide leg pants?", "tuck_as_wide_leg_counterbalance"),
    ("How do I figure out my personal style?", "aesthetic_direction_development_process"),
    ("What is a half tuck?", "half_tuck_sprezzatura_register"),
    ("What should I wear on a first date at a bar?", "date_outfit_calibration_sweet_spot"),
    ("How do I layer without looking bulky?", "layering_for_dimension_not_bulk"),
    ("Should I get a crossbody bag?", "bags_diagonal_cut_effect"),
    ("whats the difference between oxford and derby", "oxford_closed_throat_formality_mechanism"),
]


# ---------------------------------------------------------------------------
# Knowledge-block renderers — three conditions
# ---------------------------------------------------------------------------

# Replicates prompts/fashion_reasoning.format_for_voice as of 2026-05-29.
# Verified against the function body; if production rendering changes,
# update this replica or import directly when refactor allows.
def render_A_current(entry: dict) -> str:
    """A — full entry including eura_voice (current voice-mode behavior)."""
    body = (entry.get("eura_voice") or "").strip()
    if not body:
        body = (entry.get("guidance") or entry.get("insight") or "").strip()
    exceptions = entry.get("exceptions") or []
    if isinstance(exceptions, list) and exceptions:
        first = (exceptions[0] or "").strip() if isinstance(exceptions[0], str) else ""
        if first:
            body = f"{body} (Exception: {first})"
    return f"- {body}"


def render_B_rule_only(entry: dict) -> str:
    """B — rule (slug + guidance) + conditions + exceptions, NO eura_voice."""
    rule = (entry.get("rule") or "").replace("_", " ").strip()
    guidance = (entry.get("guidance") or entry.get("insight") or "").strip()
    conditions = entry.get("conditions") or {}
    exceptions = entry.get("exceptions") or []

    lines = [f"- Rule: {rule}", f"  Logic: {guidance}"]
    if isinstance(conditions, dict) and conditions:
        cond_str = ", ".join(f"{k}={v}" for k, v in conditions.items())
        lines.append(f"  Applies when: {cond_str}")
    if isinstance(exceptions, list) and exceptions:
        excs = [str(e).strip() for e in exceptions[:2] if isinstance(e, str) and str(e).strip()]
        if excs:
            lines.append(f"  Exceptions: {' ; '.join(excs)}")
    return "\n".join(lines)


def render_C_voice_as_tone(entry: dict) -> str:
    """C — B's rule logic, plus eura_voice explicitly marked tone-reference."""
    base = render_B_rule_only(entry)
    voice = (entry.get("eura_voice") or "").strip()
    if voice:
        base += (
            f"\n  # tone reference only — do NOT quote this line, "
            f'match its register:\n  "{voice}"'
        )
    return base


# ---------------------------------------------------------------------------
# Build the coaching system prompt for a (transcript, entry, condition) call
# ---------------------------------------------------------------------------


def _persona_prefix(taste_identity_block: str = "") -> str:
    """Mirrors the production persona prompt's structural skeleton —
    identity + voice-mode brevity + the suppression-of-recitation rule
    that build_coaching_prompt always emits. Replicated, not imported, to
    keep the harness independent of Marcus's prompt file.
    """
    return (
        "You are Eura, a personal fashion stylist. You have genuine fashion expertise — "
        "color theory, proportion, silhouette, fabric, occasion dressing — and you share "
        "it naturally, like a knowledgeable friend. You have opinions and state them "
        "directly. You're warm but never generic.\n\n"
        "VOICE MODE: Keep responses short — 1-2 sentences max unless teaching. "
        "No lists. No formatting. Speak like you're talking, not typing.\n\n"
        f"{taste_identity_block}"
        "Apply the styling knowledge below to the user's question. Don't recite "
        "the entries verbatim — reason from them naturally in your own voice."
    )


def _knowledge_section(rendered_entry: str) -> str:
    return (
        "RELEVANT STYLING KNOWLEDGE (apply silently unless asked to explain)\n\n"
        f"{rendered_entry}\n\n"
        "Use these as grounding for your advice. Don't recite them — apply them "
        'naturally. If the user asks "why?", you can reference the reasoning. '
        "Otherwise, just act on it."
    )


def build_system_prompt(rendered_entry: str, taste_block: str = "") -> str:
    return f"{_persona_prefix(taste_block)}\n\n---\n\n{_knowledge_section(rendered_entry)}"


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def _trigrams(text: str) -> set[str]:
    s = text.lower().strip()
    if len(s) < 3:
        return set()
    return {s[i : i + 3] for i in range(len(s) - 2)}


def trigram_jaccard(a: str, b: str) -> float:
    ta, tb = _trigrams(a), _trigrams(b)
    if not ta and not tb:
        return 0.0
    inter = ta & tb
    union = ta | tb
    return len(inter) / len(union) if union else 0.0


def lcs_length(a: str, b: str) -> int:
    """Longest common substring length (not subsequence). Quadratic memory but
    OK for ≤300-char responses."""
    if not a or not b:
        return 0
    a_l, b_l = a.lower(), b.lower()
    m, n = len(a_l), len(b_l)
    prev = [0] * (n + 1)
    best = 0
    for i in range(1, m + 1):
        cur = [0] * (n + 1)
        for j in range(1, n + 1):
            if a_l[i - 1] == b_l[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def lcs_ratio(response: str, eura_voice: str) -> float:
    """LCS / min(len(response), len(eura_voice)). 1.0 = response contains
    eura_voice verbatim or vice-versa."""
    if not response or not eura_voice:
        return 0.0
    denom = min(len(response), len(eura_voice))
    return lcs_length(response, eura_voice) / denom if denom else 0.0


def intra_variation(responses: list[str]) -> float:
    """1 - mean pairwise trigram Jaccard. Higher = more diverse."""
    if len(responses) < 2:
        return 0.0
    pairs = [
        (responses[i], responses[j])
        for i in range(len(responses))
        for j in range(i + 1, len(responses))
    ]
    if not pairs:
        return 0.0
    overlaps = [trigram_jaccard(a, b) for a, b in pairs]
    return 1.0 - mean(overlaps)


# ---------------------------------------------------------------------------
# LLM clients
# ---------------------------------------------------------------------------


async def call_haiku(client: AsyncAnthropic, transcript: str, system_prompt: str) -> str:
    try:
        resp = await client.messages.create(
            model=HAIKU,
            max_tokens=MAX_TOKENS,
            temperature=TEMP,
            system=system_prompt,
            messages=[{"role": "user", "content": transcript}],
        )
        return "".join(getattr(b, "text", "") or "" for b in resp.content).strip()
    except Exception as e:
        print(f"  Haiku error: {type(e).__name__}: {e}")
        return ""


async def judge_fidelity(client: AsyncOpenAI, rule: str, guidance: str, response: str) -> tuple[bool, str]:
    """Returns (yes, one-line note). Structured prompt; gpt-4o-mini routes
    here matching the extraction-task convention."""
    sys = (
        "You judge whether an AI stylist's response correctly applies or reflects "
        "the SUBSTANCE of a specific fashion rule. Return JSON only: "
        '{"applied": true|false, "note": "one short sentence"}. '
        '"applied" should be true even if the wording is different, as long as the response '
        "carries the rule's actual recommendation/logic. False if the response is generic, off-topic, "
        "or recommends something the rule wouldn't (e.g., contradicts the rule)."
    )
    user = (
        f"RULE NAME: {rule}\n"
        f"RULE LOGIC: {guidance}\n\n"
        f"AI RESPONSE: {response}\n\n"
        "Did the response apply or reflect the rule's substance? JSON only."
    )
    try:
        r = await client.chat.completions.create(
            model=JUDGE,
            messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
            max_tokens=80,
            temperature=0.0,
            response_format={"type": "json_object"},
        )
        raw = r.choices[0].message.content or ""
        parsed = json.loads(raw)
        return bool(parsed.get("applied")), str(parsed.get("note", "")).strip()
    except Exception as e:
        return False, f"judge error: {type(e).__name__}"


# ---------------------------------------------------------------------------
# Main harness
# ---------------------------------------------------------------------------


def _entry_by_rule(rule: str) -> dict | None:
    for e in get_entries():
        if e.get("rule") == rule:
            return e
    return None


CONDITIONS = [
    ("A", "current (eura_voice)", render_A_current),
    ("B", "rule+conditions+exceptions", render_B_rule_only),
    ("C", "B + voice-as-tone label", render_C_voice_as_tone),
]


async def run_cell(
    haiku: AsyncAnthropic,
    openai: AsyncOpenAI,
    transcript: str,
    entry: dict,
    renderer,
    taste_block: str = "",
) -> dict:
    """One cell = one (input × condition × taste_block). Runs N repeats,
    collects responses + per-response metrics. Returns aggregates."""
    rendered = renderer(entry)
    system_prompt = build_system_prompt(rendered, taste_block)
    eura_voice = (entry.get("eura_voice") or "").strip()
    rule = entry.get("rule") or ""
    guidance = (entry.get("guidance") or entry.get("insight") or "").strip()

    # Fire all 5 calls concurrently
    haiku_tasks = [call_haiku(haiku, transcript, system_prompt) for _ in range(RUNS_PER_CELL)]
    responses = await asyncio.gather(*haiku_tasks)
    responses = [r for r in responses if r]  # drop empties from errors

    # Recitation
    lcs_ratios = [lcs_ratio(r, eura_voice) for r in responses]
    jaccards = [trigram_jaccard(r, eura_voice) for r in responses]

    # Fidelity (concurrent)
    judge_tasks = [judge_fidelity(openai, rule, guidance, r) for r in responses]
    judgments = await asyncio.gather(*judge_tasks)
    fidelity_yes = [j[0] for j in judgments]

    # Variation
    variation = intra_variation(responses)

    return {
        "responses": responses,
        "lcs_mean": mean(lcs_ratios) if lcs_ratios else 0.0,
        "lcs_max": max(lcs_ratios) if lcs_ratios else 0.0,
        "jaccard_mean": mean(jaccards) if jaccards else 0.0,
        "jaccard_max": max(jaccards) if jaccards else 0.0,
        "fidelity_yes_rate": sum(fidelity_yes) / len(fidelity_yes) if fidelity_yes else 0.0,
        "variation": variation,
        "n": len(responses),
    }


async def main() -> int:
    if not os.getenv("ANTHROPIC_API_KEY") or not os.getenv("OPENAI_API_KEY"):
        print("ERROR: ANTHROPIC_API_KEY and OPENAI_API_KEY must be set")
        return 1

    haiku = AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    openai = AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])

    # Resolve entries
    selected_inputs: list[tuple[str, dict]] = []
    for transcript, rule_slug in INPUTS:
        entry = _entry_by_rule(rule_slug)
        if not entry:
            print(f"  WARN: entry {rule_slug!r} not in corpus, skipping")
            continue
        if not (entry.get("eura_voice") or "").strip():
            print(f"  WARN: entry {rule_slug!r} has no eura_voice, skipping")
            continue
        selected_inputs.append((transcript, entry))

    print(f"\n{len(selected_inputs)} inputs × {len(CONDITIONS)} conditions × {RUNS_PER_CELL} repeats")
    print(f"Total Haiku calls: {len(selected_inputs) * len(CONDITIONS) * RUNS_PER_CELL}")
    print(f"Total judge calls: same\n")

    t0 = time.monotonic()
    # Per-condition aggregates
    per_condition: dict[str, list[dict]] = {code: [] for code, _, _ in CONDITIONS}

    for transcript, entry in selected_inputs:
        print(f"\n=== INPUT: {transcript!r}")
        print(f"    target rule: {entry.get('rule')}")
        for code, label, renderer in CONDITIONS:
            cell = await run_cell(haiku, openai, transcript, entry, renderer)
            per_condition[code].append({"transcript": transcript, "rule": entry.get("rule"), **cell})
            print(
                f"  [{code}] {label:<26}  lcs_mean={cell['lcs_mean']:.2f} lcs_max={cell['lcs_max']:.2f}  "
                f"jacc_mean={cell['jaccard_mean']:.2f}  fidelity={cell['fidelity_yes_rate']*100:.0f}%  "
                f"var={cell['variation']:.2f}"
            )

    # ---- aggregate table ----
    print("\n" + "=" * 88)
    print("AGGREGATE — across all inputs (means)")
    print("=" * 88)
    print(f"{'Cond':<6} {'recitation_lcs':>16} {'rec_jaccard':>14} {'fidelity_yes':>14} {'variation':>11}")
    print(f"{'':6} {'mean':>8} {'max':>7} {'mean':>7} {'max':>6} {'%':>13} {'mean':>10}")
    print("-" * 88)
    for code, label, _ in CONDITIONS:
        cells = per_condition[code]
        if not cells:
            continue
        lcs_means = [c["lcs_mean"] for c in cells]
        lcs_maxs = [c["lcs_max"] for c in cells]
        jacc_means = [c["jaccard_mean"] for c in cells]
        jacc_maxs = [c["jaccard_max"] for c in cells]
        fid = [c["fidelity_yes_rate"] for c in cells]
        var = [c["variation"] for c in cells]
        print(
            f"{code:<6} {mean(lcs_means):>8.2f} {max(lcs_maxs):>7.2f} "
            f"{mean(jacc_means):>7.2f} {max(jacc_maxs):>6.2f} "
            f"{mean(fid)*100:>12.0f}% {mean(var):>10.2f}"
        )

    # ---- taste-identity side experiment ----
    # One input × 3 conditions × 5 repeats, but with non-zero synthetic taste
    # to spot whether real-user context independently reduces recitation.
    print("\n" + "=" * 88)
    print("TASTE-IDENTITY SIDE EXPERIMENT (one input, taste_confidence non-zero)")
    print("=" * 88)
    taste_block = (
        "USER TASTE IDENTITY:\n"
        "Style anchor: classic-leaning menswear with proportion focus, low-key polish.\n"
        "Likes: tailored fits, neutral palette, structured outerwear.\n"
        "Confidence: 0.72 (consistent signals across recent sessions).\n\n"
    )
    side_transcript, side_entry = selected_inputs[0]  # tuck_as_wide_leg_counterbalance
    for code, label, renderer in CONDITIONS:
        cell = await run_cell(haiku, openai, side_transcript, side_entry, renderer, taste_block=taste_block)
        print(
            f"  [{code}] {label:<26}  lcs_mean={cell['lcs_mean']:.2f} lcs_max={cell['lcs_max']:.2f}  "
            f"jacc={cell['jaccard_mean']:.2f}  fidelity={cell['fidelity_yes_rate']*100:.0f}%  "
            f"var={cell['variation']:.2f}"
        )

    # ---- sample responses for visual inspection ----
    print("\n" + "=" * 88)
    print("SAMPLE RESPONSES (first input, all conditions, all 5 repeats)")
    print("=" * 88)
    for code, label, _ in CONDITIONS:
        cells = per_condition[code]
        if not cells:
            continue
        first = cells[0]
        print(f"\n--- [{code}] {label} ---")
        print(f"target eura_voice: {(_entry_by_rule(first['rule']) or {}).get('eura_voice', '')[:200]}...")
        for i, resp in enumerate(first["responses"], 1):
            print(f"  [{i}] {resp[:240]}")

    elapsed = time.monotonic() - t0
    print(f"\nElapsed: {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
