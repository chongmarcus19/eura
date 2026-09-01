"""Board #138/#140 — the two frontier feed routes; grader stays mini.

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


def test_need_gen_routes_to_terra():
    # Mart cost pass: need-gen is the larger frontier call on the live feed path (~2000 output
    # tokens per regen vs the judge's ~600) and it is a GENERATION task, so terra being pinned at
    # temperature 1.0 costs least here.
    assert get_route("need_generation") == {"provider": "openai", "model": "gpt-5.6-terra"}


def test_feed_judge_stays_on_sonnet():
    # NOT caution — measurement. The judge runs at temperature 0.0 because it is the calibration
    # instrument every report in evals/ is scored against; a model that refuses temperature runs
    # it at 1.0 instead (task_completer drops the parameter, it does not fail), which makes the
    # judge worse at its only job AND breaks comparison with every historical report. #138/#140
    # separately measured the cheap tier here: mini and haiku rate every feed an 8.
    assert get_route("feed_judge") == {"provider": "anthropic", "model": "claude-sonnet-4-6"}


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
    # 3000, not 2000: on a reasoning model the ceiling is max_completion_tokens and reasoning
    # tokens are charged against it, so a tight ceiling truncates the JSON — and truncation here
    # is SILENT (generate_needs returns [] rather than raising, which reads as a thin feed).
    assert seen["kw"].get("max_tokens") == 3000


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
