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
    # Phrasing-discipline tier: a HEARD wardrobe item is hedged, never possessive.
    #
    # This used to assert the hedge example lived in _MEMORY_USAGE_FEWSHOT. The few-shot was later
    # narrowed to the deny/invent-history pair and the hedge moved to the coaching system prompt,
    # so the assertion had been failing ever since — pinning a location, not the principle. It now
    # asserts the PRINCIPLE, where it actually lives. (Deleting it instead would have silently
    # dropped coverage of a stated product rule: heard items get hedged, seen/bought don't.)
    from prompts.eura_coaching_system import EURA_COACHING_PROMPT

    low = EURA_COACHING_PROMPT.lower()
    assert "i think you mentioned" in low  # the hedge phrasing itself
    assert "every conversational item in your response gets hedged" in low  # the hard rule
    # And the few-shot must never model the possessive form on a merely-heard item.
    assert "your brown leather jacket" not in _MEMORY_USAGE_FEWSHOT.lower()


def test_memory_failure_modes_have_anchored_pairs():
    # Each failure mode the few-shot fixes is a distinct scenario-anchored wrong/right section.
    # The old PRIOR-SESSION CALLBACK / RE-ASK sections were folded into these two when the
    # few-shot was rewritten; asserting them kept this red.
    assert "DENY HISTORY" in _MEMORY_USAGE_FEWSHOT
    assert "INVENT HISTORY" in _MEMORY_USAGE_FEWSHOT
