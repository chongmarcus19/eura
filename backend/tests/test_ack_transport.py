"""The thinking-ack gate and transport.

The gate's whole job is a taste judgement the user stated before any code existed: an ack
must cover a real wait and must NOT fire on "hi". Both halves are tested, because getting
the second one wrong introduces a defect that did not exist before the feature.

Run:  cd backend && pytest tests/test_ack_transport.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.ack_transport import (
    _SUBSTANTIVE_INTENTS,
    deliver_ack,
    fire_ack,
    should_ack,
    voice_logical_turn_id,
)

# ---------------------------------------------------------------------------
# should_ack — the taste gate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("intent", ["fashion_question", "check_compatibility", "accessory_question"])
def test_a_substantive_turn_gets_an_ack(intent):
    """These are the turns measured at ~5s. They are what the feature exists for."""
    assert should_ack(intent) is True


def test_a_shop_turn_gets_a_visual_only_processing_signal():
    """Slow narration must move the phone out of listening without adding another spoken beat."""
    sender, sent = _recorder()

    assert asyncio.run(deliver_ack(sender, "shop_for_item")) is True
    assert sent == [("processing_started", {"intent": "shop_for_item"})]


@pytest.mark.parametrize("intent", ["general_chat", "small_talk", "unclear", "clarification_response"])
def test_a_trivial_turn_never_gets_an_ack(intent):
    """ "It shouldn't kick in if I'm just saying hi" — the constraint the user set. A filler
    over a greeting reads as her stalling over nothing, and these intents are also the ones
    the classifier's fast paths catch, so the turn was never slow to begin with."""
    assert should_ack(intent) is False


def test_the_gate_reuses_the_knowledge_layer_intent_set():
    """Not a second hand-maintained list. A turn that fires the fashion knowledge layer is by
    definition a substantive styling turn, and reusing that set means the two cannot drift."""
    from services.fashion.knowledge_selector import _KNOWLEDGE_INTENTS

    assert _SUBSTANTIVE_INTENTS == _KNOWLEDGE_INTENTS
    assert "general_chat" not in _SUBSTANTIVE_INTENTS
    assert "fashion_question" in _SUBSTANTIVE_INTENTS


def test_the_intent_set_is_not_empty():
    """W12 — THE SILENT-OFF FAILURE MODE, and it is the one that reaches TestFlight.

    `ack_transport` imports `_KNOWLEDGE_INTENTS` inside a try and degrades to `frozenset()` on
    any ImportError. That is the right call for a fire-and-forget path -- a broken import must
    not cost a coaching turn -- but the consequence is that the thinking ack goes SILENTLY OFF
    for every intent, with one warning line, and every assertion in this file above still passes
    because they check membership in a set that is legitimately empty.

    The report could not establish whether a photo turn is 20 seconds of silence. It would be,
    exactly like this, and the only visible symptom is an ack that never plays -- which nobody
    notices in a text harness and every user notices on a phone.

    So: the set has to have members. Cheap, and it is the difference between "the ack is off
    because this intent is trivial" and "the ack is off because an import moved".
    """
    assert _SUBSTANTIVE_INTENTS, (
        "ack_transport degraded to an empty intent set — the knowledge-layer import failed and "
        "the thinking ack is silently off for every turn"
    )
    assert len(_SUBSTANTIVE_INTENTS) >= 5


def test_an_unknown_intent_defaults_to_no_ack():
    """DEFAULTS FALSE, opposite to most gates here, and the asymmetry follows the cost: a
    missing ack is today's silence (survivable); a spurious one is a NEW noise defect."""
    assert should_ack("some_intent_invented_next_quarter") is False
    assert should_ack(None) is False
    assert should_ack("") is False


def test_the_first_substantive_turn_gets_an_ack_too():
    """THE BUG THIS PINS, found by running a real session rather than by reading the gate.

    An earlier version suppressed the session's first substantive turn, to avoid colliding with
    her greeting. But `_history_has_substantive_intent` is also false AFTER a greeting, so the
    suppressed turn was always the user's first real question — measured at 9,641ms against a
    5,171ms median. The longest wait in the session was the one deliberately left uncovered.

    The collision guard lives on the phone, where it can actually see whether she is speaking
    (`canPlayAck` refuses while agentState === "speaking"). One guard, in the place that knows."""
    assert should_ack("fashion_question", prior_substantive_turn=False) is True
    assert should_ack("fashion_question", prior_substantive_turn=True) is True


# ---------------------------------------------------------------------------
# deliver_ack / fire_ack — the transport
# ---------------------------------------------------------------------------


def _recorder():
    sent: list[tuple[str, dict]] = []

    async def sender(frame_type: str, payload: dict) -> bool:
        sent.append((frame_type, payload))
        return True

    return sender, sent


def test_deliver_sends_one_frame_of_the_expected_shape():
    sender, sent = _recorder()

    assert asyncio.run(deliver_ack(sender, "fashion_question")) is True
    assert sent == [("thinking_ack", {"intent": "fashion_question"})]


def test_voice_turn_identity_is_forwarded_for_revision_deduplication():
    sender, sent = _recorder()
    token = voice_logical_turn_id.set("hume-chat:75")
    try:
        assert asyncio.run(deliver_ack(sender, "fashion_question")) is True
    finally:
        voice_logical_turn_id.reset(token)
    assert sent == [
        ("thinking_ack", {"intent": "fashion_question", "turn_id": "hume-chat:75"})
    ]


def test_deliver_sends_nothing_for_a_trivial_intent():
    sender, sent = _recorder()

    assert asyncio.run(deliver_ack(sender, "general_chat")) is False
    assert sent == [], "the gate must run BEFORE the transport, not after"


def test_no_sender_is_not_a_failure():
    """A sim, or the text door — there is no sidecar to speak into. Returning False rather
    than raising mirrors settle_camera_invoke: 'no phone was listening' is an outcome."""
    assert asyncio.run(deliver_ack(None, "fashion_question")) is False


def test_a_throwing_transport_never_costs_the_turn():
    """This runs inside the coaching path with the user waiting. Trading a long silence for
    a failed turn is the wrong direction on every axis the feature exists to improve."""

    async def boom(frame_type, payload):
        raise RuntimeError("sidecar went away mid-turn")

    assert asyncio.run(deliver_ack(boom, "fashion_question")) is False


def test_a_sender_that_reports_no_listener_is_reported_honestly():
    async def nobody_listening(frame_type, payload):
        return False

    assert asyncio.run(deliver_ack(nobody_listening, "fashion_question")) is False


def test_fire_returns_a_task_the_caller_can_hold():
    """asyncio holds only a WEAK reference to a bare create_task, so an un-held task can be
    collected mid-flight — the controller keeps _pending_bg_tasks for exactly this reason.
    Returning the task is what lets the caller comply."""
    sender, sent = _recorder()

    async def run():
        task = fire_ack(sender, "fashion_question")
        assert task is not None
        await task
        return sent

    assert asyncio.run(run()) == [("thinking_ack", {"intent": "fashion_question"})]


def test_fire_returns_none_without_scheduling_anything_when_gated_out():
    """No task at all on a trivial turn — not a task that resolves to False. A scheduled
    no-op still costs a loop tick on every greeting."""
    sender, sent = _recorder()

    async def run():
        return fire_ack(sender, "general_chat")

    assert asyncio.run(run()) is None
    assert sent == []
