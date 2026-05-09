"""
Tests for the Anthropic branch of PersonaClient.

Covers the pure helper functions added in the Haiku 4.5 model swap:
- `_anthropic_system_blocks`: splits the system prompt at the SESSION CONTEXT
  marker so only the stable prefix gets cache_control: ephemeral.
- `_parse_text_or_json`: shared helper used by both the openai-compatible and
  anthropic branches. Refactored out of the original analyze_with_text_async
  body during the Anthropic branch addition.

Live API behavior (cache hits, latency) is covered by the comprehensive
harness at backend/tests/harness/comprehensive_harness.py.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.llm.persona_client import PersonaClient, _SESSION_CONTEXT_MARKER


# ---------------------------------------------------------------------------
# _anthropic_system_blocks
# ---------------------------------------------------------------------------


def test_anthropic_system_blocks_splits_at_marker():
    """When the marker is present, return two blocks: cached prefix + uncached suffix."""
    prefix = "PERSONALITY\nyou are eura\n"
    suffix = "Mode: voice\nUser said: hi"
    system = prefix + _SESSION_CONTEXT_MARKER + suffix

    blocks = PersonaClient._anthropic_system_blocks(system)

    assert len(blocks) == 2
    assert blocks[0]["text"] == prefix
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert blocks[1]["text"] == _SESSION_CONTEXT_MARKER + suffix
    assert "cache_control" not in blocks[1]


def test_anthropic_system_blocks_falls_back_when_marker_absent():
    """No marker → single cached block. Cache hits unlikely but no-cache baseline preserved."""
    system = "Some prompt without the SESSION CONTEXT divider"

    blocks = PersonaClient._anthropic_system_blocks(system)

    assert len(blocks) == 1
    assert blocks[0]["text"] == system
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}


# ---------------------------------------------------------------------------
# _parse_text_or_json
# ---------------------------------------------------------------------------


def test_parse_text_or_json_returns_text_for_plain_string():
    result = PersonaClient._parse_text_or_json("Just plain text response", finish_reason="stop")
    assert result == {"response": "Just plain text response", "_finish_reason": "stop"}


def test_parse_text_or_json_parses_json_dict():
    result = PersonaClient._parse_text_or_json('{"a": 1, "b": "x"}', finish_reason="stop")
    assert result == {"a": 1, "b": "x", "_finish_reason": "stop"}


def test_parse_text_or_json_strips_markdown_code_fence():
    """Both providers occasionally wrap JSON in ```json fences; the helper must strip them."""
    fenced = '```json\n{"foo": "bar"}\n```'
    result = PersonaClient._parse_text_or_json(fenced, finish_reason="stop")
    assert result == {"foo": "bar", "_finish_reason": "stop"}


def test_parse_text_or_json_attaches_cache_info_when_present():
    """Anthropic branch passes cache telemetry; helper must surface it."""
    cache = {"cache_read": 5000, "cache_write": 100, "input": 50, "output": 30}
    result = PersonaClient._parse_text_or_json("Hello", finish_reason="end_turn", cache_info=cache)
    assert result["response"] == "Hello"
    assert result["_cache"] == cache


def test_parse_text_or_json_omits_cache_info_when_none():
    """OpenAI-compatible branch passes None; helper must not add a _cache key."""
    result = PersonaClient._parse_text_or_json("Hello", finish_reason="stop", cache_info=None)
    assert "_cache" not in result
