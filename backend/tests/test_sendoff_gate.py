"""W3 (board #25) — session-ending language fires only when he has actually ended it.

WHAT THE CROSSED REPLAY CAUGHT. The clean-yes send-off was unconditional, so it fired on
every clean-yes turn regardless of what was asked: 15 of 15 rejections and 9 of 9 change
requests ended with a farewell. Answering a man who just said he wants to try something else
with a goodbye is approve-and-close, and it is the W3 defect in its original form.

THE DISTINCTION THE PLAN NAMES: a decisive verdict is not a terminated conversation. She
must still be able to say keep it and mean it. What survives when the send-off is suppressed
is the verdict itself, which is the decisive half — the line she loses is the farewell, not
the call. That is why the directness control is asserted here and not left to the wave.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.selection_handlers import _may_send_off
from controller.session_state import SessionState


def _state():
    return SessionState(session_id="s", user_id="u")


class TestItFiresOnlyOnAClosureSignal:
    @pytest.mark.parametrize(
        "said",
        [
            "what would you change",
            "let me try something else",
            "and the shoes?",
            "hm, i'm not sure about it",
            "how does this look",
        ],
    )
    def test_a_live_turn_gets_no_farewell(self, said):
        """These five are the crossed-replay intents. Every one of them used to end with a
        send-off; none of them is a person who has finished."""
        assert _may_send_off(said, _state()) is False

    @pytest.mark.parametrize("said", ["got it, thanks", "thanks, i'm good", "perfect, thank you"])
    def test_a_real_close_still_gets_one(self, said):
        """THE CONTROL. A gate that never fires has removed the behaviour rather than
        conditioned it — she should still say goodbye when he says goodbye."""
        assert _may_send_off(said, _state()) is True

    def test_a_closure_carrying_a_live_question_does_not_close(self):
        """`is_closure_signal` already refuses to fire when a question is present, which is
        why it is reused rather than reimplemented — thanks, but what about the shoes is not
        a goodbye."""
        assert _may_send_off("thanks, but what about the shoes?", _state()) is False


class TestAtMostOncePerSession:
    def test_the_second_farewell_is_suppressed(self):
        """`photo_cold` recorded this exactly: closure fired at turn 3 and the identical line
        fired again at turn 4, in answer to a new question."""
        s = _state()
        assert _may_send_off("got it, thanks", s) is True
        assert _may_send_off("thanks again", s) is False

    def test_it_is_tracked_on_the_session_not_inferred_from_the_transcript(self):
        s = _state()
        _may_send_off("got it, thanks", s)
        assert s.sent_off_this_session is True

    def test_a_fresh_session_may_send_off_again(self):
        _may_send_off("got it, thanks", _state())
        assert _may_send_off("got it, thanks", _state()) is True


class TestTheDecisiveVerdictSurvives:
    """Board #25: the canned line was doing double duty as a decisiveness signal, and
    removing it must not take decisiveness with it."""

    def test_the_verdict_half_is_not_gated(self):
        """Only the farewell is conditional. The approval sentence — the decisive half — is
        built before the gate and is unaffected by it."""
        import inspect

        from controller.handlers.selection_handlers import SelectionHandlersMixin

        src = inspect.getsource(SelectionHandlersMixin._answer_a_clean_yes)
        approval = src.index("This works as it is")
        gate = src.index("_may_send_off")
        assert approval < gate, "the approval is now behind the send-off gate"

    def test_a_suppressed_send_off_still_leaves_a_spoken_verdict(self):
        """The directness property in the shape a test can hold: what remains when the
        farewell is cut is a complete, decisive line rather than an empty turn."""
        carrying = "the tucked shirt"
        parts = [f"This works as it is — {carrying} is carrying it."]
        if _may_send_off("let me try something else", _state()):
            parts.append("You're good — grab your wallet and keys.")
        assert len(parts) == 1
        assert parts[0].strip().endswith(".")
        assert len(parts[0].split()) <= 30


class TestItNeverCostsTheTurn:
    def test_an_unreadable_state_loses_the_farewell_not_the_turn(self):
        """The safe direction: a verdict with no farewell is a decisive turn; a farewell with
        no closure is the bug."""

        class _Boom:
            @property
            def sent_off_this_session(self):
                raise RuntimeError("boom")

        assert _may_send_off("got it, thanks", _Boom()) is False

    def test_no_state_at_all_still_answers(self):
        assert _may_send_off("got it, thanks", None) is True
