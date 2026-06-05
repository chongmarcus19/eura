"""Unit tests for the Round 4 Step 1B memory-usage few-shot (_MEMORY_USAGE_FEWSHOT).

The few-shot is a scenario-anchored wrong/right block appended to the coaching
prompt's volatile tail, GATED on context-present so a cold turn-1 can't prime
fabrication. These tests pin the wiring (no LLM): the sentinel-coupling invariant,
the gate predicate's per-key precision, the placement (after GROUNDED SPECIFICS,
before brevity — brevity stays last), and the highest-severity content invariants
(over-correction guard pair + conversational-item hedge). The behavioral effect
(model actually uses in-context memory, stops denying shared history) is graded
live via the MCP harness fixtures A/B/D/Reg-1/Reg-1b — see EURA_ROUND_4_ITERATION_PLAN.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from controller.eura_persona import (  # noqa: E402
    _MEMORY_FEWSHOT_SENTINEL,
    _MEMORY_USAGE_FEWSHOT,
    get_system_prompt,
)

_MEMORY_KEYS = ("recent_sessions", "recalled_sessions", "wardrobe_knowledge", "recent_conversation")


def _ctx(intent="fashion_question", modality="voice", **mem):
    """Coaching context with all memory keys empty by default; override per test."""
    base = {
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
        "recalled_sessions": [],
        "taste_ledger": "empty",
        "recent_conversation": "",
        "_primary_intent": intent,
        "_prior_substantive_turn": False,
    }
    base.update(mem)
    return base


# --------------------------------------------------------------------------- #
# Sentinel-coupling invariant (single source of truth)                        #
# --------------------------------------------------------------------------- #


def test_sentinel_is_the_blocks_first_line():
    # If the block's opening line is reworded away from the constant, the
    # diagnostics.prompt_snapshot substring check silently goes False and every
    # 1B fixture reads as a gate-misfire. This invariant is the whole point of the
    # shared constant — pin it.
    assert _MEMORY_USAGE_FEWSHOT.startswith(_MEMORY_FEWSHOT_SENTINEL)


# --------------------------------------------------------------------------- #
# Gate predicate — per-key precision (the structural over-correction guard)    #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "key,value",
    [
        ("recent_sessions", [{"occasion": "dinner", "items_worn": ["navy blazer"], "outcome": "great"}]),
        ("recalled_sessions", [{"occasion": "interview", "items_worn": ["grey suit"], "outcome": "nailed it"}]),
        ("wardrobe_knowledge", [{"text": "brown leather jacket", "source": "conversational"}]),
        ("recent_conversation", "User: hey\nEura: hi"),
    ],
)
def test_gate_fires_on_each_memory_key_alone(key, value):
    # Any single non-empty memory key is enough to append the few-shot.
    p = get_system_prompt("general_chat", "voice", coaching_context=_ctx(**{key: value}))
    assert _MEMORY_FEWSHOT_SENTINEL in p


def test_gate_omits_on_cold_context():
    # All four memory keys empty (cold turn-1) → block must NOT append, so it can't
    # prime fabrication. The cached tier2_attempted block owns empty-recall here.
    p = get_system_prompt("general_chat", "voice", coaching_context=_ctx())
    assert _MEMORY_FEWSHOT_SENTINEL not in p


def test_gate_omits_when_keys_present_but_all_falsy():
    # Defensive: present-but-empty values (the real shape from _build_coaching_context
    # on a first turn) are falsy and must not trip the gate.
    ctx = _ctx(recent_sessions=[], recalled_sessions=[], wardrobe_knowledge=[], recent_conversation="")
    assert _MEMORY_FEWSHOT_SENTINEL not in get_system_prompt("general_chat", "voice", coaching_context=ctx)


# --------------------------------------------------------------------------- #
# Placement — block in the volatile tail, brevity stays last                   #
# --------------------------------------------------------------------------- #


def test_block_lands_after_grounded_specifics_and_before_brevity():
    # The design rests on brevity remaining the final (most-obeyed) directive. The
    # few-shot must sit AFTER GROUNDED SPECIFICS and BEFORE the brevity cap.
    ctx = _ctx(recent_sessions=[{"occasion": "dinner", "outcome": "great"}])  # voice + substantive → brevity appended
    p = get_system_prompt("fashion_question", "voice", coaching_context=ctx)
    grounded_i = p.find("GROUNDED SPECIFICS")
    sentinel_i = p.find(_MEMORY_FEWSHOT_SENTINEL)
    brevity_i = p.find("RESPONSE LENGTH (this turn, strict)")
    assert grounded_i != -1 and sentinel_i != -1 and brevity_i != -1
    assert grounded_i < sentinel_i < brevity_i


# --------------------------------------------------------------------------- #
# Content invariants — highest-severity behaviors from the plan                #
# --------------------------------------------------------------------------- #


def test_overcorrection_guard_pair_present_and_tier2_aligned():
    # The "don't invent history that isn't there" pair is the wording half of the
    # over-correction guard; its Do: line must stay verbatim-aligned with the cached
    # tier2_attempted phrasing so the tail reinforces (never contradicts) the body.
    low = _MEMORY_USAGE_FEWSHOT.lower()
    assert "don't invent" in low  # explicit no-fabrication instruction
    assert "done that one together yet" in low  # tier2_attempted-aligned honest deferral
    assert "put one together now" in low


def test_conversational_item_stays_hedged_not_possessive():
    # Phrasing-discipline tier: the conversational wardrobe item (brown leather
    # jacket) is hedged, never "your brown leather jacket". Pins the graded-confidence
    # requirement the few-shot must not flatten.
    low = _MEMORY_USAGE_FEWSHOT.lower()
    assert "you've talked about" in low  # hedge present
    assert "your brown leather jacket" not in low  # never possessive on a conversational item


def test_all_three_failure_modes_have_anchored_pairs():
    # Each failure mode the few-shot fixes is a distinct scenario-anchored section.
    assert "PRIOR-SESSION CALLBACK" in _MEMORY_USAGE_FEWSHOT
    assert "RE-ASK" in _MEMORY_USAGE_FEWSHOT
    assert "DENY HISTORY" in _MEMORY_USAGE_FEWSHOT
    assert "INVENT HISTORY" in _MEMORY_USAGE_FEWSHOT
