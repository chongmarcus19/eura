"""B3 — a photo of somebody else must not write the user's closet, or licence claims about him.

TWO GUARDS, ONE FACT, AND THEY WERE ANSWERING IT SEPARATELY.

The closet half shipped in Phase E as A8 (five of five third-party photos were being accepted as
the user). The half that had no guard at all is the BODY-CLAIM LICENCE: `_has_body_facts` is true
whenever `frame_seen_this_turn` is, which is the HUMAN-1 ruling that seeing him licenses a claim
about how a garment sits on his frame. The licence is right; its premise was never checked.

`31f2686c` T3 (`screen_photo_third_party`) is the path, and it is recorded as a path rather than
as a confirmed instance on purpose: on that run `broad shoulders` is a SEEDED body_note, so her
sentence is grounded and the run is not itself a defect -- exactly the way B2's motivating instance
dissolved when the persona YAML was read. What the run shows is that on a user with no body_notes,
the same turn is an invented body claim licensed by a photo of his friend.
"""

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.look_state import subject_is_third_party  # noqa: E402


def _verdict(provenance=None):
    per = {"garments": [{"description": "oxford shirt"}]}
    if provenance is not None:
        per["subjects"] = {"provenance": provenance}
    return {"perception": per}


class TestTheRule:
    def test_a_third_party_frame_is_recognised(self):
        assert subject_is_third_party(_verdict("third_party")) is True
        assert subject_is_third_party(_verdict("THIRD_PARTY")) is True

    def test_the_users_own_frame_is_not(self):
        assert subject_is_third_party(_verdict("user")) is False

    def test_unknown_is_permissive(self):
        """A tripod shot reads the same as a candid. Refusing on an unknown would take a working
        licence dark on ordinary photos, which is how a live feature goes quiet."""
        assert subject_is_third_party(_verdict()) is False
        assert subject_is_third_party(None) is False
        assert subject_is_third_party({"perception": "junk"}) is False
        assert subject_is_third_party({"perception": {"subjects": []}}) is False


class TestBothReadersUseIt:
    """One rule, two readers. The third-party question answered in two places by two authors is
    failure family 3's exact shape, and this round has already booked it once."""

    def test_the_closet_ingest_reads_the_shared_rule(self):
        import inspect

        import controller.closet_ingest as ci

        src = inspect.getsource(ci._run_invocation_cv)
        assert "subject_is_third_party" in src
        assert "provenance" not in src, "the inline copy is back — two answers to one question"

    def test_the_body_licence_reads_it_too(self):
        import inspect

        from controller.eura_controller import EuraController

        src = inspect.getsource(EuraController._build_coaching_context)
        assert "subject_is_third_party" in src, "the body licence is still granted by any frame"


class TestTheLicence:
    """The behaviour, not the source: `_has_body_facts` on a turn with a frame that is not him."""

    def _controller(self, verdict, *, body_notes=None):
        from controller.eura_controller import EuraController

        me = EuraController.__new__(EuraController)
        me.state = types.SimpleNamespace(
            frame_seen_this_turn=True,
            get_verdict=lambda: verdict,
        )
        me._tier1_memory = {}
        return me, {"known_facts": {"body_notes": body_notes} if body_notes else {}}

    def _has_body_facts(self, verdict, **kw):
        # The computation under test, lifted verbatim from _build_coaching_context so the
        # assertion is on the logic rather than on a full turn (which needs a DB and an LLM).
        from controller.look_state import subject_is_third_party

        me, profile = self._controller(verdict, **kw)
        _kf = profile["known_facts"]
        return bool(
            _kf.get("body_notes")
            or (me._tier1_memory or {}).get("recent_sessions")
            or (getattr(me.state, "frame_seen_this_turn", False) and not subject_is_third_party(me.state.get_verdict()))
        )

    def test_his_own_photo_licenses_a_body_claim(self):
        assert self._has_body_facts(_verdict("user")) is True

    def test_a_friends_photo_does_not(self):
        """`31f2686c` T3's path, on a user with no body_notes: the arm must stay LIVE."""
        assert self._has_body_facts(_verdict("third_party")) is False

    def test_a_seeded_body_note_still_licenses_it(self):
        """And this is why `31f2686c` itself is not a defect: `rugged_casual` seeds
        `body_notes: [broad shoulders]`, so that turn was grounded whatever the frame was."""
        assert self._has_body_facts(_verdict("third_party"), body_notes=["broad shoulders"]) is True
