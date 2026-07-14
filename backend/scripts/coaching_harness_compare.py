#!/usr/bin/env python3
"""
Coaching harness — 3-model comparison.

Runs the same 8 scenarios / 20 turns through:
  - gpt-4o-mini    (OpenAI)
  - mistral-small  (Mistral AI, via OpenAI-compat)
  - gemini-2.5-flash (Google, via OpenAI-compat endpoint)

Writes one markdown report per model, plus a side-by-side summary with
mechanical rubric scores (word count, question count, banned-phrase hits).

Usage:
  cd backend && python3 scripts/coaching_harness_compare.py
  cd backend && python3 scripts/coaching_harness_compare.py --models gpt-4o-mini,mistral-small
"""

from __future__ import annotations

import argparse
import asyncio
import io
import logging
import os
import re
import sys
import time
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

_backend_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_root))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(_backend_root / ".env")

from openai import AsyncOpenAI  # noqa: E402

from controller.mira_controller import MiraController  # noqa: E402
from scripts.coaching_harness import SCENARIOS, run_scenario  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(message)s")
logging.getLogger("controller").setLevel(logging.WARNING)

DEFAULT_USER_ID = "53aecb24-7674-4459-9901-82e2e87841e5"

# Each entry: key -> (display_name, provider, api_model, base_url|None, api_key_env)
MODEL_CONFIGS = {
    "gpt-4o-mini": (
        "GPT-4o-mini",
        "openai",
        "gpt-4o-mini",
        None,
        "OPENAI_API_KEY",
    ),
    "mistral-small": (
        "Mistral Small",
        "mistral",
        "mistral-small-latest",
        "https://api.mistral.ai/v1",
        "MISTRAL_API_KEY",
    ),
    "gemini-flash": (
        "Gemini 2.5 Flash",
        "google",
        "gemini-2.5-flash",
        "https://generativelanguage.googleapis.com/v1beta/openai/",
        "GEMINI_API_KEY",
    ),
}


def _patch_controller_for_model(controller: MiraController, model_key: str) -> None:
    """Swap controller.llm_client to route through the requested provider/model.

    Mutates the existing OpenAIClient instance rather than replacing it so any
    other attributes or references keep working. Sets _async_client directly —
    the `async_client` property only builds a default one when _async_client
    is None, so this short-circuits the lazy init.

    Gemini 2.5 Flash burns a big chunk of max_tokens on internal thinking, so
    we also bump the client's default max_tokens via a monkey-patch on
    analyze_with_text_async.
    """
    _, _, api_model, base_url, api_key_env = MODEL_CONFIGS[model_key]
    api_key = os.getenv(api_key_env)
    if not api_key:
        raise RuntimeError(f"{api_key_env} not set for model {model_key}")

    kwargs = {"api_key": api_key, "timeout": 30.0}
    if base_url:
        kwargs["base_url"] = base_url

    client = AsyncOpenAI(**kwargs)
    controller.llm_client._async_client = client
    controller.llm_client.api_key = api_key
    controller.llm_client.model = api_model

    if model_key == "gemini-flash":
        # Disable Gemini's internal "thinking" so max_tokens maps 1:1 to visible
        # output. Without this, Flash spends 200-500 tokens reasoning before
        # emitting the first visible token — both latency tax and cost tax.
        # Done at the chat.completions.create level since
        # OpenAIClient.analyze_with_text_async doesn't accept extra_body.
        original_create = client.chat.completions.create

        async def _create_no_thinking(**kw):
            existing = kw.get("extra_body") or {}
            existing.setdefault("extra_body", {})
            existing["extra_body"].setdefault("google", {})["thinking_config"] = {"thinking_budget": 0}
            kw["extra_body"] = existing
            return await original_create(**kw)

        client.chat.completions.create = _create_no_thinking
        # Thinking disabled → max_tokens maps 1:1 to output, no multiplier needed.


# ---------------------------------------------------------------------------
# Mechanical rubric — no LLM judge, just pattern counts
# ---------------------------------------------------------------------------

_BANNED_PHRASES = [
    r"it'?s totally normal",
    r"it'?s completely understandable",
    r"many people feel",
    r"that'?s a valid feeling",
    r"as an ai",
    r"great question",
    r"certainly!",
]
_BANNED_RE = re.compile("|".join(_BANNED_PHRASES), re.IGNORECASE)

# "A or B" / "X vs Y" / "you could ... or ..." patterns
_LISTING_RE = re.compile(
    r"\b(?:or(?:\s+(?:you\s+could|maybe|try|go\s+with))?\s|,\s*or\s|if.+(?:,|\.)\s*if\s|either\s.+\sor\s)",
    re.IGNORECASE,
)

