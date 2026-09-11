"""Round 2 (L4) — a bare shop request writes no taste; a shop request that states a direction does.

Prod 2026-09-10: "Find me zara pants" and the timeout turns after it each wrote
color_preferences, dislikes_constraints and formality_range to the ledger — the same three keys
every time, read off the recent history rather than the turn. CLAUDE.md: never infer preferences
from a request. But spoken direction is the ledger's heaviest signal, and "find me some nicer
shirts, more upscale" is a shop request carrying one — so the gate must not eat it.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


def _ctrl():
    from controller.mira_controller import MiraController

    ctrl = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.conversation_history = [{"user": "hey", "mira": "Hey. What are we getting you into?"}]
    ctrl.db = MagicMock()
    ctrl.user_id = "test-user-l4"
    ctrl._extraction_turn_counter = 0
    ctrl._taste_context_cache = None
    ctrl.llm_client = MagicMock()
    ctrl.llm_client.analyze_with_text_async = AsyncMock(
        return_value={"taste_signals": {"formality_range": {"min": "smart"}}, "memories": []}
    )
    ctrl._memory_model = MagicMock()
    ctrl._extract_signals_and_memories = MiraController._extract_signals_and_memories.__get__(ctrl)
    return ctrl


def _run(ctrl, said, intents, **kw):
    asyncio.run(ctrl._extract_signals_and_memories(user_input=said, response="On it.", intents=intents, **kw))


@pytest.mark.parametrize(
    "said, intents",
    [
        ("find me some zara pants", ["shop_for_item"]),
        ("can you find me some uniqlo shirts", ["shop_for_item"]),
        ("find me some wedding shoes", ["shop_for_item", "suggest_improvements"]),
    ],
)
def test_a_bare_shop_request_writes_no_taste(said, intents):
    ctrl = _ctrl()
    _run(ctrl, said, intents)
    ctrl.llm_client.analyze_with_text_async.assert_not_called()
    ctrl.db.upsert_taste_extraction.assert_not_called()


@pytest.mark.parametrize(
    "said",
    [
        "can you find me some nicer shirts, more upscale",
        "find me a jacket, i hate logos",
        "find me a jacket with no logos",
        "find me something dressier for dinner",
        "find me trousers, nothing too slim",
        "find me a shirt, i prefer muted colors",
    ],
)
def test_a_shop_request_that_states_a_direction_still_extracts(said):
    ctrl = _ctrl()
    _run(ctrl, said, ["shop_for_item"])
    ctrl.llm_client.analyze_with_text_async.assert_called_once()


def test_the_session_end_sweep_is_not_gated():
    """The net: force=True reads the session whatever the last turn's intent was."""
    ctrl = _ctrl()
    _run(ctrl, "find me some zara pants", ["shop_for_item"], force=True)
    ctrl.llm_client.analyze_with_text_async.assert_called_once()


def test_a_style_turn_is_untouched():
    ctrl = _ctrl()
    _run(ctrl, "what goes with a navy blazer", ["fashion_question"])
    ctrl.llm_client.analyze_with_text_async.assert_called_once()
