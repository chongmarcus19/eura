"""Unit tests for the A4 brevity wiring (generation-side length control).

Covers the three new pieces with no LLM / no DB:
  - eura_persona._brevity_directive — the tier decision (intent x modality x position)
  - mira_controller._history_has_substantive_intent — the position signal
  - eura_persona.get_system_prompt — the integration (directive actually lands in
    the prompt, keyed off _primary_intent / _prior_substantive_turn from the dict)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from controller.eura_persona import (  # noqa: E402
    _BREVITY_ROOMY,
    _BREVITY_TIGHT,
    _brevity_directive,
    get_system_prompt,
)
from controller.mira_controller import _history_has_substantive_intent  # noqa: E402

SUBSTANTIVE = ["celebrity_style", "fashion_question", "venue_dress_code", "grooming_question", "accessory_question"]
NON_SUBSTANTIVE = ["small_talk", "general_chat", "weather_check", "rate_outfit", "analyze_outfit", None]


# --------------------------------------------------------------------------- #
# _brevity_directive — tier decision
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("intent", SUBSTANTIVE)
def test_first_substantive_voice_is_roomy(intent):
    assert _brevity_directive(intent, "voice", prior_substantive=False) == _BREVITY_ROOMY


@pytest.mark.parametrize("intent", SUBSTANTIVE)
def test_later_substantive_voice_is_tight(intent):
    assert _brevity_directive(intent, "voice", prior_substantive=True) == _BREVITY_TIGHT


@pytest.mark.parametrize("intent", NON_SUBSTANTIVE)
def test_non_substantive_voice_returns_empty(intent):
    assert _brevity_directive(intent, "voice", prior_substantive=False) == ""
    assert _brevity_directive(intent, "voice", prior_substantive=True) == ""


@pytest.mark.parametrize("intent", SUBSTANTIVE)
def test_text_mode_returns_empty(intent):
    # text mode is owned by TEXT MODE DENSITY, not this directive
    assert _brevity_directive(intent, "text", prior_substantive=False) == ""


def test_missing_position_signal_defaults_to_tight():
    # a missing _prior_substantive_turn must NOT over-grant the roomy cap
    assert _brevity_directive("fashion_question", "voice") == _BREVITY_TIGHT


def test_roomy_and_tight_are_distinct_and_different_caps():
    assert _BREVITY_ROOMY != _BREVITY_TIGHT
    assert "65" in _BREVITY_ROOMY and "35" in _BREVITY_TIGHT


# --------------------------------------------------------------------------- #
# _history_has_substantive_intent — position signal
# --------------------------------------------------------------------------- #
def test_history_none_or_empty_is_false():
    assert _history_has_substantive_intent(None) is False
    assert _history_has_substantive_intent([]) is False


def test_history_only_non_substantive_is_false():
    h = [{"intents": ["small_talk"]}, {"intents": ["general_chat", "weather_check"]}]
    assert _history_has_substantive_intent(h) is False


def test_history_with_substantive_is_true():
    h = [{"intents": ["small_talk"]}, {"intents": ["fashion_question"]}]
    assert _history_has_substantive_intent(h) is True


def test_history_tolerates_missing_or_null_intents():
    h = [{}, {"intents": None}, {"user": "hi"}]
    assert _history_has_substantive_intent(h) is False


# --------------------------------------------------------------------------- #
# get_system_prompt — integration (dict-driven, no LLM/DB)
# --------------------------------------------------------------------------- #
def _ctx(primary_intent, prior_substantive, modality="voice"):
    return {
        "transcript": "test",
        "modality": modality,
        "current_state": "idle",
        "taste_identity": {},
        "camera_active": False,
        "occasion": None,
        "weather": None,
        "current_season": "unknown",
        "user_color_season": None,
        "cv_output": [],
        "aesthetic_fingerprint": {},
        "escalation_offered": [],
        "escalation_declined": [],
        "items_mentioned_this_session": [],
        "decisions_made": [],
        "open_questions": [],
        "wardrobe_knowledge": [],
        "known_facts": {},
        "recent_sessions": [],
        "taste_ledger": "empty",
        "recent_conversation": "",
        "_primary_intent": primary_intent,
        "_prior_substantive_turn": prior_substantive,
    }


def test_get_system_prompt_first_substantive_appends_roomy():
    # handler mislabels celebrity_style as general_chat — must still tier off _primary_intent
    p = get_system_prompt("general_chat", "voice", coaching_context=_ctx("celebrity_style", False))
    assert _BREVITY_ROOMY in p
    assert _BREVITY_TIGHT not in p


def test_get_system_prompt_later_substantive_appends_tight():
    p = get_system_prompt("general_chat", "voice", coaching_context=_ctx("celebrity_style", True))
    assert _BREVITY_TIGHT in p
    assert _BREVITY_ROOMY not in p


def test_get_system_prompt_small_talk_no_directive():
    p = get_system_prompt("small_talk", "voice", coaching_context=_ctx("small_talk", False))
    assert _BREVITY_ROOMY not in p and _BREVITY_TIGHT not in p


def test_get_system_prompt_text_mode_no_directive():
    p = get_system_prompt("fashion_question", "text", coaching_context=_ctx("fashion_question", False, modality="text"))
    assert _BREVITY_ROOMY not in p and _BREVITY_TIGHT not in p


def test_get_system_prompt_directive_is_in_volatile_tail():
    # the directive must land AFTER the SESSION CONTEXT marker so prefix caching
    # isn't invalidated by per-turn roomy/tight alternation
    p = get_system_prompt("general_chat", "voice", coaching_context=_ctx("celebrity_style", False))
    assert "SESSION CONTEXT" in p
    assert p.index("SESSION CONTEXT") < p.index(_BREVITY_ROOMY)
