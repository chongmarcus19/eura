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
    seen = {}

    def _fake_client(task, *, timeout=None):
        seen["timeout"] = timeout
        return _FakeOpenAI()

    monkeypatch.setattr(tc, "get_route", lambda task: {"provider": "openai", "model": "gpt-4o-mini"})
    monkeypatch.setattr(tc, "get_client", _fake_client)
    out = _run(tc.complete("research_extraction", "hi", temperature=0.4))
    assert out == "openai-reply"
    assert _FakeChatCompletions.last["model"] == "gpt-4o-mini"
    assert _FakeChatCompletions.last["temperature"] == 0.4
    # The OpenAI branch asks for the SAME ceiling the Anthropic branch uses. get_client's own
    # default is 20.0s, tuned for chat-sized calls; a route pointed at a slower model times out
    # and retries under it, which presents as a hang rather than an error (#505/#506).
    assert seen["timeout"] == tc._TIMEOUT_SEC


def test_openai_branch_adapts_to_a_model_that_refuses_max_tokens(monkeypatch):
    """A newer OpenAI model REFUSES `max_tokens` and `temperature != 1` — one complaint per call.

    Without the adaptive wrapper this branch died on the first refusal, so pointing any route at
    such a model was a hard failure, not a degradation. Two distinct rejections in a row proves
    the retry re-adapts instead of adapting once and dying on the next complaint.
    """
    calls = []

    class _Picky:
        async def create(self, **kwargs):
            calls.append(dict(kwargs))
            if "max_tokens" in kwargs:
                raise ValueError("Unsupported parameter: 'max_tokens' — use 'max_completion_tokens'")
            if kwargs.get("temperature") not in (None, 1):
                raise ValueError("temperature does not support 0.4 — Only the default (1) is supported")
            msg = types.SimpleNamespace(message=types.SimpleNamespace(content="openai-reply"))
            return types.SimpleNamespace(choices=[msg])

        @property
        def chat(self):
            return types.SimpleNamespace(completions=self)

    picky = _Picky()
    monkeypatch.setattr(tc, "get_route", lambda task: {"provider": "openai", "model": "gpt-5.6-terra"})
    monkeypatch.setattr(tc, "get_client", lambda task, *, timeout=None: picky)
    out = _run(tc.complete("need_generation", "hi", max_tokens=3000, temperature=0.4))

    assert out == "openai-reply"
    assert len(calls) == 3, f"expected refuse-max_tokens -> refuse-temperature -> success, got {calls}"
    # The temperature is DROPPED, not lowered: the call succeeds at the provider default (1.0).
    # Harmless for a generation route, wrong for a judge — which is why judges stay on Anthropic.
    assert "temperature" not in calls[-1]
    # max_tokens is TRANSLATED, not dropped — the ceiling still applies, under the new name.
    assert "max_tokens" not in calls[-1]
    assert calls[-1]["max_completion_tokens"] == 3000
