#!/usr/bin/env python3
"""Eura Closet Harness MCP — local stdio server.

Four tools over the OFFLINE closet photo-sim: list_closet_scenarios, run_closet_scenario,
run_closet_set, inspect_closet_scenario. Runs the synthetic scenarios through the real
extract→dedup path and the deterministic grader. Mirrors mart_mcp/server.py.

This harness is fully offline — no SerpAPI/LLM/GPU keys needed; segmentation and embedding
are injected (synthetic scenarios today; frozen real fixtures post-spike). A green run proves
band MECHANICS / mapping / confidence / failure-counting, NOT real dedup thresholds — the
dedup axes are reported `provisional` on synthetic runs.

Run from backend/:
    cd backend && python -m closet_mcp.server
Register alongside eura-mart-harness in the Desktop MCP config to drive it from Claude Desktop.
"""

from __future__ import annotations

import contextlib
import dataclasses
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

# Make backend importable regardless of the launcher's cwd (Claude Desktop is unreliable there).
_BACKEND = Path(__file__).parent.parent
sys.path.insert(0, str(_BACKEND))

with contextlib.redirect_stdout(sys.stderr):
    from services.closet.harness import (
        get_scenario,
        get_scenario_set,
        list_scenario_sets,
        run_scenario,
    )
    from services.closet.harness.specs import SCENARIO_SETS

mcp = FastMCP("eura-closet-harness")


@mcp.tool()
def list_closet_scenarios() -> dict[str, Any]:
    """List the scenario sets and the scenarios in each (id + note)."""
    return {
        "sets": {
            set_id: [{"scenario_id": s.scenario_id, "note": s.note} for s in scenarios]
            for set_id, scenarios in SCENARIO_SETS.items()
        }
    }


@mcp.tool()
def run_closet_scenario(scenario_id: str, provisional: bool = True) -> dict[str, Any]:
    """Ingest ONE scenario through the sim and return its graded board (axes + aggregate +
    flags + counts). `provisional` marks the dedup axes as not-yet-honest on synthetic data;
    set False only when replaying real recorded fixtures."""
    try:
        scenario = get_scenario(scenario_id)
    except KeyError as e:
        return {"error": str(e)}
    with contextlib.redirect_stdout(sys.stderr):
        return run_scenario(scenario, provisional=provisional)


@mcp.tool()
def run_closet_set(set_id: str = "starter_v1", provisional: bool = True) -> dict[str, Any]:
    """Ingest a whole scenario set; return per-scenario boards + a summary (mean overall)."""
    try:
        scenarios = get_scenario_set(set_id)
    except KeyError as e:
        return {"error": str(e)}
    with contextlib.redirect_stdout(sys.stderr):
        boards = [run_scenario(s, provisional=provisional) for s in scenarios]
    overalls = [b["aggregate"]["overall"] for b in boards if b["aggregate"]["overall"] is not None]
    return {
        "set_id": set_id,
        "scenarios": boards,
        "summary": {
            "count": len(boards),
            "mean_overall": round(sum(overalls) / len(overalls), 4) if overalls else None,
            "provisional": provisional,
        },
    }


@mcp.tool()
def inspect_closet_scenario(scenario_id: str) -> dict[str, Any]:
    """Return the raw scenario definition (photos + expected items) for debugging."""
    try:
        scenario = get_scenario(scenario_id)
    except KeyError as e:
        return {"error": str(e)}
    return dataclasses.asdict(scenario)


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):
        _ = list_scenario_sets()  # touch imports so a config error surfaces at startup
    mcp.run()
