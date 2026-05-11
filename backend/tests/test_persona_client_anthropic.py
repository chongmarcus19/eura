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
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.llm.persona_client import _SESSION_CONTEXT_MARKER, PersonaClient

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


# ---------------------------------------------------------------------------
# analyze_with_text_async — Anthropic request branch
#
# Mocks AsyncAnthropic.messages.create so we exercise the orchestration logic
# (system_blocks construction, content concatenation, stop_reason handling,
# cache telemetry extraction) without paid API calls.
# ---------------------------------------------------------------------------


def _mock_anthropic_response(text="Hi", stop_reason="end_turn", usage=None):
    """Build a SimpleNamespace mimicking the Anthropic Messages API response shape."""
    blocks = [SimpleNamespace(text=text)] if text is not None else []
    return SimpleNamespace(content=blocks, stop_reason=stop_reason, usage=usage)


@pytest.mark.asyncio
async def test_anthropic_branch_success_with_cache_telemetry():
    """Happy path: returns response text and surfaces cache_read/write/input/output."""
    usage = SimpleNamespace(
        cache_read_input_tokens=5500,
        cache_creation_input_tokens=120,
        input_tokens=30,
        output_tokens=18,
    )
    fake_response = _mock_anthropic_response(text="Date night — what kind of spot?", usage=usage)

    with patch.object(PersonaClient, "__init__", lambda self, task: None):
        client = PersonaClient.__new__(PersonaClient)
        client.task = "persona_response"
        client.provider = "anthropic"
        client.model = "claude-haiku-4-5-20251001"
        client._client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(return_value=fake_response)))

        result = await client.analyze_with_text_async(
            prompt="hi",
            system_message="PERSONALITY\nyou are eura\n\n---\n\nSESSION CONTEXT\nMode: voice",
            max_tokens=300,
        )

    assert result["response"] == "Date night — what kind of spot?"
    assert result["_finish_reason"] == "end_turn"
    assert result["_cache"] == {"cache_read": 5500, "cache_write": 120, "input": 30, "output": 18}


@pytest.mark.asyncio
async def test_anthropic_branch_max_tokens_stop_logs_warning(caplog):
    """stop_reason='max_tokens' triggers the truncation warning so callers can raise the cap."""
    fake_response = _mock_anthropic_response(text="truncated...", stop_reason="max_tokens", usage=None)

    with patch.object(PersonaClient, "__init__", lambda self, task: None):
        client = PersonaClient.__new__(PersonaClient)
        client.task = "persona_response"
        client.provider = "anthropic"
        client.model = "claude-haiku-4-5-20251001"
        client._client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(return_value=fake_response)))

        with caplog.at_level("WARNING"):
            await client.analyze_with_text_async(prompt="hi", system_message="x", max_tokens=10)

    assert any("response truncated (stop=max_tokens)" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_anthropic_branch_response_format_raises():
    """response_format is OpenAI-only; passing it through anthropic must raise, not silently degrade."""
    with patch.object(PersonaClient, "__init__", lambda self, task: None):
        client = PersonaClient.__new__(PersonaClient)
        client.task = "persona_response"
        client.provider = "anthropic"
        client.model = "claude-haiku-4-5-20251001"
        # messages.create should NEVER be called — the raise happens before the API call
        create_mock = AsyncMock()
        client._client = SimpleNamespace(messages=SimpleNamespace(create=create_mock))

        with pytest.raises(NotImplementedError, match="response_format is not supported"):
            await client.analyze_with_text_async(
                prompt="hi",
                system_message="x",
                response_format={"type": "json_object"},
            )
        create_mock.assert_not_called()
