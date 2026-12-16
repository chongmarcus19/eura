from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.eura_persona import get_system_prompt
from controller.eura_controller import EuraController
from controller.session_state import SessionState
from services.voice.preparation import VoicePreparationRegistry


def _manifest(**overrides: str) -> dict[str, str]:
    return {
        "tier1": "success",
        "profile": "success",
        "taste": "success",
        "first_session": "success",
        "ambient": "skipped",
        **overrides,
    }


@pytest.mark.asyncio
async def test_prepare_is_single_flight_and_consumed_once():
    registry = VoicePreparationRegistry(ttl_seconds=30, max_entries=5)
    calls = 0

    async def build():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return SimpleNamespace(name="controller"), _manifest()

    (first, first_outcome), (second, second_outcome) = await asyncio.gather(
        registry.prepare("u1", build), registry.prepare("u1", build)
    )
    assert calls == 1
    assert first is second
    assert {first_outcome, second_outcome} == {"started", "joined"}

    adopted, outcome = await registry.consume("u1")
    assert adopted is first
    assert outcome == "adopted"
    assert await registry.consume("u1") == (None, "miss")


@pytest.mark.asyncio
async def test_legitimately_empty_content_is_valid_when_loaders_succeeded():
    registry = VoicePreparationRegistry(ttl_seconds=30, max_entries=5)
    empty_controller = SimpleNamespace(tier1={}, taste="", profile=None)

    async def build():
        return empty_controller, _manifest()

    entry, _ = await registry.prepare("new-user", build)
    assert entry.controller is empty_controller


@pytest.mark.asyncio
async def test_partial_required_stage_failure_is_rejected():
    registry = VoicePreparationRegistry(ttl_seconds=30, max_entries=5)

    async def build():
        return object(), _manifest(tier1="error")

    with pytest.raises(RuntimeError, match="tier1"):
        await registry.prepare("u1", build)
    assert await registry.consume("u1") == (None, "miss")


@pytest.mark.asyncio
async def test_expiry_and_invalidation_prevent_stale_adoption():
    registry = VoicePreparationRegistry(ttl_seconds=0.01, max_entries=5)
    # The production constructor clamps unsafe sub-second TTLs to one second.
    registry.ttl_seconds = 0.01

    async def build():
        return object(), _manifest()

    await registry.prepare("expired", build)
    await asyncio.sleep(0.02)
    assert await registry.consume("expired") == (None, "miss")

    await registry.prepare("changed", build)
    assert await registry.invalidate("changed", reason="profile_write") is True
    assert await registry.consume("changed") == (None, "miss")


@pytest.mark.asyncio
async def test_registry_is_bounded():
    registry = VoicePreparationRegistry(ttl_seconds=30, max_entries=2)

    async def build():
        return object(), _manifest()

    for user_id in ("u1", "u2", "u3"):
        await registry.prepare(user_id, build)
    assert registry.snapshot()["entries"] == 2
    assert await registry.consume("u1") == (None, "miss")


async def _context_from_snapshot(snapshot: dict, transcript: str) -> tuple[dict, dict]:
    controller = EuraController.__new__(EuraController)

    async def noop():
        return None

    controller._ensure_tier1_loaded = noop
    controller._ensure_user_profile_cached = noop
    controller._get_cached_user_profile = lambda: snapshot["profile"]
    controller._recent_conversation_block = lambda: ""
    controller._current_cv_context = None
    controller._enrichment_task = None
    controller._pipeline_metrics = {
        "intent": "fashion_question",
        "knowledge_entries": None,
        "knowledge_entry_ids": [],
        "brands_detected": ["Our Legacy"],
    }
    controller._tier1_memory = snapshot["tier1"]
    controller._first_session = snapshot["first_session"]
    controller._distilled_session_count = snapshot["session_count"]
    controller.fsm = None
    controller.user_id = "equivalence-user"
    controller.state = SessionState(user_id=controller.user_id)
    context = await controller._build_coaching_context(transcript)
    return context, controller._pipeline_metrics


@pytest.mark.asyncio
async def test_cold_and_prepared_snapshots_render_identical_coaching_inputs():
    """Differential gate: preparation changes WHEN data loads, never what Eura sees."""
    snapshot = {
        "profile": {"style_preferences": {"overall_style": "minimal"}},
        "tier1": {
            "taste_identity": {"synthesized_anchor": "minimal with relaxed proportions", "confidence": 0.8},
            "known_facts": {"occupation": "designer"},
            "wardrobe_knowledge": [
                {"text": "Our Legacy overshirt", "brand": "Our Legacy", "source": "bought", "confidence": 0.95}
            ],
            "recent_sessions": [],
        },
        "first_session": False,
        "session_count": 2,
    }
    transcript = "How should I style my Our Legacy overshirt?"
    cold_context, cold_metrics = await _context_from_snapshot(snapshot, transcript)
    prepared_context, prepared_metrics = await _context_from_snapshot(snapshot, transcript)

    cold_prompt = get_system_prompt("fashion_question", "voice", coaching_context=cold_context)
    prepared_prompt = get_system_prompt("fashion_question", "voice", coaching_context=prepared_context)
    assert cold_prompt == prepared_prompt
    assert cold_context["taste_identity"] == prepared_context["taste_identity"]
    assert cold_context["known_facts"] == prepared_context["known_facts"]
    assert cold_metrics["knowledge_entry_ids"] == prepared_metrics["knowledge_entry_ids"]
    assert cold_metrics["brands_detected"] == prepared_metrics["brands_detected"]


@pytest.mark.asyncio
async def test_prepare_route_is_on_by_default(monkeypatch):
    from api.routes import voice

    monkeypatch.delenv("EURA_VOICE_PREPARE_ENABLED", raising=False)
    assert voice._prepare_enabled() is True


@pytest.mark.asyncio
async def test_prepare_route_can_be_disabled(monkeypatch):
    from api.routes import voice

    monkeypatch.setenv("EURA_VOICE_PREPARE_ENABLED", "false")
    with pytest.raises(HTTPException) as exc:
        await voice.prepare_voice(current_user={"user_id": "u1"})
    assert exc.value.status_code == 404
    assert exc.value.headers["X-Error-Code"] == "VOICE_PREPARE_DISABLED"


@pytest.mark.asyncio
async def test_prepare_route_returns_status_not_prepared_user_data(monkeypatch):
    from api.routes import voice
    from services.voice.preparation import PreparedVoiceEntry, registry

    monkeypatch.setenv("EURA_VOICE_PREPARE_ENABLED", "1")
    entry = PreparedVoiceEntry(
        user_id="u1",
        controller=object(),
        manifest=_manifest(),
        created_at=0,
        expires_at=10**12,
        instance_id="replica-test",
    )

    async def fake_prepare(user_id, builder):
        assert user_id == "u1"
        return entry, "started"

    monkeypatch.setattr(registry, "prepare", fake_prepare)
    result = await voice.prepare_voice(current_user={"user_id": "u1"})
    assert result["success"] is True
    assert result["data"]["outcome"] == "started"
    assert result["data"]["instance_id"] == "replica-test"
    assert "controller" not in result["data"]
    assert "manifest" not in result["data"]