_EMOJI_RE = re.compile(
    "["
    "\U0001f600-\U0001f64f"  # emoticons
    "\U0001f300-\U0001f5ff"
    "\U0001f680-\U0001f6ff"
    "\U0001f1e0-\U0001f1ff"
    "\U00002700-\U000027bf"
    "\U0001f900-\U0001f9ff"
    "]+",
    flags=re.UNICODE,
)


def _score_response(text: str) -> dict:
    words = [w for w in re.split(r"\s+", text.strip()) if w]
    questions = text.count("?")
    return {
        "word_count": len(words),
        "questions": questions,
        "banned_hits": len(_BANNED_RE.findall(text)),
        "listing_hits": len(_LISTING_RE.findall(text)),
        "emoji_hits": len(_EMOJI_RE.findall(text)),
    }


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


async def _run_scenario_capturing(
    name: str, scenario: dict, user_id: str, camera: bool, model_key: str
) -> tuple[str, list[dict]]:
    """Run one scenario for one model, capture stdout + collect per-turn responses."""
    # Re-enter the canonical run_scenario for behavior parity — we just need to
    # interpose `_patch_controller_for_model` at the right moment. The shared
    # runner constructs its own MiraController inside, so we pre-empt with a
    # thin copy that mirrors that path but allows patching.
    controller = MiraController(user_id=user_id, modality="voice")
    controller.init_fsm()
    controller.set_camera(camera)
    _patch_controller_for_model(controller, model_key)

    buf = io.StringIO()
    turn_records: list[dict] = []
    header = f"Scenario: {name}  [camera={'on (Camera Mode)' if camera else 'off (Voice Mode)'}]"
    buf.write(f"\n{'=' * 72}\n{header}\n{scenario['description']}\n{'=' * 72}\n")

    for i, user_text in enumerate(scenario["turns"], 1):
        buf.write(f"\n— Turn {i} —\nUSER:  {user_text}\n")
        state_before = controller.get_fsm_state()
        t0 = time.monotonic()
        try:
            result = await controller.process_user_request(user_text, return_full_result=True)
        except Exception as e:
            elapsed = (time.monotonic() - t0) * 1000
            buf.write(f"ERROR: {type(e).__name__}: {e}\n")
            turn_records.append(
                {
                    "scenario": name,
                    "turn": i,
                    "user": user_text,
                    "eura": f"[ERROR: {e}]",
                    "elapsed_ms": elapsed,
                    "error": True,
                }
            )
            continue
        elapsed = (time.monotonic() - t0) * 1000
        state_after = controller.get_fsm_state()
        resp = result.get("response") if isinstance(result, dict) else result
        transition = f"{state_before} → {state_after}" if state_before != state_after else state_before
        buf.write(f"EURA:  {resp}\n  [fsm: {transition}  |  {elapsed:.0f}ms]\n")

        turn_records.append(
            {
                "scenario": name,
                "turn": i,
                "user": user_text,
                "eura": resp,
                "elapsed_ms": elapsed,
                "error": False,
                "fsm": transition,
            }
        )

    return buf.getvalue(), turn_records


async def run_one_model(model_key: str, user_id: str, camera: bool) -> dict:
    display, _, api_model, base_url, _ = MODEL_CONFIGS[model_key]
    print(f"\n{'=' * 72}\n▶ Running: {display} ({api_model})\n{'=' * 72}")
    all_records: list[dict] = []
    captured_sections: list[str] = []
    overall_start = time.monotonic()

    for name, scenario in SCENARIOS.items():
        section, records = await _run_scenario_capturing(name, scenario, user_id, camera, model_key)
        captured_sections.append(section)
        all_records.extend(records)
        # Also print to terminal so user can watch live
        sys.stdout.write(section)
        sys.stdout.flush()

    total_ms = (time.monotonic() - overall_start) * 1000
    return {
        "model_key": model_key,
        "display_name": display,
        "api_model": api_model,
        "base_url": base_url,
        "total_ms": total_ms,
        "turns": all_records,
        "report_body": "\n".join(captured_sections),
    }


