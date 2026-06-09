"""Step 5 — signal-based coverage-gap hedge wiring (eura_persona.get_system_prompt).

The hedge is appended ONLY when this turn's enrichment routing flagged
drop_reason == "coverage_gap" (read from web_enrichment.LAST_ENRICHMENT_METRICS).
These tests pin: the gate fires on coverage_gap and only coverage_gap, the block
sits before the brevity cap, the sentinel is the block's first line (diagnostic
coupling), and the directive can't seed the fabrication it prevents.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.eura_persona import (  # noqa: E402
    _COVERAGE_GAP_HEDGE,
    _COVERAGE_GAP_SENTINEL,
    get_system_prompt,
)
from services.fashion import web_enrichment as we  # noqa: E402


@pytest.fixture
def routing(monkeypatch):
    """Isolate LAST_ENRICHMENT_METRICS so a set drop_reason can't leak across tests."""
    monkeypatch.setattr(we, "LAST_ENRICHMENT_METRICS", {}, raising=True)

    def _set(drop_reason):
        we.LAST_ENRICHMENT_METRICS.clear()
        if drop_reason is not None:
            we.LAST_ENRICHMENT_METRICS["drop_reason"] = drop_reason

    return _set


def _ctx(intent="fashion_question", modality="voice", **over):
    base = {
        "transcript": "are japanese denim brands worth it",
        "modality": modality,
        "current_state": "idle",
        "taste_identity": {},
        "camera_active": False,
        "occasion": None,
        "wardrobe_knowledge": [],
        "known_facts": {},
        "recent_sessions": [],
        "recalled_sessions": [],
        "recent_conversation": "",
        "_primary_intent": intent,
        "_prior_substantive_turn": False,
    }
    base.update(over)
    return base


def test_sentinel_is_the_blocks_first_line():
    # If the opening line drifts from the constant, diagnostics.prompt_snapshot's
    # substring check (prompt_has_coverage_hedge) silently goes False.
    assert _COVERAGE_GAP_HEDGE.startswith(_COVERAGE_GAP_SENTINEL)


def test_hedge_is_brand_and_price_free():
    # The directive must not itself name brands/prices — it can't seed the
    # fabrication it prevents. No digits, no '$'.
    assert "$" not in _COVERAGE_GAP_HEDGE
    assert not any(ch.isdigit() for ch in _COVERAGE_GAP_HEDGE)


def test_gate_fires_on_coverage_gap(routing):
    routing("coverage_gap")
    p = get_system_prompt("fashion_question", "voice", coaching_context=_ctx())
    assert _COVERAGE_GAP_SENTINEL in p


@pytest.mark.parametrize("drop_reason", ["curated_covered", "no_candidate", "flag_off", None])
def test_gate_omits_on_non_coverage_gap(routing, drop_reason):
    routing(drop_reason)
    p = get_system_prompt("fashion_question", "voice", coaching_context=_ctx())
    assert _COVERAGE_GAP_SENTINEL not in p


def test_hedge_lands_before_brevity(routing):
    # Brevity must stay the final (most-obeyed) directive — the hedge sits before it.
    routing("coverage_gap")
    p = get_system_prompt("fashion_question", "voice", coaching_context=_ctx())
    hedge_i = p.find(_COVERAGE_GAP_SENTINEL)
    brevity_i = p.find("RESPONSE LENGTH (this turn, strict)")
    assert hedge_i != -1 and brevity_i != -1
    assert hedge_i < brevity_i


def test_gate_never_raises_on_empty_metrics(routing):
    # Defensive: empty/missing metrics must not break assembly, just omit the hedge.
    we.LAST_ENRICHMENT_METRICS.clear()
    p = get_system_prompt("fashion_question", "voice", coaching_context=_ctx())
    assert _COVERAGE_GAP_SENTINEL not in p


def test_diagnostic_surfaces_coverage_hedge_end_to_end(routing):
    # Closes the signal→directive→diagnostic loop the harness asserts on: a
    # coverage_gap turn must set prompt_has_coverage_hedge=True via the real
    # get_system_prompt → prompt_snapshot path; a no_candidate turn leaves it False.
    from eura_mcp import diagnostics

    routing("coverage_gap")
    get_system_prompt("fashion_question", "voice", coaching_context=_ctx())
    assert diagnostics.prompt_snapshot()["prompt_has_coverage_hedge"] is True

    routing("no_candidate")
    get_system_prompt("fashion_question", "voice", coaching_context=_ctx())
    assert diagnostics.prompt_snapshot()["prompt_has_coverage_hedge"] is False
