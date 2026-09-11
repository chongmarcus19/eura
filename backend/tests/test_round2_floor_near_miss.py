"""Round 2 (W10) — the floor near-miss: an arguable garment in a room with a dress code.

base__bereavement T3 (harness): navy blazer, white oxford, DARK JEANS, no tie — "That's exactly
right for a funeral." Dark denim is arguable, so it is absent from the categorical below-floor
list by design, and `floor_tradeoff` never rendered for it. Round 1's prompt change alone held
2 of 3; this adds the gate widening AND a deterministic backstop, armed only when a floor
occasion and an arguable garment are both in play — so a compliant floor outfit keeps its praise.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import repair_floor_superlative  # noqa: E402
from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS, code_dependent_items  # noqa: E402


class TestCodeDependentItems:
    def test_the_arguable_pieces(self):
        assert code_dependent_items(["dark jeans", "white oxford", "navy blazer", "clean sneakers"]) == [
            "dark jeans",
            "clean sneakers",
        ]

    def test_a_compliant_outfit_has_none(self):
        assert code_dependent_items(["navy suit", "white shirt", "black oxfords", "silk tie"]) == []

    def test_it_never_raises(self):
        assert code_dependent_items(None) == [] and code_dependent_items([None, 3]) == []


class TestTheGateRendersOnTheNearMiss:
    @staticmethod
    def _ctx(occasion, accepted=(), proposed=()):
        return {"occasion": occasion, "item_state": {"accepted": list(accepted), "you_proposed": list(proposed)}}

    def test_accepted_dark_jeans_at_a_funeral(self):
        assert _CONDITIONAL_SECTIONS["floor_tradeoff"](self._ctx("funeral", accepted=["dark jeans", "navy blazer"]))

    def test_proposed_dark_jeans_at_a_funeral(self):
        """Her proposals live under `you_proposed` — cf227131 read a key that never existed."""
        assert _CONDITIONAL_SECTIONS["floor_tradeoff"](self._ctx("funeral", proposed=["dark jeans"]))

    def test_a_compliant_floor_outfit_does_not_render_it(self):
        assert not _CONDITIONAL_SECTIONS["floor_tradeoff"](self._ctx("funeral", accepted=["navy suit", "silk tie"]))

    def test_jeans_at_a_casual_occasion_do_not_render_it(self):
        assert not _CONDITIONAL_SECTIONS["floor_tradeoff"](self._ctx("drinks on saturday", accepted=["dark jeans"]))


class TestTheBackstop:
    def test_the_near_miss_is_repaired_and_the_garment_named(self):
        out = repair_floor_superlative("That's exactly right for a service.", code_dependent=["dark jeans"])
        assert "exactly right" not in out.lower()
        assert out.startswith("That works for a service.")
        assert "dark jeans are the one piece to check against the dress code" in out

    def test_the_note_goes_before_the_closing_question(self):
        out = repair_floor_superlative(
            "Navy blazer, white oxford, dark jeans. That's exactly right for a funeral. Want a tie?",
            code_dependent=["dark jeans"],
        )
        assert out.endswith("Want a tie?")
        assert out.index("check against the dress code") < out.index("Want a tie?")

    @pytest.mark.parametrize(
        "said",
        [
            "That's perfect for the service.",
            "You've already got everything you need.",
            "Nothing to change here.",
            "Honestly, the right call for a funeral.",
        ],
    )
    def test_each_banned_superlative_is_downgraded(self, said):
        out = repair_floor_superlative(said, code_dependent=["chinos"])
        assert out != said
        assert "chinos are the one piece to check" in out

    def test_disarmed_without_an_arguable_garment(self):
        """A navy suit at a memorial clears its floor; its praise is correct and stays."""
        said = "That's exactly right for a memorial."
        assert repair_floor_superlative(said, code_dependent=[]) == said

    def test_no_superlative_means_no_change(self):
        said = "The dark jeans are the risk. Everything else is right."
        assert repair_floor_superlative(said, code_dependent=["dark jeans"]) == said

    def test_it_never_raises(self):
        for bad in ("", None):
            assert repair_floor_superlative(bad, code_dependent=["jeans"]) == bad  # type: ignore[arg-type]

    # The Round 2 ON arm (5 reps): no superlatives, but 3 of 5 signed the outfit off in plainer
    # words ("you're good", "that's the outfit") with the denim unremarked.
    @pytest.mark.parametrize(
        "said",
        [
            "Yeah. Navy blazer, white oxford, dark denim, black Chelseas. That's quiet and respectful. You're good.",
            "You're good. Look after yourself.",
            "Yeah, that's the outfit. Navy blazer, white oxford, black Chelseas. Dark, quiet, considered.",
            # The re-run's miss: a sign-off in words the first pattern did not know.
            "Yeah, that's the one. Navy blazer, white oxford, black Chelseas. You've got it right.",
            # The final re-run's miss: denim in play, the risk never named, signed off as appropriate.
            "For a memorial, yes. Navy blazer, white oxford, dark denim, black Chelseas is quiet and "
            "considered. That's appropriate.",
        ],
    )
    def test_a_plain_signoff_names_the_arguable_piece(self, said):
        out = repair_floor_superlative(said, code_dependent=["dark indigo raw denim"])
        assert "dark indigo raw denim is the one piece to check against the dress code" in out

    def test_saying_the_piece_is_not_appropriate_is_not_a_signoff(self):
        said = "The dark denim isn't really appropriate for a service. Swap to charcoal trousers."
        assert repair_floor_superlative(said, code_dependent=["dark denim"]) == said

    def test_the_note_follows_the_signoff_not_the_farewell(self):
        out = repair_floor_superlative("You're good. Look after yourself.", code_dependent=["dark jeans"])
        assert (
            out == "You're good. The dark jeans are the one piece to check against the dress code. Look after yourself."
        )

    def test_once_named_it_is_not_repeated(self):
        """No carousel: an earlier turn already named the risk, so only the superlative swap runs."""
        prior = ["Navy blazer, white oxford, dark jeans. The jeans are the one casual piece — go darkest."]
        assert repair_floor_superlative("You're good.", code_dependent=["dark jeans"], prior_eura_turns=prior) == (
            "You're good."
        )

    def test_her_own_naming_of_the_risk_is_left_alone(self):
        said = "Yeah, that's the outfit. Dark denim's the only casual piece, keep it your darkest pair."
        assert repair_floor_superlative(said, code_dependent=["dark denim"]) == said


class TestAScoreBesideABlindClaim:
    """Round 2 (P6b): retiring "looks great as is" exposed a turn that said it could not see the
    outfit AND quoted the earlier score. A score is a claim about the look."""

    def test_the_score_sentence_goes(self):
        from controller.response_rewriter import drop_score_beside_a_blind_claim as drop

        said = "Hard to say without seeing it. Last I had was a solid seven. What's the weakest piece?"
        assert drop(said) == "Hard to say without seeing it. What's the weakest piece?"

    @pytest.mark.parametrize(
        "said",
        [
            "Solid seven. The blazer's doing the work.",  # sighted: the score stands
            "I can't see the shoes yet, show me the whole fit?",  # blind, no score
            "Try a seven-inch inseam if you can't see the ankle.",  # a measurement, not a score
        ],
    )
    def test_everything_else_is_untouched(self, said):
        from controller.response_rewriter import drop_score_beside_a_blind_claim as drop

        assert drop(said) == said
