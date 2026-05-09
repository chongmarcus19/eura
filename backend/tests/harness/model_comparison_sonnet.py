"""
Model Comparison — Claude Sonnet 4.5 single-model runner.

Same scenarios, same prompt, same checks, same report format as
`model_comparison.py` and `model_comparison_flagship.py`. Just runs
Sonnet 4.5 alone so it can be read alongside the other reports.

    cd backend && python -m tests.harness.model_comparison_sonnet

Output: backend/tests/harness/results/model_comparison_sonnet_<timestamp>.md
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[2]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from prompts.eura_coaching_system import build_coaching_prompt  # noqa: E402
from tests.harness import model_comparison as base  # noqa: E402
from tests.harness.comprehensive_harness import SCENARIOS  # noqa: E402

# Sonnet 4.5 pricing per 1M tokens, May 2026 published rates
base._PRICING.update(
    {
        "claude-sonnet-4-5-20250929": {"in": 3.00, "out": 15.00},
    }
)

SONNET_MODELS = [
    {
        "id": "claude-sonnet-4-5-20250929",
        "provider": "anthropic",
        "label": "Claude Sonnet 4.5",
    },
]


def _sonnet_available() -> tuple[list[dict], list[dict]]:
    import os

    available, skipped = [], []
    for m in SONNET_MODELS:
        key_env = base._PROVIDER_KEYS.get(m["provider"])
        if not os.getenv(key_env or ""):
            skipped.append({**m, "reason": f"{key_env} not set"})
        else:
            available.append(m)
    return available, skipped


async def run_all() -> dict:
    available, skipped = _sonnet_available()
    scenarios_by_id = {s["id"]: s for s in SCENARIOS}
    scenarios_to_run = [scenarios_by_id[sid] for sid in base.PERSONALITY_SCENARIO_IDS if sid in scenarios_by_id]

    started_at = datetime.now()
    print(f"Sonnet models: {[m['id'] for m in available]}")
    if skipped:
        print(f"Skipped: {[(m['id'], m['reason']) for m in skipped]}")
    print(f"Scenarios: {len(scenarios_to_run)}")
    print()

    results: dict = {}
    sample_prompt_chars = 0

    for scenario in scenarios_to_run:
        results[scenario["id"]] = {}
        n_turns = len(scenario["turns"])
        for model in available:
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

    finished_at = datetime.now()
    body = base.render_report(results, available, skipped, started_at, finished_at, sample_prompt_chars)

    note = (
        "\n> **Sonnet 4.5 single-model run.** Read alongside the matching "
        "`model_comparison_*.md` (Flash/Pro/GPT-4o) and "
        "`model_comparison_flagship_*.md` (Opus 4.5/GPT-4.1) reports for the full "
        "five-model picture.\n"
    )
    lines = body.split("\n")
    spliced = [lines[0], note, *lines[1:]]
    report = "\n".join(spliced)

    out_dir = Path(__file__).parent / "results"
    out_dir.mkdir(exist_ok=True)
    timestamp = started_at.strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"model_comparison_sonnet_{timestamp}.md"
    out_path.write_text(report)

    return {"results": results, "report_path": str(out_path)}


def main() -> None:
    print("Model Comparison — Claude Sonnet 4.5")
    out = asyncio.run(run_all())
    print()
    print(f"Report: {out['report_path']}")


if __name__ == "__main__":
    main()
