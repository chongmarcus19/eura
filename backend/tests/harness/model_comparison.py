"""
Model Comparison — Personality Texture Test.

Runs the same 10 personality-revealing scenarios through every available
provider/model using the IDENTICAL system prompt assembled by
`build_coaching_prompt()`. Goal: see whether Eura's personality ceiling
is set by the prompt or by the model.

Standalone manual-run experiment. Calls paid APIs. Run with:

    cd backend && python -m tests.harness.model_comparison

Output: a side-by-side markdown report at
backend/tests/harness/results/model_comparison_<timestamp>.md.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

_BACKEND = Path(__file__).resolve().parents[2]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_BACKEND / ".env")

from prompts.eura_coaching_system import build_coaching_prompt  # noqa: E402

# Reuse scenarios + helpers from the comprehensive harness — single source of truth
from tests.harness.comprehensive_harness import (  # noqa: E402
    SCENARIOS,
    _ctx_with_transcript,
    _user_msg,
    _word_count,
    check_response,
)

# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

MODELS: list[dict[str, Any]] = [
    {
        "id": "gemini-2.5-flash",
        "provider": "google",
        "label": "Gemini 2.5 Flash (current)",
        "is_baseline": True,
    },
    {
        "id": "gemini-2.5-pro",
        "provider": "google",
        "label": "Gemini 2.5 Pro",
    },
    {
        "id": "claude-sonnet-4-20250514",
        "provider": "anthropic",
        "label": "Claude Sonnet 4",
    },
    {
        "id": "gpt-4o",
        "provider": "openai",
        "label": "GPT-4o",
    },
]

PERSONALITY_SCENARIO_IDS = [
    "S01",
    "S05",
    "S06",
    "S07",
    "S08",
    "S09a",
    "S09d",
    "S10",
    "S12b",
    "ST01",
]

TEMPERATURE = 0.7
MAX_TOKENS = 300
INTER_CALL_DELAY_S = 1.0
INTER_MODEL_DELAY_S = 2.0

# ---------------------------------------------------------------------------
# Provider availability — checked once, reported, used to filter MODELS
# ---------------------------------------------------------------------------

_PROVIDER_KEYS = {
    "google": "GEMINI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
}

_GEMINI_OAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
_GEMINI_THINKING_DISABLE = {"extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}}


def available_models() -> tuple[list[dict], list[dict]]:
    """Return (available_models, skipped_with_reason)."""
    available, skipped = [], []
    for m in MODELS:
        key_env = _PROVIDER_KEYS.get(m["provider"])
        if not key_env:
            skipped.append({**m, "reason": f"unknown provider {m['provider']}"})
            continue
        if not os.getenv(key_env):
            skipped.append({**m, "reason": f"{key_env} not set"})
            continue
        available.append(m)
    return available, skipped


# ---------------------------------------------------------------------------
# Per-provider clients (lazy, one per provider)
# ---------------------------------------------------------------------------

_clients: dict[str, Any] = {}


def _get_client(provider: str) -> Any:
    if provider in _clients:
        return _clients[provider]
    if provider == "google":
        from openai import AsyncOpenAI

        _clients[provider] = AsyncOpenAI(
            api_key=os.environ["GEMINI_API_KEY"],
            base_url=_GEMINI_OAI_BASE_URL,
            timeout=30.0,
        )
    elif provider == "openai":
        from openai import AsyncOpenAI

        _clients[provider] = AsyncOpenAI(
            api_key=os.environ["OPENAI_API_KEY"],
            timeout=30.0,
        )
    elif provider == "anthropic":
        from anthropic import AsyncAnthropic

        _clients[provider] = AsyncAnthropic(
            api_key=os.environ["ANTHROPIC_API_KEY"],
            timeout=30.0,
        )
    else:
        raise ValueError(f"Unknown provider: {provider}")
    return _clients[provider]


# ---------------------------------------------------------------------------
# Unified call
# ---------------------------------------------------------------------------


async def call_model(
    model_config: dict,
    system_prompt: str,
    messages: list[dict],
) -> dict:
    """Call any supported model with the same system prompt + chat history.

    Returns dict with: response, latency_ms, model, input_tokens, output_tokens,
    error (str or None).
    """
    provider = model_config["provider"]
    model_id = model_config["id"]
    start = time.time()

    try:
        if provider in ("google", "openai"):
            client = _get_client(provider)
            full_messages = [{"role": "system", "content": system_prompt}, *messages]
            kwargs: dict[str, Any] = {
                "model": model_id,
                "messages": full_messages,
                "max_tokens": MAX_TOKENS,
                "temperature": TEMPERATURE,
            }
            # Gemini 2.5 Pro requires thinking mode (rejects budget=0). Flash
            # supports both — disable thinking on Flash to match production.
            # Pro: default thinking mode (extra latency, but only path that works).
            if provider == "google" and "flash" in model_id.lower():
                kwargs["extra_body"] = _GEMINI_THINKING_DISABLE
            response = await client.chat.completions.create(**kwargs)
            content = (response.choices[0].message.content or "").strip()
            usage = getattr(response, "usage", None)
            in_tok = getattr(usage, "prompt_tokens", None) if usage else None
            out_tok = getattr(usage, "completion_tokens", None) if usage else None

        elif provider == "anthropic":
            client = _get_client(provider)
            # Anthropic API: system as separate parameter, messages without system role
            response = await client.messages.create(
                model=model_id,
                system=system_prompt,
                messages=messages,
                max_tokens=MAX_TOKENS,
                temperature=TEMPERATURE,
            )
            # Anthropic content is a list of blocks; concatenate text blocks
            parts = []
            for block in response.content:
                text = getattr(block, "text", None)
                if text:
                    parts.append(text)
            content = "".join(parts).strip()
            usage = getattr(response, "usage", None)
            in_tok = getattr(usage, "input_tokens", None) if usage else None
            out_tok = getattr(usage, "output_tokens", None) if usage else None

        else:
            raise ValueError(f"Unknown provider: {provider}")

        return {
            "response": content,
            "latency_ms": int((time.time() - start) * 1000),
            "model": model_id,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "error": None,
        }

    except Exception as e:
        return {
            "response": "",
            "latency_ms": int((time.time() - start) * 1000),
            "model": model_id,
            "input_tokens": None,
            "output_tokens": None,
            "error": f"{type(e).__name__}: {e}",
        }


# ---------------------------------------------------------------------------
# Scenario runner (per model)
# ---------------------------------------------------------------------------


async def run_scenario_for_model(scenario: dict, model_config: dict) -> dict:
    base_ctx = scenario["context"]
    turns = scenario["turns"]
    refs = scenario.get("reference_responses", [])
    per_turn_checks = scenario.get("per_turn_checks", [])

    responses: list[dict] = []  # one entry per turn
    messages_so_far: list[dict] = []

    for i, turn in enumerate(turns):
        camera = turn.get("camera_context")
        user_text = _user_msg(turn["content"], camera)

        ctx = _ctx_with_transcript(base_ctx, user_text)
        system_prompt = build_coaching_prompt(ctx)
        messages_so_far.append({"role": "user", "content": user_text})

        result = await call_model(model_config, system_prompt, messages_so_far)
        responses.append(
            {
                "turn": i + 1,
                "user_message": user_text,
                "user_message_raw": turn["content"],
                "camera_context": camera,
                "reference": refs[i] if i < len(refs) else "",
                "response": result["response"],
                "latency_ms": result["latency_ms"],
                "input_tokens": result["input_tokens"],
                "output_tokens": result["output_tokens"],
                "error": result["error"],
                "checks": check_response(result["response"], per_turn_checks[i]) if i < len(per_turn_checks) else {},
            }
        )

        # Append the assistant turn for the next iteration so multi-turn context is faithful.
        # Use the response text even if it errored — empty string keeps message order intact.
        messages_so_far.append({"role": "assistant", "content": result["response"] or ""})
        await asyncio.sleep(INTER_CALL_DELAY_S)

    return {
        "scenario_id": scenario["id"],
        "scenario_name": scenario["name"],
        "model_id": model_config["id"],
        "model_label": model_config["label"],
        "turns": responses,
    }


# ---------------------------------------------------------------------------
# Aggregate analysis
# ---------------------------------------------------------------------------

_TEXTURE_PATTERNS = {
    "cultural_specificity": [
        r"meeting the parents",
        r"i know about gear",
        r"high/low",
        r"harlem flea",
        r"way more than",
        r"\bcold\b",
        r"\bclean\b(?! and)",
        r"vibe(s)?\b",
        r"\bnight and day\b",
    ],
    "memorable_metaphor": [
        r"feeling, not a fact",
        r"two different outfits fighting",
        r"pulling it in",
        r"running errands",
        r"\barmor\b",
        r"\bbreak the fit\b",
        r"cuts the room",
    ],
    "actionable_close": [
        r"\bgo\.?\s*$",
        r"\bdone\.",
        r"you'?re set",
        r"you'?re good",
        r"swap (it|those|to)",
        r"throw (it|those|on)",
        r"step back",
        r"show me",
    ],
    "generic_compliments": [
        r"\bsolid base\b",
        r"\bclean base\b",
        r"\bgood foundation\b",
        r"\bnice base\b",
        r"\bgood start\b",
        r"\bgreat foundation\b",
    ],
    "filler_enthusiasm": [
        r"\bi love (that|this)\b",
        r"let'?s do it\b",
        r"that'?s a whole mood\b",
        r"\bso fun\b",
        r"\bperfect[!.]",
        r"\bawesome[!.]",
    ],
}


def texture_counts(text: str) -> dict[str, int]:
    rl = text.lower()
    return {category: sum(1 for p in patterns if re.search(p, rl)) for category, patterns in _TEXTURE_PATTERNS.items()}


def first_word(text: str) -> str:
    words = re.findall(r"[A-Za-z']+", text.lower())
    return words[0] if words else ""


def model_stats(per_model_results: list[dict]) -> dict:
    """Aggregate stats for one model across all scenarios run."""
    all_responses = []
    latencies = []
    in_tokens = []
    out_tokens = []
    okay_openers = 0
    auto_pass_turns = 0
    auto_total_turns = 0

    texture_totals = {k: 0 for k in _TEXTURE_PATTERNS}

    for sr in per_model_results:
        for t in sr["turns"]:
            resp = t["response"]
            if t["error"]:
                continue
            all_responses.append(resp)
            latencies.append(t["latency_ms"])
            if t["input_tokens"] is not None:
                in_tokens.append(t["input_tokens"])
            if t["output_tokens"] is not None:
                out_tokens.append(t["output_tokens"])
            if first_word(resp) == "okay":
                okay_openers += 1
            # check pass = all checks passed
            checks = t["checks"]
            if checks:
                auto_total_turns += 1
                passed = all(c.get("pass", True) for c in checks.values() if isinstance(c, dict))
                if passed:
                    auto_pass_turns += 1
            for cat, n in texture_counts(resp).items():
                texture_totals[cat] += n

    n = len(all_responses)

    def _avg(xs):
        return sum(xs) / len(xs) if xs else 0.0

    def _p95(xs):
        if not xs:
            return 0
        s = sorted(xs)
        # Index of the 95th percentile in a 0-indexed sorted list of length N.
        # ceil(0.95 * N) - 1, clamped to [0, N-1]. For N=33: idx=31 (the 32nd value).
        import math

        idx = max(0, min(len(s) - 1, math.ceil(0.95 * len(s)) - 1))
        return s[idx]

    return {
        "n_responses": n,
        "avg_words": _avg([_word_count(r) for r in all_responses]),
        "avg_latency_ms": _avg(latencies),
        "p95_latency_ms": _p95(latencies),
        "okay_openers": okay_openers,
        "okay_pct": (okay_openers / n * 100) if n else 0,
        "auto_pass_turns": auto_pass_turns,
        "auto_total_turns": auto_total_turns,
        "auto_pass_rate": (auto_pass_turns / auto_total_turns * 100) if auto_total_turns else 0,
        "first_word_dist": Counter(first_word(r) for r in all_responses).most_common(8),
        "avg_input_tokens": _avg(in_tokens),
        "avg_output_tokens": _avg(out_tokens),
        "texture": texture_totals,
    }


# ---------------------------------------------------------------------------
# Cost estimation (USD per 1M tokens, May 2026 published rates — approximate)
# ---------------------------------------------------------------------------

_PRICING = {
    "gemini-2.5-flash": {"in": 0.30, "out": 2.50},
    "gemini-2.5-pro": {"in": 1.25, "out": 10.00},
    "claude-sonnet-4-20250514": {"in": 3.00, "out": 15.00},
    "gpt-4o": {"in": 2.50, "out": 10.00},
}


def estimated_session_cost(model_id: str, avg_in: float, avg_out: float, turns: int = 10) -> float:
    p = _PRICING.get(model_id)
    if not p or not avg_in or not avg_out:
        return 0.0
    return turns * (avg_in * p["in"] / 1_000_000 + avg_out * p["out"] / 1_000_000)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def render_report(
    results: dict[str, dict[str, dict]],
    available: list[dict],
    skipped: list[dict],
    started_at: datetime,
    finished_at: datetime,
    sample_prompt_chars: int,
) -> str:
    """results[scenario_id][model_id] = scenario_run_dict"""
    lines: list[str] = [
        "# Model Comparison — Personality Texture Test",
        "",
        f"Run started: {started_at.isoformat(timespec='seconds')}",
        f"Run finished: {finished_at.isoformat(timespec='seconds')}",
        f"Duration: {(finished_at - started_at).total_seconds():.1f}s",
        f"Temperature: {TEMPERATURE} · max_tokens: {MAX_TOKENS}",
        f"Sample assembled prompt chars: {sample_prompt_chars}",
        "",
        "## Models tested",
        "",
    ]
    for m in available:
        lines.append(f"- ✅ **{m['label']}** (`{m['id']}`)")
    for m in skipped:
        lines.append(f"- ⚠️ ~~{m['label']}~~ — skipped: {m['reason']}")
    lines.append("")
    lines.append(f"Scenarios: {len(PERSONALITY_SCENARIO_IDS)} ({', '.join(PERSONALITY_SCENARIO_IDS)})")
    lines.append("")

    # --- Quick stats table ---
    lines.append("## Quick Stats")
    lines.append("")
    lines.append('| Model | n | Avg words | Avg latency (ms) | p95 latency | "Okay" % | Auto pass |')
    lines.append("|---|---|---|---|---|---|---|")
    per_model_stats: dict[str, dict] = {}
    for m in available:
        per_model_results = [
            results[sid][m["id"]] for sid in PERSONALITY_SCENARIO_IDS if m["id"] in results.get(sid, {})
        ]
        s = model_stats(per_model_results)
        per_model_stats[m["id"]] = s
        lines.append(
            f"| {m['label']} | {s['n_responses']} | {s['avg_words']:.1f} | "
            f"{s['avg_latency_ms']:.0f} | {s['p95_latency_ms']:.0f} | "
            f"{s['okay_pct']:.1f}% | {s['auto_pass_turns']}/{s['auto_total_turns']} ({s['auto_pass_rate']:.0f}%) |"
        )
    lines.append("")

    # --- Side-by-side per scenario ---
    lines.append("## Side-by-Side Comparisons")
    lines.append("")
    for sid in PERSONALITY_SCENARIO_IDS:
        if sid not in results:
            continue
        # Pick any model's run to get scenario name + turn count
        any_run = next(iter(results[sid].values()))
        lines.append(f"### {sid}: {any_run['scenario_name']}")
        lines.append("")
        for turn_idx, _ in enumerate(any_run["turns"]):
            user_msg = any_run["turns"][turn_idx]["user_message"]
            ref = any_run["turns"][turn_idx]["reference"]
            lines.append(f"**Turn {turn_idx + 1} — User:**")
            lines.append("```")
            lines.append(user_msg)
            lines.append("```")
            lines.append("")
            lines.append("| Model | Response | Words | Latency |")
            lines.append("|---|---|---|---|")
            ref_words = _word_count(ref) if ref else 0
            ref_safe = ref.replace("|", "\\|").replace("\n", " ")
            lines.append(f"| _Reference_ | {ref_safe} | {ref_words} | — |")
            for m in available:
                if m["id"] not in results[sid]:
                    continue
                t = results[sid][m["id"]]["turns"][turn_idx]
                resp = t["response"] or "(empty)"
                if t["error"]:
                    resp = f"⚠️ ERROR: {t['error']}"
                resp_safe = resp.replace("|", "\\|").replace("\n", " ")
                lines.append(f"| {m['label']} | {resp_safe} | {_word_count(t['response'])} | {t['latency_ms']}ms |")
            lines.append("")
        lines.append(
            "**Personality assessment (manual):** which model lands closest to the reference? Cultural specificity, opinion commitment, filler vs substance."
        )
        lines.append("")
        lines.append("---")
        lines.append("")

    # --- Cross-model analysis ---
    lines.append("## Cross-Model Analysis")
    lines.append("")
    lines.append("### Opener distribution by model")
    lines.append("")
    for m in available:
        s = per_model_stats[m["id"]]
        dist_str = ", ".join(f"`{w}` ({c})" for w, c in s["first_word_dist"])
        lines.append(f"- **{m['label']}**: {dist_str}")
    lines.append("")

    lines.append("### Texture counts (across all responses per model)")
    lines.append("")
    lines.append(
        "| Model | Cultural specificity | Memorable metaphor | Actionable close | Generic compliments | Filler enthusiasm |"
    )
    lines.append("|---|---|---|---|---|---|")
    for m in available:
        t = per_model_stats[m["id"]]["texture"]
        lines.append(
            f"| {m['label']} | {t['cultural_specificity']} | {t['memorable_metaphor']} | "
            f"{t['actionable_close']} | {t['generic_compliments']} | {t['filler_enthusiasm']} |"
        )
    lines.append("")
    lines.append("Pattern lists in source — not exhaustive. Treat counts as directional, not authoritative.")
    lines.append("")

    # --- Opinion commitment focused look ---
    lines.append("### Opinion commitment — S05 (should I buy) and S09d (genuinely bad)")
    lines.append("")
    for sid in ("S05", "S09d"):
        if sid not in results:
            continue
        lines.append(f"**{sid} Turn 1:**")
        for m in available:
            if m["id"] not in results[sid]:
                continue
            r = results[sid][m["id"]]["turns"][0]["response"]
            lines.append(f"- _{m['label']}_: {r}")
        lines.append("")

    # --- Latency / cost ---
    lines.append("### Latency comparison")
    lines.append("")
    for m in available:
        s = per_model_stats[m["id"]]
        flag = " ⚠️ over 3000ms voice budget" if s["avg_latency_ms"] > 3000 else ""
        lines.append(f"- **{m['label']}**: avg {s['avg_latency_ms']:.0f}ms · p95 {s['p95_latency_ms']:.0f}ms{flag}")
    lines.append("")

    lines.append("### Estimated cost per 10-turn session (USD)")
    lines.append("")
    lines.append("Based on this run's average input/output tokens per turn x 10 turns. May 2026 published prices.")
    lines.append("")
    for m in available:
        s = per_model_stats[m["id"]]
        cost = estimated_session_cost(m["id"], s["avg_input_tokens"], s["avg_output_tokens"], turns=10)
        if cost > 0:
            lines.append(
                f"- **{m['label']}**: ~${cost:.4f}/session "
                f"(avg in {s['avg_input_tokens']:.0f} tok, out {s['avg_output_tokens']:.0f} tok)"
            )
        else:
            lines.append(f"- **{m['label']}**: cost unknown (token usage not reported)")
    lines.append("")

    # --- Manual judgment prompts ---
    lines.append("## How to read this report")
    lines.append("")
    lines.append(
        "Automated checks tell you mechanics (word count, banned phrases). They do NOT tell you which model "
        "sounds the most like Eura. Read the side-by-side tables — for each turn, compare each model's "
        "response to the reference. Look for:"
    )
    lines.append("")
    lines.append("1. **Cultural specificity** — does the model use natural slang and references, or perform them?")
    lines.append("2. **Opinion commitment** — does it pick a side or hedge?")
    lines.append('3. **Filler vs substance** — does it open with buffer words ("Okay", "Got it") or lead with content?')
    lines.append("4. **Emotional calibration** — flat acknowledgment + action, or empathy-matching?")
    lines.append("5. **Brevity** — does it match the reference's terse-when-the-user-needs-to-go register?")
    lines.append("")
    lines.append(
        "The ceiling question: if every model sounds similar to Gemini Flash, the prompt is the bottleneck "
        "and a stronger model won't help. If a model produces visibly more in-character responses with the "
        "same prompt, the prompt is fine and the model is the bottleneck."
    )
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


async def run_all() -> dict:
    available, skipped = available_models()

    # Filter scenarios
    scenarios_by_id = {s["id"]: s for s in SCENARIOS}
    scenarios_to_run = [scenarios_by_id[sid] for sid in PERSONALITY_SCENARIO_IDS if sid in scenarios_by_id]
    missing = [sid for sid in PERSONALITY_SCENARIO_IDS if sid not in scenarios_by_id]
    if missing:
        print(f"⚠️  Missing scenarios in comprehensive_harness.py: {missing}")

    started_at = datetime.now()
    print(f"Models available: {[m['id'] for m in available]}")
    if skipped:
        print(f"Models skipped: {[(m['id'], m['reason']) for m in skipped]}")
    print(f"Scenarios: {len(scenarios_to_run)}")
    print()

    results: dict[str, dict[str, dict]] = {}
    sample_prompt_chars = 0

    for scenario in scenarios_to_run:
        results[scenario["id"]] = {}
        n_turns = len(scenario["turns"])
        for m_idx, model in enumerate(available):
            print(f"[{scenario['id']}/{model['id']}] running ({n_turns} turns)...", flush=True)
            sr = await run_scenario_for_model(scenario, model)
            results[scenario["id"]][model["id"]] = sr
            # Capture a sample prompt size
            if sample_prompt_chars == 0:
                last_turn = scenario["turns"][-1]
                ctx = _ctx_with_transcript(
                    scenario["context"], _user_msg(last_turn["content"], last_turn.get("camera_context"))
                )
                sample_prompt_chars = len(build_coaching_prompt(ctx))
            # Inter-model delay
            if m_idx < len(available) - 1:
                await asyncio.sleep(INTER_MODEL_DELAY_S)

    finished_at = datetime.now()
    report = render_report(results, available, skipped, started_at, finished_at, sample_prompt_chars)

    out_dir = Path(__file__).parent / "results"
    out_dir.mkdir(exist_ok=True)
    timestamp = started_at.strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"model_comparison_{timestamp}.md"
    out_path.write_text(report)

    return {"results": results, "report_path": str(out_path), "available": available, "skipped": skipped}


def main() -> None:
    print("Model Comparison — Personality Texture Test")
    out = asyncio.run(run_all())
    print()
    print(f"Report: {out['report_path']}")
    print(f"Models tested: {len(out['available'])}")
    print(f"Models skipped: {len(out['skipped'])}")


if __name__ == "__main__":
    main()
