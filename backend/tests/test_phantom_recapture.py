"""F7 — he says the view changed and no new frame ever arrived.

RUN 2. "here, better light" was answered "Yeah, that's a good look..." with nothing pinned or
captured. She read the HELD verdict and voiced it as a verdict on a photo that does not exist.

This is the substitution in the one shape D3 cannot see. The coverage on that turn was fine —
it was the coverage of the PREVIOUS frame. Per-entity evidence answers "was this garment seen";
it does not answer "was it seen in the picture he thinks you are looking at".
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import implies_a_new_frame  # noqa: E402
from controller.handlers.rating_handlers import _phantom_recapture_repair  # noqa: E402


class _State:
    def __init__(self, frame: bytes | None = None, claimed: str | None = None):
        self.current_frame = frame
        self.last_claimed_frame_hash = claimed


def _h(b: bytes) -> str:
    return hashlib.md5(b).hexdigest()


class TestThePredicateNeedsBothHalves:
    def test_a_presentation_plus_a_changed_view(self):
        for t in ("here, better light", "how about now", "check this angle", "try again"):
            assert implies_a_new_frame(t), t

    def test_a_presentation_alone_is_ordinary_speech(self):
        for t in ("here you go", "look at this", "how does this look"):
            assert not implies_a_new_frame(t), t

    def test_naming_a_garment_makes_it_a_question_about_that_garment(self):
        """ "how about the shoes instead" matches both patterns and is a focal query. Firing on
        it would have her ask to see when he asked about the shoes — a false repair on a turn
        she could answer, which `scope_covers` calls the worse of the two errors."""
        assert not implies_a_new_frame("how about the shoes instead")
        assert not implies_a_new_frame("what about the jacket now")


class TestTheGateNeedsBothSignals:
    FRAME = b"the-same-pixels"

    def test_run_2s_turn_asks_for_the_new_shot(self):
        state = _State(self.FRAME, _h(self.FRAME))
        out = _phantom_recapture_repair(state, "here, better light")
        assert out and "[LOOK]" in out

    def test_a_genuinely_new_frame_passes_through(self):
        """The control. If it fired whenever the language appeared it would refuse every real
        recapture, which is the behaviour the camera exists for."""
        state = _State(b"different-pixels", _h(self.FRAME))
        assert _phantom_recapture_repair(state, "here, better light") == ""

    def test_an_unchanged_frame_with_ordinary_language_passes_through(self):
        """The ordinary follow-up. Answering from the held read is correct here and is the whole
        point of holding it — this is not the defect."""
        state = _State(self.FRAME, _h(self.FRAME))
        assert _phantom_recapture_repair(state, "what about the shoes") == ""

    def test_nothing_claimed_yet_means_nothing_to_be_stale_against(self):
        state = _State(self.FRAME, None)
        assert _phantom_recapture_repair(state, "here, better light") == ""

    def test_it_never_raises(self):
        class Hostile:
            @property
            def last_claimed_frame_hash(self):
                raise RuntimeError("boom")

        assert _phantom_recapture_repair(Hostile(), "here, better light") == ""
        assert _phantom_recapture_repair(None, "here, better light") == ""


class TestTheStampIsWrittenWhereTheClaimIsMade:
    def test_it_is_stamped_at_the_narration_not_at_the_verdict(self):
        """The verdict may be recomputed, superseded, or never spoken. What this answers is
        "has she already given a read on THESE pixels", so only a turn that actually voices a
        verdict-derived claim may stamp it."""
        src = (Path(__file__).parent.parent / "controller" / "handlers" / "rating_handlers.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "self.state.last_claimed_frame_hash = self._frame_hash()" in code
        assert code.index("_last_narration_used_fork = True") < code.index(
            "last_claimed_frame_hash = self._frame_hash()"
        )

    def test_the_repair_carries_the_marker(self):
        """`asked_to_look_without_marker` logs a CAMERA_MISS when her words ask to see and no
        marker rides along — a repair that asks without it IS that defect."""
        state = _State(b"x", _h(b"x"))
        assert "[LOOK]" in _phantom_recapture_repair(state, "here, better light")
