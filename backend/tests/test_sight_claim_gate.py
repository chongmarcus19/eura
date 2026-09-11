"""Board #78 — the claim gate reaches the VOICE path, not only the card path.

    he : can you see it        [a near-black frame, phone in pocket]
    her: Yeah, got it this time — burgundy pants, black tee, denim jacket, white sneakers.

OBSERVATION returned no garments on any turn of that run. Those four are four of the six items
in the persona's SEEDED CLOSET. She read the wardrobe and spoke it as a camera read, then
repeated it two turns later. That is the Phase D governing defect on a frame with no pixels in
it, in the round built to kill it.

THE PREDICATE WAS NEVER WRONG. `may_claim_outfit` returned False the whole time and
`_maybe_reference_cards` logged look_forbids_claims and suppressed the card. The prompt still
said "What you see (CV output): ..." and handed her the list. One predicate, two surfaces, and
the one it reached is not the one that talks.

THE FIX REMOVES A FALSE PREMISE RATHER THAN EDITING HER WORDS. Deleting garments out of a
generated line is the A3 trap, in this round's own P0 list. This withholds the list from the
prompt block that asserts sight, so the block renders its own "nothing" branch.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest  # noqa: E402

from controller.look_state import LookState  # noqa: E402
from controller.mira_controller import MiraController  # noqa: E402

_CV = {
    "items": ["burgundy pants", "black tee", "denim jacket", "white sneakers"],
    "closet_matches": ["burgundy pants", "denim jacket"],
    "cold_identified": True,
}


def _probe(look_state):
    return types.SimpleNamespace(state=types.SimpleNamespace(look_state=look_state))


class TestALookThatForbidsClaimsShowsHerNothing:
    @pytest.mark.parametrize(
        "state",
        [
            LookState.NO_IMAGE,
            LookState.INVALID_MODEL_OUTPUT,
            LookState.LOW_QUALITY_IMAGE,
            LookState.STAGE_DISAGREEMENT,
        ],
    )
    def test_the_four_failure_states_withhold_sight(self, state):
        out = MiraController._sight_context(_probe(state.value), _CV)
        assert out["cv_output"] == [], f"{state.value} still handed her a list to speak"

    def test_the_ownership_annotations_go_with_it(self):
        """`closet_matched` reads "of these, already his" — an ownership note about a list that
        is not there is worse than no note."""
        out = MiraController._sight_context(_probe(LookState.NO_IMAGE.value), _CV)
        assert out["closet_matched"] == [] and out["cold_identified"] is False

    def test_the_closet_specifically_cannot_arrive_as_sight(self):
        """The black frame named his CLOSET. That is the substitution, not a generic list."""
        out = MiraController._sight_context(_probe(LookState.NO_IMAGE.value), _CV)
        for owned in ("burgundy pants", "denim jacket"):
            assert owned not in out["cv_output"]


class TestAnOrdinaryTurnStillSees:
    """THE RULE THE FIX MUST NOT RETIRE. A gate that cannot decline to fire has retired the
    feature beside it, and this one sits in front of every camera turn in the product."""

    @pytest.mark.parametrize(
        "state",
        [
            LookState.SUCCESSFUL_OBSERVATION,
            LookState.PARTIAL_OCCLUDED_VIEW,
            LookState.INSUFFICIENT_SCOPE,
        ],
    )
    def test_a_claimable_look_is_untouched(self, state):
        out = MiraController._sight_context(_probe(state.value), _CV)
        assert out["cv_output"] == _CV["items"]
        assert out["closet_matched"] == _CV["closet_matches"]
        assert out["cold_identified"] is True

    def test_an_unreasoned_state_still_sees(self):
        """Matches `may_claim_outfit`'s own permissive default: muting her on a state nobody
        has reasoned about looks exactly like the model going quiet."""
        assert MiraController._sight_context(_probe(None), _CV)["cv_output"] == _CV["items"]
        assert MiraController._sight_context(_probe("something_new"), _CV)["cv_output"] == _CV["items"]

    def test_no_cv_context_is_not_an_error(self):
        assert MiraController._sight_context(_probe(None), None)["cv_output"] == []

    def test_a_broken_gate_costs_the_annotation_and_not_the_turn(self):
        exploding = types.SimpleNamespace(state=None)
        out = MiraController._sight_context(exploding, _CV)
        assert out["cv_output"] == _CV["items"]


class TestItIsTheSamePredicateAsTheCardPath:
    def test_it_reads_may_claim_outfit(self):
        """A second private notion of "may she claim" is how two spellings of one answer drift
        apart — the argument look_state.py makes about its own neighbours."""
        import inspect

        src = inspect.getsource(MiraController._sight_context)
        assert "may_claim_outfit" in src

    def test_the_context_builder_uses_it(self):
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "**self._sight_context(cv_context)," in code, (
            "the coaching context builds cv_output directly again, so the closet can reach the prompt labelled as sight"
        )


class TestTheConstantThatAssertsAnOutfitIsGreat:
    """Board #80 — selection_handlers' nothing-to-change line, and why no voice instrument saw it.

    The board-75 diagnostic fired a close-up of a golden retriever:

        he : what would you change about it
        her: This outfit looks great as is! I don't have any major suggestions.

    OBSERVATION returned no garments on any turn of that run. Same class as the black frame and
    NOT reachable by the same fix: `_sight_context` gates what the PROMPT asserts, and this line
    never goes through generation. It is emitted whole.

    THAT IS THE FAILURE FAMILY. Every voice instrument in this workstream samples generated
    text -- density, directness, grounding, the phrase-tic scrubs, the whole rewrite chain. A
    behaviour that ships as a CONSTANT is dark to all of them. It sat in a single line for two
    rounds, and it is also workstream C's positivity bias, uncaught for the same reason.

    THE BRANCH KEEPS ITS JOB. On a real outfit with a real read and genuinely nothing to change,
    "nothing to change" is the correct answer.
    """

    def _src(self):
        return (Path(__file__).parent.parent / "controller" / "handlers" / "selection_handlers.py").read_text(
            encoding="utf-8"
        )

    # ROUND 2 (P6b) RETIRED THE CONSTANT ITSELF. It fired 11 of 12 times on "what would you
    # change?" / "anything else?" follow-ups in Round 1 — identical every time and dark to every
    # instrument, exactly as this class's docstring says. The branch keeps its job ("nothing to
    # change" is still a correct answer on a real outfit); she now says it in her own words.

    def _code(self):
        return "\n".join(l for l in self._src().splitlines() if not l.lstrip().startswith("#"))

    def test_the_constant_is_gone(self):
        assert "This outfit looks great as is" not in self._code()

    def test_a_forbidden_look_still_reroutes_on_the_same_predicate(self):
        """A second private notion of "may she claim" is how two spellings of one answer drift
        apart. The gate still reads `may_claim_outfit`, and a forbidden look reroutes."""
        code = self._code()
        assert "_ls is not None and not may_claim_outfit(_ls)" in code
        window = code[code.index("if not improvements:") :]
        window = window[: window.index("\n\n    async def ")] if "\n\n    async def " in window else window
        # Both arms — forbidden look and ordinary turn — go to the coaching handler.
        assert window.count("_handle_fashion_question") >= 2

    def test_the_branch_still_answers_on_an_ordinary_turn(self):
        """An absent or claimable look state no longer falls through to a constant; it reaches
        the coaching handler, which has the read and says 'nothing to change' as herself."""
        code = self._code()
        window = code[code.index("if not improvements:") :]
        assert "no scorer improvements" in window
