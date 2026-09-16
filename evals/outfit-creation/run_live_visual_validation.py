"""Live create-outfit and visual-retrieval validation through eura_mcp.

Run from backend with the repository Python environment. The harness preserves
the production-write guard and uses only test-prefixed identities.
"""

from __future__ import annotations

import asyncio
import argparse
import json
import logging
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Make the documented ``cd backend && python ../evals/...`` invocation work.
_BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(_BACKEND))

import utils.config as cfg
from eura_mcp.server import send_message
from services.look_board.promote import promote
from services.mart.reference_card import resolve_reference_cards


@dataclass(frozen=True)
class Scenario:
    slug: str
    turns: tuple[str, ...]


SCENARIOS = (
    Scenario(
        "first_date",
        (
            "Build me a smart, relaxed outfit for a first date.",
            "Somewhere nicer—an upscale dinner.",
        ),
    ),
    Scenario(
        "rugged_dinner",
        (
            "Build me one outfit for dinner around burgundy pants. Keep it rugged, muted, and not flashy.",
        ),
    ),
    Scenario(
        "baggy_bold",
        (
            "Put together one going-out outfit that feels baggy and bold without looking try-hard.",
        ),
    ),
    Scenario(
        "business_casual", ("Create one polished business-casual dinner outfit.",)
    ),
    Scenario(
        "warm_date", ("Create one smart-casual outfit for a warm-weather coffee date.",)
    ),
    Scenario(
        "cold_rain",
        (
            "Build one outfit for a cold, rainy evening dinner, including practical outerwear.",
        ),
    ),
    Scenario(
        "monochrome",
        ("Create one minimal monochrome outfit for an art gallery opening.",),
    ),
    Scenario(
        "accessory",
        (
            "Create one considered dinner outfit and finish it with one subtle accessory.",
        ),
    ),
    Scenario(
        "refinement",
        (
            "Create one confident going-out outfit for drinks at a cocktail bar.",
            "Make it more understated and swap the shoes.",
        ),
    ),
)


async def _arm(
    response: str, user_text: str, *, batch: bool, catalog: bool, turn_id: str
) -> dict[str, Any]:
    cfg.EURA_VISUAL_CARDS_ENABLED = True
    cfg.EURA_OUTFIT_BATCH_RETRIEVAL_ENABLED = batch
    cfg.EURA_OUTFIT_CATALOG_FILL_ENABLED = catalog
    started = time.monotonic()
    cards = await resolve_reference_cards(
        response,
        user_text,
        gender="men",
        recent_card_images=[],
        owned_items=(),
        visual_mode="outfit",
    )
    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    board = promote(
        cards,
        response,
        {
            "turn_id": turn_id,
            "title": "Live validation",
            "presentation_scope": "men",
            "presentation_source": "launch_default",
        },
    )
    return {"cards": cards, "board": board, "visual_ms": elapsed_ms}


def _selected_scenarios() -> tuple[Scenario, ...]:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--scenario",
        action="append",
        choices=[scenario.slug for scenario in SCENARIOS],
        help="Run only this scenario; repeat to select multiple scenarios.",
    )
    selected = set(parser.parse_args().scenario or ())
    return tuple(s for s in SCENARIOS if not selected or s.slug in selected)


async def main() -> None:
    logging.getLogger().setLevel(logging.ERROR)
    results = []
    run_stamp = int(time.time())
    scenarios = _selected_scenarios()
    for sequence, scenario in enumerate(scenarios, start=1):
        # A fresh test identity prevents recent-card suppression, active-look
        # state, and prior conversation history from contaminating reruns.
        user_id = f"test_outfit_sol_visual_{scenario.slug}_{run_stamp}"
        turns = []
        final = None
        for text in scenario.turns:
            final = await send_message(
                user_id=user_id,
                text=text,
                modality="voice",
                cards="off",
            )
            turns.append(
                {
                    "user": text,
                    "response": final.get("response"),
                    "intent": final.get("intent"),
                    "latency_ms": final.get("latency_ms"),
                    "controller_error": final.get("controller_error"),
                }
            )
        assert final is not None
        response = str(final.get("response") or "")
        user_text = scenario.turns[-1]
        arms = {
            "legacy": await _arm(
                response,
                user_text,
                batch=False,
                catalog=False,
                turn_id=f"{scenario.slug}:legacy",
            ),
            "batch_local": await _arm(
                response,
                user_text,
                batch=True,
                catalog=False,
                turn_id=f"{scenario.slug}:local",
            ),
            "batch_catalog": await _arm(
                response,
                user_text,
                batch=True,
                catalog=True,
                turn_id=f"{scenario.slug}:catalog",
            ),
        }
        results.append({"scenario": scenario.slug, "turns": turns, "arms": arms})
        print(json.dumps({"progress": sequence, "scenario": scenario.slug}), flush=True)
    print(
        "LIVE_RESULTS=" + json.dumps({"scenarios": results}, separators=(",", ":")),
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