def _write_model_report(result: dict, reports_dir: Path, camera: bool, user_id: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = reports_dir / f"{result['model_key']}.md"
    header = (
        f"# Coaching Harness — {result['display_name']}\n\n"
        f"- Timestamp: {datetime.now().isoformat(timespec='seconds')}\n"
        f"- User ID: `{user_id}`\n"
        f"- Camera: {'on (Camera Mode)' if camera else 'off (Voice Mode)'}\n"
        f"- Model: `{result['api_model']}` via `{result['base_url'] or 'openai-default'}`\n"
        f"- Total wall time: {result['total_ms']:.0f}ms\n\n"
        f"```\n"
    )
    path.write_text(header + result["report_body"] + "\n```\n")
    return path


def _write_summary(results: list[dict], reports_dir: Path) -> Path:
    """Side-by-side comparison with per-turn mechanical scores."""
    path = reports_dir / "summary.md"
    out: list[str] = []
    out.append("# Coaching Model Comparison\n")
    out.append(f"Run: {datetime.now().isoformat(timespec='seconds')}\n\n")
    out.append("Models compared: " + ", ".join(f"**{r['display_name']}**" for r in results) + "\n\n")

    # Aggregate totals per model
    out.append("## Aggregate mechanical scores\n\n")
    out.append(
        "| Model | Turns | Avg words/turn | Total questions | Banned-phrase hits | Listing hits | Emoji hits | Avg ms/turn |\n"
    )
    out.append("|---|---|---|---|---|---|---|---|\n")
    for r in results:
        turns = [t for t in r["turns"] if not t.get("error")]
        if not turns:
            continue
        agg = {"word_count": 0, "questions": 0, "banned_hits": 0, "listing_hits": 0, "emoji_hits": 0}
        total_ms = 0
        for t in turns:
            s = _score_response(t["eura"])
            for k in agg:
                agg[k] += s[k]
            total_ms += t["elapsed_ms"]
        n = len(turns)
        out.append(
            f"| {r['display_name']} | {n} | {agg['word_count'] / n:.1f} | {agg['questions']} | "
            f"{agg['banned_hits']} | {agg['listing_hits']} | {agg['emoji_hits']} | {total_ms / n:.0f} |\n"
        )
    out.append("\n")

    # Per-turn side-by-side
    # Group by (scenario, turn) index across all models
    turn_keys = []
    seen = set()
    for r in results:
        for t in r["turns"]:
            k = (t["scenario"], t["turn"], t["user"])
            if k not in seen:
                seen.add(k)
                turn_keys.append(k)

    current_scenario = None
    for scenario, turn_no, user_text in turn_keys:
        if scenario != current_scenario:
            out.append(f"\n## Scenario: `{scenario}`\n\n")
            current_scenario = scenario
        out.append(f'### Turn {turn_no} — USER: "{user_text}"\n\n')
        out.append("| Model | Response | Words | Questions | Banned | Listing | Time |\n")
        out.append("|---|---|---|---|---|---|---|\n")
        for r in results:
            match = next(
                (t for t in r["turns"] if t["scenario"] == scenario and t["turn"] == turn_no),
                None,
            )
            if not match:
                out.append(f"| {r['display_name']} | *(no data)* | | | | | |\n")
                continue
            resp = match["eura"].replace("|", "\\|").replace("\n", " ")
            if len(resp) > 400:
                resp = resp[:400] + "…"
            s = _score_response(match["eura"])
            out.append(
                f"| {r['display_name']} | {resp} | {s['word_count']} | {s['questions']} | "
                f"{s['banned_hits']} | {s['listing_hits']} | {match['elapsed_ms']:.0f}ms |\n"
            )
        out.append("\n")

    path.write_text("".join(out))
    return path


async def main() -> int:
    parser = argparse.ArgumentParser(description="Compare coaching across 3 models.")
    parser.add_argument("--user-id", default=DEFAULT_USER_ID)
    parser.add_argument(
        "--models",
        default="gpt-4o-mini,mistral-small,gemini-flash",
        help="Comma-separated model keys. Valid: " + ", ".join(MODEL_CONFIGS),
    )
    parser.add_argument("--camera", action="store_true", help="Run in Camera Mode")
    args = parser.parse_args()

    model_keys = [m.strip() for m in args.models.split(",") if m.strip()]
    for m in model_keys:
        if m not in MODEL_CONFIGS:
            print(f"Unknown model '{m}'. Valid: {list(MODEL_CONFIGS)}")
            return 1

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports_dir = _backend_root / "reports" / "coaching" / f"compare_{stamp}"
    reports_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for m in model_keys:
        try:
            result = await run_one_model(m, args.user_id, args.camera)
            report_path = _write_model_report(result, reports_dir, args.camera, args.user_id)
            print(f"\n📝 {result['display_name']} → {report_path}")
            results.append(result)
        except Exception as e:
            print(f"\n❌ {m} failed: {type(e).__name__}: {e}")
            import traceback

            traceback.print_exc()

    if len(results) >= 2:
        summary_path = _write_summary(results, reports_dir)
        print(f"\n📊 Side-by-side comparison → {summary_path}")

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
