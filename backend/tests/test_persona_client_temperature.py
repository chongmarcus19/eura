"""
2026-05-27 — Fix 14 regression coverage: PersonaClient task-scoped temperature
override.

The coaching LLM was running at 0.7 across ~10 chat_handlers call sites that
all pass `temperature=0.7` explicitly. Live testing showed nearly identical
responses across sessions. The fix overrides the caller's temperature at the
PersonaClient layer when self.task == "persona_response", bumping to 0.9
(the winner from tests/test_temperature_variation.py).

Other tasks (coaching_read, intent_classifier, etc.) must NOT be affected —
they have different latency / determinism requirements.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


# Set a placeholder key so PersonaClient.__init__ doesn't raise. The real API
# is never called — we mock messages.create.
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-test-placeholder")
os.environ.setdefault("OPENAI_API_KEY", "sk-test-placeholder")


def _make_mock_response():
    r = MagicMock()
    r.stop_reason = "end_turn"
    block = MagicMock()
    block.text = "ok"
    r.content = [block]
    r.usage = None
    return r


@pytest.mark.asyncio
async def test_persona_response_overrides_caller_temperature():
    """persona_response task uses 0.9 regardless of what the caller passes.
    Pins the chat_handlers call sites: they all pass 0.7, this override is
    the only thing that bumps them."""
    from services.llm.persona_client import PersonaClient

    pc = PersonaClient(task="persona_response")
    if pc.provider != "anthropic":
        pytest.skip(f"override is on the Anthropic path only (got {pc.provider})")

    captured: dict = {}

    async def fake_create(**kwargs):
        captured.update(kwargs)
        return _make_mock_response()

    pc._client.messages.create = fake_create

    await pc.analyze_with_text_async(prompt="x", system_message="y", temperature=0.7)
    assert captured["temperature"] == 0.9, f"persona_response should override 0.7 → 0.9; got {captured['temperature']}"

    # Re-confirm: even if caller passes a different temperature, override wins.
    await pc.analyze_with_text_async(prompt="x", system_message="y", temperature=0.5)
    assert captured["temperature"] == 0.9, (
        f"override must apply regardless of caller value; got {captured['temperature']}"
    )


@pytest.mark.asyncio
async def test_non_persona_response_tasks_honor_caller_temperature():
    """coaching_read and other tasks must NOT be touched by the override —
    they have their own latency/determinism tradeoffs that the chat_handlers
    bump shouldn't change."""
    from services.llm.persona_client import PersonaClient

    pc = PersonaClient(task="coaching_read")
    if pc.provider != "anthropic":
        pytest.skip(f"override is on the Anthropic path only (got {pc.provider})")

    captured: dict = {}

    async def fake_create(**kwargs):
        captured.update(kwargs)
        return _make_mock_response()

    pc._client.messages.create = fake_create

    await pc.analyze_with_text_async(prompt="x", system_message="y", temperature=0.7)
    assert captured["temperature"] == 0.7, f"coaching_read should keep caller's 0.7; got {captured['temperature']}"

    await pc.analyze_with_text_async(prompt="x", system_message="y", temperature=0.3)
    assert captured["temperature"] == 0.3, f"coaching_read should keep caller's 0.3; got {captured['temperature']}"


def test_persona_response_temperature_constant_is_pinned():
    """If someone tunes PERSONA_RESPONSE_TEMPERATURE away from 0.9, the harness
    in tests/test_temperature_variation.py should be re-run first. This test
    documents the live value and breaks if it changes silently — forces a
    review of the new sweep results."""
    from services.llm.persona_client import PersonaClient

    assert PersonaClient.PERSONA_RESPONSE_TEMPERATURE == 0.9, (
        "PERSONA_RESPONSE_TEMPERATURE was changed without re-running "
        "tests/test_temperature_variation.py — re-validate variation + "
        "coherence before updating this assertion."
    )


def test_persona_response_max_tokens_constant_is_pinned():
    """Fix 19b → 21 — 250 was never binding (~900 chars); dropped to 150
    (≈ 550 chars / 2-3 sentences). Combined with Fix 19a (3 knowledge entries)
    and Fix 22 (2-sentence prompt) this is the structural density limit.
    Bumping it back up without re-validating density compliance is a
    regression risk."""
    from services.llm.persona_client import PersonaClient

    assert PersonaClient.PERSONA_RESPONSE_MAX_TOKENS == 150


@pytest.mark.asyncio
async def test_persona_response_max_tokens_ceiling_caps_caller_value():
    """Fix 19b → 21 — caller's max_tokens=500 (default in analyze_with_text_async)
    gets capped to 150 for persona_response. Other tasks honor the caller."""
    from services.llm.persona_client import PersonaClient

    pc = PersonaClient(task="persona_response")
    if pc.provider != "anthropic":
        pytest.skip(f"ceiling is on the Anthropic path only (got {pc.provider})")

    captured: dict = {}

    async def fake_create(**kwargs):
        captured.update(kwargs)
        return _make_mock_response()

    pc._client.messages.create = fake_create

    await pc.analyze_with_text_async(prompt="x", system_message="y", max_tokens=500)
    assert captured["max_tokens"] == 150


