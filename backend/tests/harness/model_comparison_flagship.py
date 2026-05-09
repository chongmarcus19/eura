"""
Model Comparison — Flagship supplement.

Same scenarios, same prompt, same checks, same report format as
`model_comparison.py` — just substitutes the flagship models
(Claude Opus 4.5, GPT-4.1) for the cheaper tier (Flash, Pro, GPT-4o).

Read the resulting report alongside the matching `model_comparison_*.md`
report from the original run.

    cd backend && python -m tests.harness.model_comparison_flagship

Output: backend/tests/harness/results/model_comparison_flagship_<timestamp>.md
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[2]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

# Reuse all infrastructure from the original comparison script
from prompts.eura_coaching_system import build_coaching_prompt  # noqa: E402
from tests.harness import model_comparison as base  # noqa: E402
from tests.harness.comprehensive_harness import SCENARIOS  # noqa: E402

# Extend base pricing with flagship rates (USD per 1M tokens, May 2026 published)
base._PRICING.update(
    {
        "claude-opus-4-5": {"in": 15.00, "out": 75.00},
        "gpt-4.1-2025-04-14": {"in": 2.00, "out": 8.00},
    }
)

# ---------------------------------------------------------------------------
# Override: flagship models
# ---------------------------------------------------------------------------
# `claude-opus-4-20250514` returns 404 on this account; `claude-opus-4-5` is
# the latest Opus 4.5 generation and is the available flagship.

FLAGSHIP_MODELS = [
    {
        "id": "claude-opus-4-5",
        "provider": "anthropic",
        "label": "Claude Opus 4.5",
    },
    {
        "id": "gpt-4.1-2025-04-14",
        "provider": "openai",
        "label": "GPT-4.1",
    },
]

# Companion report — point readers at the original
COMPANION_REPORT_PATTERN = "model_comparison_*.md"


def _flagship_available_models() -> tuple[list[dict], list[dict]]:
    """Same as base.available_models() but using FLAGSHIP_MODELS."""
    import os

    available, skipped = [], []
    for m in FLAGSHIP_MODELS:
        key_env = base._PROVIDER_KEYS.get(m["provider"])
        if not key_env:
            skipped.append({**m, "reason": f"unknown provider {m['provider']}"})
            continue
        if not os.getenv(key_env):
            skipped.append({**m, "reason": f"{key_env} not set"})
            continue
        available.append(m)
    return available, skipped


def _find_companion_report() -> Path | None:
    """Find the most recent original-run report to point at in this report."""
    results_dir = Path(__file__).parent / "results"
    if not results_dir.exists():
        return None
    candidates = sorted(
        [p for p in results_dir.glob("model_comparison_*.md") if not p.name.startswith("model_comparison_flagship")],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


async def run_all() -> dict:
    available, skipped = _flagship_available_models()
    scenarios_by_id = {s["id"]: s for s in SCENARIOS}
    scenarios_to_run = [scenarios_by_id[sid] for sid in base.PERSONALITY_SCENARIO_IDS if sid in scenarios_by_id]

    started_at = datetime.now()
    print(f"Flagship models available: {[m['id'] for m in available]}")
    if skipped:
        print(f"Flagship models skipped: {[(m['id'], m['reason']) for m in skipped]}")
    print(f"Scenarios: {len(scenarios_to_run)}")
    print()

    results: dict = {}
    sample_prompt_chars = 0

    for scenario in scenarios_to_run:
        results[scenario["id"]] = {}
        n_turns = len(scenario["turns"])
        for m_idx, model in enumerate(available):
            print(f"[{scenario['id']}/{model['id']}] running ({n_turns} turns)...", flush=True)
            sr = await base.run_scenario_for_model(scenario, model)
            results[scenario["id"]][model["id"]] = sr
            if sample_prompt_chars == 0:
                last_turn = scenario["turns"][-1]
                ctx = base._ctx_with_transcript(
                    scenario["context"],
                    base._user_msg(last_turn["content"], last_turn.get("camera_context")),
                )
                sample_prompt_chars = len(build_coaching_prompt(ctx))
            if m_idx < len(available) - 1:
                await asyncio.sleep(base.INTER_MODEL_DELAY_S)

    finished_at = datetime.now()

    # Use base.render_report unchanged so format matches the companion report,
    # then prepend a supplement banner.
    body = base.render_report(results, available, skipped, started_at, finished_at, sample_prompt_chars)

    companion = _find_companion_report()
    companion_note = (
        f"\n> **This is the flagship supplement.** Read alongside "
        f"[{companion.name}]({companion.name}) for the full picture.\n"
        f"> - This report: {', '.join(m['label'] for m in available)}\n"
        f"> - Companion report: Gemini 2.5 Flash, Gemini 2.5 Pro, GPT-4o\n"
        if companion
        else "\n> **This is the flagship supplement.** Companion report not found in results/.\n"
    )

    # Splice the note in after the title line
    lines = body.split("\n")
    # Title is line 0 ("# Model Comparison — ..."), insert note right after
    spliced = [lines[0], companion_note, *lines[1:]]
    report = "\n".join(spliced)

    out_dir = Path(__file__).parent / "results"
    out_dir.mkdir(exist_ok=True)
    timestamp = started_at.strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"model_comparison_flagship_{timestamp}.md"
    out_path.write_text(report)

    return {"results": results, "report_path": str(out_path), "available": available, "skipped": skipped}


def main() -> None:
    print("Model Comparison — Flagship supplement")
    out = asyncio.run(run_all())
    print()
    print(f"Report: {out['report_path']}")
    print(f"Models tested: {len(out['available'])}")
    print(f"Models skipped: {len(out['skipped'])}")


if __name__ == "__main__":
    main()
