"""R2 — the bridge must not promise a read that has already failed.

FOUND BY THE CANARY, on the box, and it is the mechanism behind a wave finding nobody had
explained: `nonfashion_pet` and `photo_junk` "stall both turns, never terminal".

    T1  [PHOTO notes screenshot]  "One sec, looking at this now."     <- bridge, read in flight
        ... the reasoner REFUSES the frame ...
    T2  "is that a good look"     "Let me take a closer look."        <- bridge again
    T3  "hang on that's my notes app"  "Ha, no rush — take your time."

The routing was CORRECT the whole time -- `[CARD-GATE] look_forbids_claims · not_clothing` fires,
so `ReasonerRefusal` survived, `classify_look` returned NOT_CLOTHING and the repair line existed.
It was simply never spoken. The 1a/1b/1c fixes were necessary and not sufficient: the state was
right and the conversation never asked for it.

WHY THE BRIDGE WAS UNGATED, AND WHY THAT WAS RIGHT UNTIL NOW. Its own comment says the templates
"carry no claim to gate". True while a read is PENDING -- "Let me take a closer look" promises
something still coming. It stops being true once the read has failed, at which point the same
sentence asserts she is looking at something she has already given up on.
"""

from __future__ import annotations

import pytest

from controller.handlers.rating_handlers import _look_repair
from controller.look_state import LookState


class _State:
    def __init__(self, look_state=None):
        self.look_state = look_state
        self.flow = None

    def set_flow(self, flow):
        self.flow = flow


class _Handler:
    """`_camera_partial_read_warm` bound to a bare state. It touches nothing else on the
    controller, and constructing a real one reaches the DB pool."""

    def __init__(self, look_state=None):
        from controller.handlers.rating_handlers import RatingHandlersMixin

        self.state = _State(look_state)
        self._camera_partial_read_warm = RatingHandlersMixin._camera_partial_read_warm.__get__(self)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state,expected_fragment",
    [
        (LookState.NOT_CLOTHING, "not seeing an outfit here"),
        (LookState.INVALID_MODEL_OUTPUT, "couldn't read it"),
        (LookState.LOW_QUALITY_IMAGE, "can't see it yet"),
    ],
)
async def test_a_failed_look_speaks_the_repair_instead_of_a_bridge(state, expected_fragment):
    out = await _Handler(state)._camera_partial_read_warm("how's this", "brunch", False)
    assert expected_fragment in out["response"].lower(), out["response"]
    assert "closer look" not in out["response"].lower()


@pytest.mark.asyncio
async def test_a_read_still_in_flight_still_gets_its_bridge():
    """THE FALSIFIER, and the whole reason the bridge exists. On turn 1 `look_state` is unset, the
    read is genuinely running, and a 0ms transitional phrase is the right answer -- gating it
    would trade a stall for a second of dead air on every camera turn."""
    out = await _Handler(None)._camera_partial_read_warm("how's this", "brunch", False)
    assert out["data"]["partial_read"] is True
    assert "look" in out["response"].lower() or "sec" in out["response"].lower()


@pytest.mark.asyncio
async def test_a_successful_read_still_gets_its_bridge():
    """`may_claim_outfit` is true for a good read, so `_look_repair` returns "" and nothing
    changes on the path that was already working."""
    out = await _Handler(LookState.SUCCESSFUL_OBSERVATION)._camera_partial_read_warm("hi", "brunch", False)
    assert out["data"]["deep_scoring_pending"] is True


def test_the_helper_is_silent_when_a_verdict_is_allowed():
    assert _look_repair(_State(None)) == ""
    assert _look_repair(_State(LookState.SUCCESSFUL_OBSERVATION)) == ""
    assert _look_repair(_State(LookState.NOT_CLOTHING)) != ""
