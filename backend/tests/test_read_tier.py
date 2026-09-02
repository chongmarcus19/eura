"""Item 4 — how sure she may sound about a frame, in three tiers.

RULED AT BOARD #139 AND #141. She should preface that she can only kind of see the photo so he
understands; she should NOT refuse on a slightly lower-quality image; she should correctly
identify when she truly cannot see him. MARGINAL WIDE, UNREADABLE NARROW — refusing a photo he
thinks is fine is worse than coaching from a rough read, because he is standing in a badly-lit
room, which is most rooms.

MEASURED BEFORE IT WAS BUILT (`backend/probes/vision_content_type`, 55 frames, three draws each,
165 of 165 agreement with hand labels):

    real photographs        78 CLEAR, 0 MARGINAL   nobody is prefaced on an ordinary photo
    dimmed 0.20 to 0.03     15 MARGINAL, 6 CLEAR
    blurred past legibility 12 UNREADABLE

THE MARGINAL CELL DID NOT EXIST BEFORE. `look_state.observation_self_reported_failure`'s audit
found `read_confidence: low` on exactly the cells where OBSERVATION returned zero garments and
nowhere else, so "low confidence" and "read nothing" were one cell. Narrowing the `unreadable`
definition split them: a dimmed frame now comes back low-confidence WITH garments correctly named.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.look_state import (  # noqa: E402
    READ_CLEAR,
    READ_MARGINAL,
    READ_UNREADABLE,
    read_tier,
)
from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS, _PROMPT_SECTIONS  # noqa: E402


def _artifact(garments, confidence):
    return {"perception": {"garments": garments, "framing": {"read_confidence": confidence}}}


_TEE = [{"description": "grey t-shirt"}]


class TestTheThreeTiers:
    def test_low_confidence_with_garments_is_marginal(self):
        """The new cell. A dimmed frame reads the pieces and knows it is unsure of them."""
        assert read_tier(_artifact(_TEE, "low")) == READ_MARGINAL

    @pytest.mark.parametrize("confidence", ["high", "medium"])
    def test_high_and_medium_are_both_clear(self, confidence):
        """`medium` sits in CLEAR by ruling (#141): a preface on an ordinary dim photo is worse
        than a slightly uncertain read, and the model already gets cautious on its own."""
        assert read_tier(_artifact(_TEE, confidence)) == READ_CLEAR

    def test_no_garments_is_unreadable_however_confident(self):
        """UNREADABLE is the narrow one and it is not a confidence question: nothing came back."""
        assert read_tier(_artifact([], "low")) == READ_UNREADABLE
        assert read_tier(_artifact([], "high")) == READ_UNREADABLE

    @pytest.mark.parametrize("bad", [None, {}, "artifact", 7, {"perception": None}])
    def test_it_never_raises(self, bad):
        assert read_tier(bad) in (READ_CLEAR, READ_MARGINAL, READ_UNREADABLE)

    def test_a_missing_confidence_field_is_clear_not_marginal(self):
        """An absent field is not a low one. Hedging on a frame that never said it was unsure
        would put a preface on every read from a stage that stopped emitting the field."""
        assert read_tier({"perception": {"garments": _TEE, "framing": {}}}) == READ_CLEAR


class TestTheSectionRendersOnlyOnAMarginalRead:
    #: Read through the dict at call time rather than held as a class attribute: a plain function
    #: stored on a class BINDS, so `self.GATE(ctx)` would pass (self, ctx) and every case here
    #: would fail on arity rather than on behaviour.
    @staticmethod
    def GATE(ctx):
        return _CONDITIONAL_SECTIONS["read_is_marginal"](ctx)

    _READ_TURN = {
        "_primary_intent": "rate_outfit",
        "verdict_frame_hash": "frame-A",
        "current_frame_hash": "frame-A",
    }

    def _ctx(self, garments, confidence, **kw):
        return dict(self._READ_TURN, verdict=_artifact(garments, confidence), **kw)

    def test_it_renders_on_a_low_confidence_read(self):
        assert self.GATE(self._ctx(_TEE, "low"))

    @pytest.mark.parametrize("confidence", ["high", "medium"])
    def test_it_is_silent_on_a_clear_read(self, confidence):
        assert not self.GATE(self._ctx(_TEE, confidence))

    def test_it_is_silent_when_nothing_was_read(self):
        """A hedge on a turn with no read behind it is a hedge about nothing. The UNREADABLE tier
        is `classify_look`'s to route, with board-ruled repair copy of its own."""
        assert not self.GATE(self._ctx([], "low"))

    def test_it_is_silent_on_a_turn_that_is_not_delivering_a_read(self):
        """Same per-turn, frame-hash-checked gate as `verdict_active`: one photo must not put
        every later turn into a hedge about the outfit he showed once."""
        assert not self.GATE(self._ctx(_TEE, "low", _primary_intent="general_chat"))
        assert not self.GATE(self._ctx(_TEE, "low", current_frame_hash="frame-B"))

    @pytest.mark.parametrize("bad", [None, {}, {"verdict": None}])
    def test_the_gate_never_raises(self, bad):
        assert self.GATE(bad) in (True, False)


class TestTheCopySaysWhatWasRuled:
    SECTION = " ".join(_PROMPT_SECTIONS["read_is_marginal"].split())

    def test_it_prefaces_and_then_coaches(self):
        """The ruled shape: an honest clause about how well she can see it, then the attempt.
        Refusing is what this tier exists to prevent."""
        assert "Can't see this super clearly, but from what I can tell" in self.SECTION

    def test_it_forbids_the_refusal_as_a_NOT_example(self):
        assert "I can't really see that. Try a photo with better lighting." in self.SECTION

    def test_it_does_not_reopen_the_ban_on_describing_the_equipment(self):
        """`messy_user_resilience` forbids making the camera or the image the subject of a
        failure sentence. A hedge about her own confidence is not that, and the section says so
        rather than leaving the two rules to collide in the model."""
        assert "not a report on the equipment" in self.SECTION
