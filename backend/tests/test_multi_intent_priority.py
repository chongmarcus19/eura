"""
2026-05-27 — Fix 2 regression coverage: multi-intent → single-intent routing.

When the classifier returns 2+ intents (e.g. ['small_talk', 'fashion_question']),
the controller must pre-pick the fashion-relevant one as primary and reorder
the intents list so handler execution + FSM transition + flow recovery all
see the primary at index 0. The full list stays intact for analytics
(taste extraction, memory writes, [PIPELINE] logging).

The combiner call path must be dead — no more 3-LLM-call / 7-8s detours.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# backend/ on sys.path
sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.mira_controller import _FASHION_PRIORITY_INTENTS

# ---------------------------------------------------------------------------
# Priority constant — every taxonomy intent that owns a fashion turn must be
# in the set, or it would lose to a co-classified small_talk / general_chat.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "intent",
    [
        "fashion_question",
        "celebrity_style",
        "accessory_question",
        "brand_preference",
        "suggest_improvements",
        "coaching_read",
        "rate_outfit",
        "analyze_outfit",
        "find_complementary",
        "scent_question",
        "grooming_question",
    ],
)
def test_fashion_priority_set_includes_known_fashion_intent(intent):
    assert intent in _FASHION_PRIORITY_INTENTS, (
        f"{intent} must be in _FASHION_PRIORITY_INTENTS or it would lose to a co-classified small_talk / general_chat"
    )


@pytest.mark.parametrize("intent", ["small_talk", "general_chat", "unclear"])
def test_fashion_priority_set_excludes_conversational_intents(intent):
    assert intent not in _FASHION_PRIORITY_INTENTS, (
        f"{intent} must NOT be in _FASHION_PRIORITY_INTENTS — Fix 2 prefers "
        f"fashion intents over conversational ones; if {intent} were in the "
        f"set the reorder would be a no-op"
    )


# ---------------------------------------------------------------------------
# Reorder logic — extracted as a pure-function replica matching the inline
# block in mira_controller.process_user_request. Pinning the algorithm here
# means a refactor of the inline block has a test that breaks if the semantics
# drift.
# ---------------------------------------------------------------------------


def _reorder(intents, *, frame_stale=False):
    """The REAL resolver (Round 2 extracted it from the inline block, so there is no replica to
    drift). `frame_stale=False` — a frame held — is the pre-Round-2 behaviour these tests pin."""
    from controller.mira_controller import _resolve_primary_intent

    return _resolve_primary_intent(intents, frame_stale=frame_stale)[0]


# Round 2 (P4 seam 6) — prod 2026-09-10: a text request for nicer, more upscale shirts
# classified ['shop_for_item', 'suggest_improvements'], fashion priority promoted
# suggest_improvements, and with no frame that reroutes to fashion_question — no search.


@pytest.mark.parametrize(
    "order", [["shop_for_item", "suggest_improvements"], ["suggest_improvements", "shop_for_item"]]
)
def test_without_a_frame_the_shop_request_is_the_primary(order):
    out = _reorder([{"intent": n, "params": {}} for n in order], frame_stale=True)
    assert out[0]["intent"] == "shop_for_item"
    assert sorted(d["intent"] for d in out) == sorted(order), "the full list stays intact"


def test_with_a_frame_held_fashion_priority_still_wins():
    """A frame in hand means there IS a look to improve — the pre-Round-2 rule stands."""
    out = _reorder([{"intent": "shop_for_item"}, {"intent": "suggest_improvements"}], frame_stale=False)
    assert out[0]["intent"] == "suggest_improvements"


def test_the_controller_uses_the_resolver():
    src = Path(__file__).parent.parent.joinpath("controller/mira_controller.py").read_text()
    assert "_resolve_primary_intent(intents, frame_stale=self.state.is_frame_stale())" in src


def _i(name):
    return {"intent": name, "params": {}}


def test_reorder_promotes_fashion_intent_to_index_zero():
    """The canonical case from the task: small_talk + fashion_question →
    fashion_question wins."""
    out = _reorder([_i("small_talk"), _i("fashion_question")])
    assert [d["intent"] for d in out] == ["fashion_question", "small_talk"]


def test_reorder_no_op_when_fashion_already_first():
    out = _reorder([_i("fashion_question"), _i("small_talk")])
    assert [d["intent"] for d in out] == ["fashion_question", "small_talk"]


def test_reorder_no_op_when_no_fashion_intent_present():
    out = _reorder([_i("small_talk"), _i("general_chat")])
    assert [d["intent"] for d in out] == ["small_talk", "general_chat"]


def test_reorder_preserves_analyze_outfit_for_fsm_transition():
    """The task asks specifically: 'the analyze_outfit handler transitions to
    flow=rating — make sure this still fires when analyze_outfit is the primary
    intent in a multi-intent result.' Verifies analyze_outfit reaches index 0
    so the FSM transition (which reads intents[0]) still triggers RATING."""
    out = _reorder([_i("small_talk"), _i("analyze_outfit")])
    assert out[0]["intent"] == "analyze_outfit"


def test_reorder_keeps_full_list_for_analytics():
    """The task: 'still log count=2 and both intents for analytics'. The full
    list must be preserved (no de-dup, no drop) so downstream taste/memory
    extraction sees what the classifier originally returned."""
    out = _reorder([_i("small_talk"), _i("fashion_question")])
    assert len(out) == 2
    assert {d["intent"] for d in out} == {"small_talk", "fashion_question"}


def test_reorder_single_intent_is_passthrough():
    out = _reorder([_i("fashion_question")])
    assert [d["intent"] for d in out] == ["fashion_question"]


def test_reorder_empty_list_is_passthrough():
    assert _reorder([]) == []


def test_reorder_first_fashion_wins_on_multiple_fashion_intents():
    """Tie-break: classifier order wins among fashion candidates. Important
    because reordering would otherwise destabilize the per-turn intent log."""
    out = _reorder([_i("small_talk"), _i("fashion_question"), _i("accessory_question")])
    assert out[0]["intent"] == "fashion_question"
