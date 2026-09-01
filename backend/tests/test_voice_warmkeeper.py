from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.voice import warmkeeper


@pytest.mark.asyncio
async def test_shared_warmup_reports_each_stage(monkeypatch):
    calls: list[str] = []

    async def stage(name: str) -> str:
        calls.append(name)
        return "success"

    monkeypatch.setattr(warmkeeper, "warm_controller_import", lambda: stage("controller"))
    monkeypatch.setattr(warmkeeper, "warm_intent_client", lambda: stage("intent"))
    monkeypatch.setattr(warmkeeper, "warm_coaching_cache", lambda: stage("coaching"))

    assert await warmkeeper.warm_shared_voice_paths() == {
        "controller": "success",
        "intent": "success",
        "coaching": "success",
    }
    assert calls[0] == "controller"
    assert set(calls[1:]) == {"intent", "coaching"}


@pytest.mark.asyncio
async def test_shared_warmup_is_single_flight(monkeypatch):
    active = 0
    peak = 0

    async def controller():
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return "success"

    async def success():
        return "success"

    monkeypatch.setattr(warmkeeper, "warm_controller_import", controller)
    monkeypatch.setattr(warmkeeper, "warm_intent_client", success)
    monkeypatch.setattr(warmkeeper, "warm_coaching_cache", success)
    await asyncio.gather(warmkeeper.warm_shared_voice_paths(), warmkeeper.warm_shared_voice_paths())
    assert peak == 1
