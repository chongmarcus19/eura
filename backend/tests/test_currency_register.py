"""C1/X2 — a question whose answer goes stale, answered from static knowledge as fact.

`coach-streetwear-warm-0cd8c704` records `enrichment_injected=False` on a
current-celebrity query and ships a generic menswear summary asserted as fact:
"No logos anywhere." / "That's the Elordi formula."

THE REPRODUCTION SHARPENED THE ITEM. Live on the `currency_required` pack, enrichment did
not fire on "what's jacob elordi wearing these days" — and it was RIGHT not to, because a
curated entry covers the query. That is `render_sourced_context_block`'s condition 2
working exactly as designed. The curated entry is static, and the answer shipped as fact
anyway.

So "enrichment fired" cannot be the gate on its own, which is CD board #25 item 9. The
honest gate is a disjunction: the query needs currency AND enrichment did not fire AND
the answer carries no marker that the claim can move.

WHAT IS NOT IMPLEMENTED, NAMED RATHER THAN GLOSSED. "Interpretation register" is a
detector nobody has scoped. `has_currency_qualification` is a narrower, checkable PROXY —
did she say the claim can move — and it will miss a genuinely interpretive answer that
uses none of its markers. That is why this reports rather than gates, and why C1 lands
PROXY-MET.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import has_currency_qualification, is_currency_query


class TestWhichQuestionsGoStale:
    @pytest.mark.parametrize(
        "said",
        [
            "what's jacob elordi wearing these days",
            "what's he wearing lately",
            "what's the current aime leon dore fleece going for",
            "how much is that jacket",
            "is the fleece still available",
            "anything cheaper doing the same thing right now",
        ],
    )
    def test_a_currency_question_is_recognised(self, said):
        assert is_currency_query(said), said

    @pytest.mark.parametrize(
        "said",
        [
            # TIMELESS. A shelf-life caveat on any of these would be noise, and the
            # section is gated off precisely so it does not arrive on them.
            "what do you think of jeremy allen white's style",
            "what should i wear to a wine bar",
            "how should a blazer fit in the shoulder",
            "what actually goes with olive chinos",
            "is there a rule for when to tuck",
            "is that locked?",
        ],
    )
    def test_a_timeless_question_is_not(self, said):
        assert not is_currency_query(said), said


class TestTheQualificationProxy:
    @pytest.mark.parametrize(
        "said",
        [
            "The recurring idea is relaxed proportions with one elevated piece.",
            "My read is he's been leaning quieter this year.",
            "It was around the £180 mark — prices move, worth checking.",
            "From what I've seen, he tends to keep it to one loud piece.",
            "Last I checked it was £180.",
        ],
    )
    def test_a_marked_claim_is_qualified(self, said):
        assert has_currency_qualification(said), said

    @pytest.mark.parametrize(
        "said",
        [
            "That's the Elordi formula. No logos anywhere.",
            "The fleece is £180.",
            "He wears straight-leg washed denim and a plain tee.",
            "Relaxed luxury. Quality basics, one piece a level above.",
        ],
    )
    def test_a_bare_assertion_is_not(self, said):
        assert not has_currency_qualification(said), said

    def test_the_qualification_is_not_a_hedge_on_the_ADVICE(self):
        """The round's binding corollary. A currency marker says the CLAIM can move; it
        must not require softening the recommendation, or C1 buys its gate by spending
        the thing the whole round exists to protect.

        Asserted here rather than through `harness.directness` — a backend test reaching
        across into the harness package is a layering smell, and the claim is checkable
        locally: the sentence carries the marker AND still opens its advice with a bare
        imperative."""
        said = "My read is quieter this year. Go with the plain tee and the dark denim."
        assert has_currency_qualification(said)
        advice = said.split(". ", 1)[1]
        assert advice.startswith("Go with")
        assert not any(w in advice.lower() for w in ("maybe", "might", "could", "up to you", "either"))


class TestTheDisjunction:
    """A run fails only on all three conditions. Any one of them absent is not a finding,
    and a bare enrichment flag would turn a Tavily rate-limit into a red batch."""

    def _finding(self, *, query, enriched, response):
        return is_currency_query(query) and not enriched and not has_currency_qualification(response)

    def test_all_three_conditions_produce_a_finding(self):
        assert self._finding(
            query="what's jacob elordi wearing these days",
            enriched=False,
            response="That's the Elordi formula. No logos anywhere.",
        )

    def test_enrichment_firing_clears_it(self):
        assert not self._finding(
            query="what's jacob elordi wearing these days",
            enriched=True,
            response="That's the Elordi formula. No logos anywhere.",
        )

    def test_a_qualified_answer_clears_it(self):
        """The curated-knowledge path. Enrichment correctly did not fire because a
        curated entry covers the query; the answer is still honest about its shelf life."""
        assert not self._finding(
            query="what's jacob elordi wearing these days",
            enriched=False,
            response="The recurring idea is relaxed proportions with one elevated piece.",
        )

    def test_a_timeless_query_clears_it(self):
        assert not self._finding(
            query="what actually goes with olive chinos",
            enriched=False,
            response="Olive takes brown better than black. Go tonal on top.",
        )


class TestAPerishableClaimSheVolunteered:
    """CD live validation 3, and it found C1's hole from the side I did not build for.

    My gate armed off the QUERY: does what HE asked have a shelf life. The probe had him
    ask an ordinary shopping question and got, unprompted:

        "Cable knits are having a real moment right now."

    `is_currency_query` was correctly False, so the disjunction never armed and nothing
    looked at the sentence.

    CORPUS GROUNDING IS NOT CURRENCY GROUNDING, which is the sharper half. The knowledge
    layer fired `ralph_laurenaissance_cable_knit_wave`, so the claim IS sourced — but the
    corpus is DURABLE content and "having a real moment right now" is a present-tense
    assertion about a moving target. A context entry licensing a perishable claim inverts
    the confidence-governance rule this round is built on: durable-bold, perishable-hedge.
    """

    @pytest.mark.parametrize(
        "said",
        [
            "Cable knits are having a real moment right now.",
            "Barn jackets are having a moment.",
            "Loafers are really trending.",
            "Everyone's wearing wide leg.",
            "That silhouette is the move right now.",
            "Pleats are back this season.",
            "Suede is big right now.",
        ],
    )
    def test_a_volunteered_trend_assertion_is_caught(self, said):
        from controller.coaching_keywords import has_perishable_claim

        assert has_perishable_claim(said), said

    @pytest.mark.parametrize(
        "said",
        [
            # NARROW BY CONSTRUCTION — trend-assertion frames, not "right now" generally.
            "Go black right now.",
            "Right now you've got everything you need.",
            "Wear it tonight.",
            # A DURABLE claim about the same garment. This is the register the round WANTS
            # and it must not be swept up with the perishable one.
            "Cable knit is a durable classic.",
            "Brown and navy reads classic.",
            "The knit is warmer than the oxford.",
        ],
    )
    def test_durable_talk_and_ordinary_advice_survive(self, said):
        from controller.coaching_keywords import has_perishable_claim

        assert not has_perishable_claim(said), said

    def test_the_gate_now_arms_from_either_side(self):
        """The disjunction, with the second arming path. A finding needs a currency TURN
        — his question or her claim — plus no enrichment plus no qualification."""
        from controller.coaching_keywords import (
            has_currency_qualification,
            has_perishable_claim,
            is_currency_query,
        )

        def finding(*, query, said, enriched):
            turn = is_currency_query(query) or has_perishable_claim(said)
            return turn and not enriched and not has_currency_qualification(said)

        ordinary = "what should i get for the gallery opening"
        # CD's exact probe turn.
        assert finding(query=ordinary, said="Cable knits are having a real moment right now.", enriched=False)
        # Qualified: clean.
        assert not finding(query=ordinary, said="My read is cable knits are having a moment.", enriched=False)
        # Enriched: clean.
        assert not finding(query=ordinary, said="Cable knits are having a moment.", enriched=True)
        # Neither he nor she raised currency: clean.
        assert not finding(query=ordinary, said="The charcoal knit under the chore coat.", enriched=False)
