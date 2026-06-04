"""Unit tests for the Track 2 graceful-degradation hedge (_GROUNDED_SPECIFICS).

The hedge is a standing rule appended to every coaching turn's prompt tail. These
tests pin the wiring (no LLM): the rule is present, targets the *unsure* case (not
"always hedge"), and lands in the volatile tail so prefix caching isn't disturbed.
The behavioral effect (confabulation down on gap turns, covered turns unchanged)
is measured in tests/knowledge_layer/verify_confab_hedge.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from controller.eura_persona import _GROUNDED_SPECIFICS, get_system_prompt  # noqa: E402


def _ctx(intent="fashion_question", modality="voice"):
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
        "_primary_intent": intent,
        "_prior_substantive_turn": False,
    }


def test_constant_targets_unsure_case_not_always_hedge():
    low = _GROUNDED_SPECIFICS.lower()
    assert _GROUNDED_SPECIFICS
    assert "not sure" in low  # "when unsure" framing — the regression guard against over-hedging
    assert "never invent" in low


def test_hedge_appended_on_coaching_turn():
    p = get_system_prompt("general_chat", "voice", coaching_context=_ctx())
    assert "GROUNDED SPECIFICS" in p


def test_hedge_is_standing_rule_in_text_mode_too():
    # correctness rule, not a length rule — applies regardless of modality
    p = get_system_prompt("fashion_question", "text", coaching_context=_ctx(modality="text"))
    assert "GROUNDED SPECIFICS" in p


def test_hedge_lands_in_volatile_tail():
    p = get_system_prompt("general_chat", "voice", coaching_context=_ctx())
    assert "SESSION CONTEXT" in p
    assert p.index("SESSION CONTEXT") < p.index("GROUNDED SPECIFICS")


def test_hedge_coexists_with_a4_brevity():
    # both appends live in the same tail; a substantive first turn gets both
    p = get_system_prompt("general_chat", "voice", coaching_context=_ctx("celebrity_style"))
    assert "GROUNDED SPECIFICS" in p
    assert "RESPONSE LENGTH" in p
