"""Board #138/#140 — need-gen + feed-judge route to sonnet; grader stays mini.

Validates the routing wiring without hitting the network: the model_router entries
resolve to the right tier, and each step's default completer calls task_completer
with its OWN task + the intended temperature.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.llm.task_completer as tc
import services.mart.harness.feed_judge as fj
import services.mart.harness.need_generator as ng
from services.llm.model_router import get_route


def test_need_gen_and_judge_route_to_sonnet():
    for task in ("need_generation", "feed_judge"):
        r = get_route(task)
        assert r == {"provider": "anthropic", "model": "claude-sonnet-4-6"}, f"{task} route: {r}"


def test_grader_stays_on_mini():
    # The sweep showed the per-item grader is a no-op on output + highest volume — keep it cheap.
    assert get_route("batch_scoring") == {"provider": "openai", "model": "gpt-4o-mini"}


def test_need_gen_default_completer_calls_its_own_task(monkeypatch):
    seen = {}

    async def fake_complete(task, prompt, **kw):
        seen["task"], seen["kw"] = task, kw
        return "[]"

    monkeypatch.setattr(tc, "complete", fake_complete)
    asyncio.run(ng._default_completer("prompt"))
    assert seen["task"] == "need_generation"
    assert seen["kw"].get("temperature") == 0.5


def test_feed_judge_default_completer_calls_its_own_task(monkeypatch):
    seen = {}

    async def fake_complete(task, prompt, **kw):
        seen["task"], seen["kw"] = task, kw
        return "{}"

    monkeypatch.setattr(tc, "complete", fake_complete)
    asyncio.run(fj._default_completer("prompt"))
    assert seen["task"] == "feed_judge"  # decoupled from need_generator's task
    assert seen["kw"].get("temperature") == 0.0


def test_task_completer_omits_temperature_for_anthropic(monkeypatch):
    # New Anthropic SDKs removed sampling parameters from messages.create. This
    # fake intentionally has a strict signature so forwarding temperature fails
    # exactly as it did in Railway's first-Mart background build.
    captured = {}

    class _FakeMsgs:
        async def create(self, *, model, max_tokens, messages):
            captured.update(model=model, max_tokens=max_tokens, messages=messages)

            class _R:
                content = [type("B", (), {"type": "text", "text": "ok"})()]

            return _R()

    class _FakeAnthropic:
        def __init__(self, *a, **k):
            self.messages = _FakeMsgs()

    import anthropic

    monkeypatch.setattr(anthropic, "AsyncAnthropic", _FakeAnthropic)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    out = asyncio.run(tc.complete("feed_judge", "p", temperature=0.0, max_tokens=42))
    assert out == "ok"
    assert "temperature" not in captured
    assert captured["max_tokens"] == 42
