"""A2 — does the invocation frame arrive before or after the utterance the verdict answers?

WHY THIS IS A TEST AND NOT A RUN. Board #2 amendment 1: the round's headline latency
number treats `looked` and `spoke` as serial; the approved plan asserted they overlap.
BOTH WERE ASSUMPTIONS. The topology baseline everyone cites measures phase DURATIONS and
is silent on ordering, and the harness cannot settle it either — `verdict_photo` pins the
photo and the utterance to one turn, so a harness run answers "fully blocking" by
construction. The measurement has to exist on the live path, so what can be tested here is
the arithmetic and the wiring: that the stamps are taken, that both orderings are
distinguishable, and that the answer reaches a reader.

Until it lands, neither "13.8s is the wait" nor "the vision path is not the problem" is a
finding. This is the instrument that makes one of them one.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.session_state import SessionState


def _session() -> SessionState:
    return SessionState(session_id="s", user_id="u")


class TestTheStampsAreTaken:
    def test_a_session_with_no_frame_has_nothing_to_say(self):
        """None, not a dict of nulls. "No photo this turn" and "a photo whose ordering we
        failed to measure" are different facts and the caller must be able to tell them
        apart — the same contract `reasoner_ms` uses for its own absence."""
        assert _session().prewarm_ordering(1.0) is None

    def test_landing_a_frame_stamps_its_arrival(self):
        s = _session()
        s.update_frame(b"photo")
        assert s.frame_arrived_at is not None
        assert s.prewarm_ordering(s.frame_arrived_at) == {
            "frame_arrived": True,
            "frame_before_utterance_end_ms": 0,
            "frame_arrived_first": True,
        }

    def test_storing_a_verdict_stamps_the_prewarm_as_complete(self):
        s = _session()
        s.update_frame(b"photo")
        s.set_verdict({"artifact_id": "a"}, frame_hash="h")
        assert s.prewarm_completed_at is not None
        assert s.prewarm_ordering(None)["prewarm_ms"] >= 0

    def test_clearing_a_verdict_is_not_a_completion(self):
        """A clear would otherwise report a prewarm that finished instantly, which is the
        most flattering possible wrong answer to the question being asked."""
        s = _session()
        s.update_frame(b"photo")
        s.set_verdict(None)
        assert s.prewarm_completed_at is None

    def test_a_new_frame_resets_the_previous_prewarm(self):
        """Otherwise the second photo inherits the first photo's completion and reports a
        look that finished before it started."""
        s = _session()
        s.update_frame(b"photo-a")
        s.set_verdict({"artifact_id": "a"}, frame_hash="h")
        s.update_frame(b"photo-b")
        assert s.prewarm_completed_at is None

    def test_clearing_temporary_state_clears_the_stamps_with_the_frame(self):
        s = _session()
        s.update_frame(b"photo")
        s.set_verdict({"artifact_id": "a"}, frame_hash="h")
        s.clear_temporary_state()
        assert s.frame_arrived_at is None and s.prewarm_completed_at is None


class TestBothOrderingsAreDistinguishable:
    """The whole point. A measurement that cannot tell the two apart would settle nothing."""

    def _measured(self, gap_s: float, prewarm_s: float = 12.3) -> dict:
        s = _session()
        s.update_frame(b"photo")
        t0 = s.frame_arrived_at
        s.prewarm_completed_at = t0 + prewarm_s
        return s.prewarm_ordering(t0 + gap_s)

    def test_the_photo_landing_first_reports_time_hidden(self):
        """My hypothesis: the frame arrives while he is still talking, so part of the look
        costs him nothing."""
        out = self._measured(gap_s=4.0)
        assert out["frame_arrived_first"] is True
        assert out["frame_before_utterance_end_ms"] == 4000
        assert out["prewarm_hidden_ms"] == 4000
        assert out["prewarm_hidden_share"] == round(4000 / out["prewarm_ms"], 3)

    def test_the_utterance_landing_first_reports_none_hidden(self):
        """CD's hypothesis: he speaks, she asks to look, the frame lands after — so the
        whole look is on his clock."""
        out = self._measured(gap_s=-2.0)
        assert out["frame_arrived_first"] is False
        assert out["prewarm_hidden_ms"] == 0
        assert out["prewarm_hidden_share"] == 0.0

    def test_the_gap_is_signed_and_never_clamped(self):
        """Clamping to zero would make the two orderings report identically, which is
        exactly the conflation this measurement exists to break."""
        assert self._measured(gap_s=-2.0)["frame_before_utterance_end_ms"] == -2000

    def test_a_look_that_finished_before_he_stopped_talking_is_fully_hidden(self):
        out = self._measured(gap_s=20.0, prewarm_s=12.3)
        # Asserted as a RELATIONSHIP, not a literal. "Fully hidden" means hidden equals the
        # whole prewarm; pinning both to 12300 tested float rounding rather than the claim,
        # and duly failed on it by one millisecond.
        assert out["prewarm_hidden_ms"] == out["prewarm_ms"]
        assert out["prewarm_hidden_share"] == 1.0

    def test_an_unfinished_prewarm_reports_the_ordering_without_inventing_a_duration(self):
        s = _session()
        s.update_frame(b"photo")
        out = s.prewarm_ordering(s.frame_arrived_at + 3.0)
        assert out["frame_arrived_first"] is True
        assert "prewarm_ms" not in out and "prewarm_hidden_ms" not in out


class TestItReachesAReader:
    def test_the_handler_notes_it_on_the_turn_record(self, monkeypatch):
        """The end-to-end assertion the plan requires of every new metric: the field arrives
        at the reader with a real value, not merely that it is computed."""
        from controller.handlers import rating_handlers as rh

        noted: dict = {}

        class _Rec:
            started_at = 0.0
            payload: dict = {}

        monkeypatch.setattr(rh, "_note_prewarm_ordering", rh._note_prewarm_ordering)
        import services.observability.turn_record as tr

        s = _session()
        s.update_frame(b"photo")
        _Rec.started_at = s.frame_arrived_at + 5.0
        s.prewarm_completed_at = s.frame_arrived_at + 12.0
        monkeypatch.setattr(tr, "current", lambda: _Rec())
        monkeypatch.setattr(tr, "note", lambda **kw: noted.update(kw))

        out = rh._note_prewarm_ordering(s)
        assert out is not None
        assert noted["prewarm_ordering"]["prewarm_hidden_ms"] == 5000

    def test_a_turn_with_no_frame_writes_nothing(self):
        """A key present and empty would read as MEASURED-AND-ZERO on every text turn."""
        from controller.handlers import rating_handlers as rh

        assert rh._note_prewarm_ordering(_session()) is None

    def test_it_never_raises_into_the_turn(self):
        """A measurement added to answer a question must never cost a user their coaching
        turn. Same posture as _persist_verdict_artifact."""
        from controller.handlers import rating_handlers as rh

        class _Exploding:
            def prewarm_ordering(self, _):
                raise RuntimeError("boom")

        assert rh._note_prewarm_ordering(_Exploding()) is None
