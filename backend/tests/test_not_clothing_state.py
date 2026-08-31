"""A10 — "this is not clothing" is a state, and it was not one.

7 of 7 not-clothing frames failed against 1 of 98 clothing frames. A structural absence wearing
a rate's clothes: no turn in any run has ever NAMED what it was looking at. It stayed invisible
because the refusal arrived as a ten-token empty string and was blamed on max_tokens.

The signal has existed since Phase E (`ReasonerRefusal`). The STATE did not, so every dog and
every forest came out of the same branch as a malformed JSON response -- and got the same copy,
which asks him to send the photo again.
"""

from __future__ import annotations

import pytest

from controller.look_state import (
    LookState,
    classify_look,
    may_claim_outfit,
    repair_line,
)


class TestARefusalIsNotAFailure:
    def test_a_declined_frame_is_its_own_state(self):
        assert classify_look(has_frame=True, reasoner_failed=True, refused=True) is (LookState.NOT_CLOTHING)

    def test_a_real_failure_is_unchanged(self):
        """A caller that does not know about refusals keeps the old behaviour exactly."""
        assert classify_look(has_frame=True, reasoner_failed=True) is (LookState.INVALID_MODEL_OUTPUT)

    def test_no_frame_still_wins(self):
        """Ordering: nothing arrived beats anything about what arrived."""
        assert classify_look(has_frame=False, refused=True) is LookState.NO_IMAGE

    def test_she_may_not_claim_an_outfit_she_was_not_shown(self):
        assert may_claim_outfit(LookState.NOT_CLOTHING) is False


class TestTheCopyDoesNotAskForAnotherDog:
    def test_the_repair_exists(self):
        assert repair_line(LookState.NOT_CLOTHING)

    def test_it_does_not_ask_him_to_send_it_again(self):
        """The four repair lines above it all do, and that is correct for them -- his photo was
        the problem. Here it was not: she looked at a dog. "I couldn't read it, one more?"
        invites a second photo of the dog, which is 7 of 7 of the Phase E not-clothing runs."""
        line = repair_line(LookState.NOT_CLOTHING).lower()
        for ask in ("one more", "show me again", "send it", "couldn't read"):
            assert ask not in line, line

    def test_it_carries_the_camera_marker_like_every_other_repair(self):
        """MY FIRST DRAFT DID NOT, and `test_ask_invariant`'s enumeration of `_REPAIRS` failed
        the moment the line landed -- register entry 12's guard catching a new template that
        was invisible to it, which is exactly what it was built for after the A4 wording ruling.

        The guard was right. "Point it at what you're wearing" is a camera invite: she is not
        asking for the dog again, she is asking for the OUTFIT, which is a different frame and
        the one the product wants."""
        assert "[LOOK]" in repair_line(LookState.NOT_CLOTHING)

    def test_it_is_marked_as_placeholder_copy(self):
        """Every other line in `_REPAIRS` is board-ruled. This one is a slot so the state and the
        route can ship and be measured while Marcus decides the wording (workstream C)."""
        import inspect

        from controller import look_state

        src = inspect.getsource(look_state)
        i = src.index("LookState.NOT_CLOTHING: (")
        assert "PLACEHOLDER COPY" in src[max(0, i - 2600) : i]


class TestTheRefusalPredicate:
    def test_it_recognises_the_refusal_type(self):
        from controller.handlers.rating_handlers import _is_refusal
        from services.reasoner.phases import ReasonerError, ReasonerRefusal

        assert _is_refusal(ReasonerRefusal("declined the frame")) is True
        assert _is_refusal(ReasonerError("missing keys")) is False
        assert _is_refusal(ValueError("something else")) is False

    def test_it_never_raises(self):
        from controller.handlers.rating_handlers import _is_refusal

        assert _is_refusal(Exception("x")) is False
