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


# Round 2 (L2) — the coaching cache is warmed on app open, throttled under the 5-minute TTL.


@pytest.fixture
def cold(monkeypatch):
    monkeypatch.setattr(warmkeeper, "_last_coaching_warm_at", None)
    calls: list[str] = []

    async def coaching():
        calls.append("coaching")
        return "success"

    monkeypatch.setattr(warmkeeper, "warm_coaching_cache", coaching)
    return calls


@pytest.mark.asyncio
async def test_an_app_open_warms_the_coaching_cache_once(cold):
    task = warmkeeper.warm_coaching_if_cold()
    assert task is not None
    await task
    assert cold == ["coaching"]


@pytest.mark.asyncio
async def test_two_app_opens_together_pay_for_one_warm(cold):
    """Check-and-set happens before anything awaits, so a burst cannot double-write."""
    first, second = warmkeeper.warm_coaching_if_cold(), warmkeeper.warm_coaching_if_cold()
    assert first is not None and second is None
    await first
    assert cold == ["coaching"]


@pytest.mark.asyncio
async def test_a_warm_older_than_the_throttle_warms_again(cold, monkeypatch):
    import time

    monkeypatch.setattr(
        warmkeeper,
        "_last_coaching_warm_at",
        time.monotonic() - warmkeeper._COACHING_WARM_MIN_INTERVAL_SEC - 1,
    )
    task = warmkeeper.warm_coaching_if_cold()
    assert task is not None
    await task
    assert cold == ["coaching"]


@pytest.mark.asyncio
async def test_the_throttle_sits_under_the_cache_ttl():
    from services.llm.persona_client import _CACHE_TTL

    ttl_sec = 3600 if _CACHE_TTL == "1h" else 300
    assert warmkeeper._COACHING_WARM_MIN_INTERVAL_SEC < ttl_sec


@pytest.mark.asyncio
async def test_the_keepalive_skips_the_coaching_leg_on_a_5m_cache(monkeypatch):
    calls: list[str] = []

    async def stage(name):
        calls.append(name)
        return "success"

    monkeypatch.setattr(warmkeeper, "warm_controller_import", lambda: stage("controller"))
    monkeypatch.setattr(warmkeeper, "warm_intent_client", lambda: stage("intent"))
    monkeypatch.setattr(warmkeeper, "warm_coaching_cache", lambda: stage("coaching"))
    out = await warmkeeper.warm_shared_voice_paths(include_coaching=False)
    assert out["coaching"] == "skipped"
    assert "coaching" not in calls


@pytest.mark.asyncio
async def test_prepare_fires_the_warm(monkeypatch):
    from api.routes import voice
    from services.voice.preparation import PreparedVoiceEntry, registry

    fired: list[bool] = []
    monkeypatch.setenv("EURA_VOICE_PREPARE_ENABLED", "1")
    monkeypatch.setattr(warmkeeper, "warm_coaching_if_cold", lambda: fired.append(True))
    entry = PreparedVoiceEntry(
        user_id="u1", controller=object(), manifest={}, created_at=0, expires_at=10**12, instance_id="t"
    )

    async def fake_prepare(user_id, builder):
        return entry, "started"

    monkeypatch.setattr(registry, "prepare", fake_prepare)
    await voice.prepare_voice(current_user={"user_id": "u1"})
    assert fired == [True]