@pytest.mark.asyncio
async def test_persona_response_max_tokens_caller_below_ceiling_wins():
    """If the caller intentionally requests fewer tokens than the ceiling,
    the smaller value should win (min semantics)."""
    from services.llm.persona_client import PersonaClient

    pc = PersonaClient(task="persona_response")
    if pc.provider != "anthropic":
        pytest.skip(f"ceiling is on the Anthropic path only (got {pc.provider})")

    captured: dict = {}

    async def fake_create(**kwargs):
        captured.update(kwargs)
        return _make_mock_response()

    pc._client.messages.create = fake_create

    await pc.analyze_with_text_async(prompt="x", system_message="y", max_tokens=120)
    assert captured["max_tokens"] == 120, f"caller's 120 should win (min(120, 250) = 120); got {captured['max_tokens']}"


@pytest.mark.asyncio
async def test_persona_response_truncated_response_trimmed_to_last_sentence():
    """Fix 21b — when finish_reason=max_tokens, the 150-token cap may have cut
    Haiku mid-thought. Trim back to the last terminal punctuation so the user
    sees a complete (if shorter) response instead of a fragment. Only fires
    for persona_response task and only on truncation."""
    from services.llm.persona_client import PersonaClient

    pc = PersonaClient(task="persona_response")
    if pc.provider != "anthropic":
        pytest.skip(f"truncation cleanup is on the Anthropic path only (got {pc.provider})")

    async def fake_create(**kwargs):
        r = MagicMock()
        r.stop_reason = "max_tokens"
        block = MagicMock()
        block.text = "990v6 is the one — US-made, built right. The 2002r is a cheaper entry if you'r"
        r.content = [block]
        r.usage = None
        return r

    pc._client.messages.create = fake_create
    result = await pc.analyze_with_text_async(prompt="x", system_message="y")
    # Mid-sentence fragment trimmed to last complete sentence
    assert result["response"] == "990v6 is the one — US-made, built right."


@pytest.mark.asyncio
async def test_persona_response_normal_finish_not_trimmed():
    """The cleanup must NOT run on normal end_turn responses — only on
    max_tokens truncations. A complete response that happens to end without
    terminal punctuation (rare, but possible) should pass through unchanged."""
    from services.llm.persona_client import PersonaClient

    pc = PersonaClient(task="persona_response")
    if pc.provider != "anthropic":
        pytest.skip(f"on Anthropic path only (got {pc.provider})")

    async def fake_create(**kwargs):
        r = MagicMock()
        r.stop_reason = "end_turn"  # normal completion
        block = MagicMock()
        block.text = "990v6 is the one — US-made, built right. The 2002r is fine too no punctuation"
        r.content = [block]
        r.usage = None
        return r

    pc._client.messages.create = fake_create
    result = await pc.analyze_with_text_async(prompt="x", system_message="y")
    assert result["response"].endswith("no punctuation"), (
        f"end_turn responses must pass through unchanged; got {result['response']!r}"
    )


@pytest.mark.asyncio
async def test_bypass_response_ceiling_lets_commerce_budget_through():
    """R4 Pass 3 (Problem 9) — commerce product narration sizes its own budget
    per requested item count (320 for 5 picks) and enforces density in-prompt.
    bypass_response_ceiling=True must let that 320 reach the LLM instead of the
    150 coaching ceiling clipping the last pick. Default (no flag) still caps."""
    from services.llm.persona_client import PersonaClient

    pc = PersonaClient(task="persona_response")
    if pc.provider != "anthropic":
        pytest.skip(f"ceiling is on the Anthropic path only (got {pc.provider})")

    captured: dict = {}

    async def fake_create(**kwargs):
        captured.update(kwargs)
        return _make_mock_response()

    pc._client.messages.create = fake_create

    # Default: 320 is clamped to the 150 ceiling.
    await pc.analyze_with_text_async(prompt="x", system_message="y", max_tokens=320)
    assert captured["max_tokens"] == 150, f"default should clamp 320 → 150; got {captured['max_tokens']}"

    # Bypass: the caller's 320 is honored.
    await pc.analyze_with_text_async(prompt="x", system_message="y", max_tokens=320, bypass_response_ceiling=True)
    assert captured["max_tokens"] == 320, (
        f"bypass_response_ceiling should honor caller's 320; got {captured['max_tokens']}"
    )


@pytest.mark.asyncio
async def test_other_tasks_get_their_full_max_tokens_budget():
    """coaching_read, taste extraction, distillation etc. need longer outputs.
    The ceiling is task-scoped — they must not be capped."""
    from services.llm.persona_client import PersonaClient

    pc = PersonaClient(task="coaching_read")
    if pc.provider != "anthropic":
        pytest.skip(f"ceiling is on the Anthropic path only (got {pc.provider})")

    captured: dict = {}

    async def fake_create(**kwargs):
        captured.update(kwargs)
        return _make_mock_response()

    pc._client.messages.create = fake_create

    await pc.analyze_with_text_async(prompt="x", system_message="y", max_tokens=500)
    assert captured["max_tokens"] == 500
