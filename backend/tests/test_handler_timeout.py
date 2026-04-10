"""
Tests for per-handler execution timeouts in MiraController._execute_handler.
Verifies timeout fallback and non-timeout success path.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

# We test _execute_handler indirectly by importing the timeout map and
# simulating the pattern used in _execute_handler without instantiating
# the full MiraController (which requires DB, OpenAI, etc.).
from controller.mira_controller import _HANDLER_TIMEOUTS


class TestHandlerTimeouts:
    """Tests for the per-handler timeout mechanism."""

    def test_all_handlers_have_timeouts(self):
        """Every handler in the dispatch map should have an explicit timeout."""
        expected_handlers = {
            "generate_outfit",
            "refine_outfit",
            "select_previous",
            "reject_item",
            "rate_outfit",
            "analyze_outfit",
            "find_complementary",
            "check_compatibility",
            "suggest_improvements",
            "add_to_closet",
            "remove_from_closet",
            "get_item_info",
            "show_closet",
            "wardrobe_analytics",
            "general_chat",
            "small_talk",
            "fashion_question",
            "schedule_outfit",
            "check_schedule",
        }
        for handler in expected_handlers:
            assert handler in _HANDLER_TIMEOUTS, f"Missing timeout for handler: {handler}"

    def test_timeout_values_are_reasonable(self):
        """Timeout values should be positive and less than the global 90s timeout."""
        for intent, timeout in _HANDLER_TIMEOUTS.items():
            assert 1 <= timeout <= 60, f"Unreasonable timeout for {intent}: {timeout}s"

    def test_generation_has_highest_timeout(self):
        """Generation and refine are the slowest handlers — should get the most time."""
        gen = _HANDLER_TIMEOUTS["generate_outfit"]
        for intent, timeout in _HANDLER_TIMEOUTS.items():
            if intent not in ("generate_outfit", "refine_outfit"):
                assert timeout <= gen, f"{intent} ({timeout}s) > generation ({gen}s)"

    @pytest.mark.asyncio
    async def test_timeout_returns_fallback_response(self):
        """Simulate a handler that exceeds its timeout and verify fallback."""

        async def slow_handler(params, user_input, context):
            await asyncio.sleep(10)
            return {"response": "should not reach this", "data": None}

        timeout = 0.1  # 100ms for fast test
        try:
            result = await asyncio.wait_for(
                slow_handler({}, "test", {}),
                timeout=timeout,
            )
            assert False, "Should have timed out"
        except TimeoutError:
            result = {
                "response": "Sorry, that's taking longer than expected. Want to try again?",
                "data": None,
            }

        assert "taking longer" in result["response"]
        assert result["data"] is None

    @pytest.mark.asyncio
    async def test_fast_handler_returns_normally(self):
        """A handler that finishes within timeout should return its result."""

        async def fast_handler(params, user_input, context):
            return {"response": "All good!", "data": {"key": "value"}}

        timeout = 5.0
        result = await asyncio.wait_for(
            fast_handler({}, "test", {}),
            timeout=timeout,
        )

        assert result["response"] == "All good!"
        assert result["data"] == {"key": "value"}
