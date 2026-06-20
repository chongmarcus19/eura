"""Offline tests for the provider-agnostic task completer — proves it dispatches an
Anthropic-routed task through the AsyncAnthropic SDK and an OpenAI-compatible task
through get_client, without any real network call (both clients are faked).

Run:  cd backend && pytest tests/test_task_completer.py -q
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.llm import task_completer as tc


def _run(coro):
    return asyncio.run(coro)


class _FakeAnthropicMessages:
    async def create(self, **kwargs):
        _FakeAnthropicMessages.last = kwargs
        block = types.SimpleNamespace(type="text", text="anthropic-reply")
        return types.SimpleNamespace(content=[block])


class _FakeAnthropic:
    def __init__(self, **kwargs):
        self.messages = _FakeAnthropicMessages()


class _FakeChatCompletions:
    async def create(self, **kwargs):
        _FakeChatCompletions.last = kwargs
        msg = types.SimpleNamespace(message=types.SimpleNamespace(content="openai-reply"))
        return types.SimpleNamespace(choices=[msg])


class _FakeOpenAI:
    def __init__(self):
        self.chat = types.SimpleNamespace(completions=_FakeChatCompletions())


def test_anthropic_route_uses_messages_api(monkeypatch):
    monkeypatch.setattr(tc, "get_route", lambda task: {"provider": "anthropic", "model": "claude-sonnet-4-6"})
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    fake_mod = types.SimpleNamespace(AsyncAnthropic=_FakeAnthropic)
    monkeypatch.setitem(sys.modules, "anthropic", fake_mod)
    out = _run(tc.complete("knowledge_rule_sourcing", "hi", max_tokens=123))
    assert out == "anthropic-reply"
    assert _FakeAnthropicMessages.last["model"] == "claude-sonnet-4-6"
    assert _FakeAnthropicMessages.last["max_tokens"] == 123


def test_anthropic_route_missing_key_raises(monkeypatch):
    monkeypatch.setattr(tc, "get_route", lambda task: {"provider": "anthropic", "model": "claude-sonnet-4-6"})
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        _run(tc.complete("knowledge_rule_sourcing", "hi"))


def test_openai_compatible_route_uses_chat_completions(monkeypatch):
    monkeypatch.setattr(tc, "get_route", lambda task: {"provider": "openai", "model": "gpt-4o-mini"})
    monkeypatch.setattr(tc, "get_client", lambda task: _FakeOpenAI())
    out = _run(tc.complete("research_extraction", "hi", temperature=0.4))
    assert out == "openai-reply"
    assert _FakeChatCompletions.last["model"] == "gpt-4o-mini"
    assert _FakeChatCompletions.last["temperature"] == 0.4
