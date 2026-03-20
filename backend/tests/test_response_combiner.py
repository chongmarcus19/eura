"""
Unit tests for response_combiner template-based combining.
Verifies deterministic templates skip LLM for known intent pairs.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from controller.response_combiner import _try_template_combine


class TestTryTemplateCombine:
    """Tests for _try_template_combine deterministic templates."""

    def test_rate_and_add_to_closet(self):
        """rate_outfit + add_to_closet uses template."""
        responses = [
            {"response": "I'd give this a solid 7 out of 10."},
            {"response": "Saved to your closet."},
        ]
        intents = [
            {"intent": "rate_outfit", "params": {}, "priority": 1},
            {"intent": "add_to_closet", "params": {}, "priority": 2},
        ]
        result = _try_template_combine(responses, intents)
        assert result is not None
        assert "7 out of 10" in result
        assert "saved it to your closet" in result.lower()

    def test_analyze_and_add_to_closet(self):
        responses = [
            {"response": "The color story works well here."},
            {"response": "Added."},
        ]
        intents = [
            {"intent": "analyze_outfit", "params": {}, "priority": 1},
            {"intent": "add_to_closet", "params": {}, "priority": 2},
        ]
        result = _try_template_combine(responses, intents)
        assert result is not None
        assert "color story" in result
        assert "closet" in result.lower()

    def test_generate_and_schedule(self):
        responses = [
            {"response": "Here's a casual look for Friday."},
            {"response": "Scheduled."},
        ]
        intents = [
            {"intent": "generate_outfit", "params": {}, "priority": 1},
            {"intent": "schedule_outfit", "params": {}, "priority": 2},
        ]
        result = _try_template_combine(responses, intents)
        assert result is not None
        assert "casual look" in result
        assert "scheduled" in result.lower()

    def test_rate_and_suggest_improvements(self):
        responses = [
            {"response": "I'd rate this a 6."},
            {"response": "Try swapping the shoes."},
        ]
        intents = [
            {"intent": "rate_outfit", "params": {}, "priority": 1},
            {"intent": "suggest_improvements", "params": {}, "priority": 2},
        ]
        result = _try_template_combine(responses, intents)
        assert result is not None
        assert "rate this a 6" in result
        assert "swapping the shoes" in result

    def test_unknown_pair_returns_none(self):
        """Unknown intent combinations should fall through to LLM."""
        responses = [
            {"response": "Done."},
            {"response": "Done."},
        ]
        intents = [
            {"intent": "show_closet", "params": {}, "priority": 1},
            {"intent": "fashion_question", "params": {}, "priority": 2},
        ]
        result = _try_template_combine(responses, intents)
        assert result is None

    def test_three_intents_returns_none(self):
        """Only 2-intent combos are templated."""
        responses = [{"response": "A."}, {"response": "B."}, {"response": "C."}]
        intents = [
            {"intent": "rate_outfit", "params": {}, "priority": 1},
            {"intent": "add_to_closet", "params": {}, "priority": 2},
            {"intent": "suggest_improvements", "params": {}, "priority": 3},
        ]
        result = _try_template_combine(responses, intents)
        assert result is None

    def test_intent_order_doesnt_matter(self):
        """Templates match regardless of which intent comes first."""
        responses_a = [
            {"response": "Saved."},
            {"response": "I'd rate this an 8."},
        ]
        intents_a = [
            {"intent": "add_to_closet", "params": {}, "priority": 1},
            {"intent": "rate_outfit", "params": {}, "priority": 2},
        ]
        responses_b = [
            {"response": "I'd rate this an 8."},
            {"response": "Saved."},
        ]
        intents_b = [
            {"intent": "rate_outfit", "params": {}, "priority": 1},
            {"intent": "add_to_closet", "params": {}, "priority": 2},
        ]
        result_a = _try_template_combine(responses_a, intents_a)
        result_b = _try_template_combine(responses_b, intents_b)
        assert result_a is not None
        assert result_b is not None
        assert "rate this an 8" in result_a
        assert "rate this an 8" in result_b
