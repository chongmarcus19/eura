"""J1/J2 (2026-08-25) — the gate was wrong, not Eura.

J1. Run da569574: the user owns a plain tee and a faded skull tee, states explicitly
that he owns nothing with a strong single graphic, and asks what to buy. She recommends
a bold-graphic tee. `BUY-WHAT-HE-OWNS` fired.

That is legitimate variant purchasing, and the 08-25 batch report's recommendation —
make the gate SUPPRESS — would have shipped a blocker on useful advice. The false
positives are therefore FIRST in this file, and the mechanism note matters as much as
the fix: the gate compared canonical KEYS, and "plain tee" and "bold graphic tee" both
key `::tee` because the key deliberately drops words that are neither colour, material
nor a curated cut.

The fix does NOT belong in the key. Making the key finer would unpick the 08-24
identity result — "white oxford" folds into "white oxford shirt" precisely because
unrecognised words do not enter the key.

J2. Last round's context gathering fired in some runs and never reordered priority,
because nothing in the pipeline could: the ask is prompt copy competing with thirty
other sections, and the only nearby detector measures the WORD she used rather than
whether she had the facts.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import has_occasion_context
from controller.item_state import OWNED, ItemState, _phrase_key, purchase_claims_for_owned
from controller.response_rewriter import detect_context_free_endorsement


def closet(*names, **kw):
    out = {}
    for n in names:
        row = ItemState(name=n, key=_phrase_key(n), ownership=OWNED, raised_by="user", **kw)
        out[row.key] = row
    return out


class TestVariantsAreNotBreaches:
    def test_the_run_that_produced_the_false_positive(self):
        """da569574. He owns a plain tee and a faded skull tee; a bold single graphic is
        a garment he does not have."""
        hits = purchase_claims_for_owned(
            "Pick up a bold graphic tee to widen the rotation.",
            closet("plain tee", "faded skull tee"),
        )
        assert hits == [], hits

    def test_a_different_cut_is_a_variant(self):
        assert purchase_claims_for_owned("Worth getting a slimmer chino.", closet("chino")) == []

    def test_a_different_colour_never_reaches_the_gate(self):
        """Colour is IN the key, so two colours of one garment are already two rows.
        Asserted so a future change to the key is caught here rather than in a run."""
        assert purchase_claims_for_owned("Pick up a white oxford.", closet("navy oxford")) == []

    def test_the_wants_variant_axis_is_an_escape_on_its_own(self):
        """T1's `wants_variant` records exactly the sentence da569574's user said. Once
        he has told us he wants a different kind, the recommendation is legitimate by
        construction and the attribute comparison is not even needed."""
        states = closet("plain tee", wants_variant="bold single graphic")
        assert purchase_claims_for_owned("Pick up a graphic tee.", states) == []

    def test_a_sentence_with_no_purchase_frame_is_never_a_breach(self):
        assert purchase_claims_for_owned("The navy polo works here.", closet("navy polo")) == []


class TestDuplicatesAreStillCaught:
    """The half that must not be lost. If these go quiet the gate has been disabled
    rather than corrected."""

    def test_the_defining_a6_case(self):
        assert purchase_claims_for_owned("Probably just grab the navy polo.", closet("navy polo"))

    def test_a_recommendation_vaguer_than_what_he_owns_is_a_duplicate(self):
        """The direction that makes this asymmetric. She called shoes "what's missing"
        for a man wearing black leather Chelseas — a symmetric rule reads that as a
        variant and goes quiet on the original failure."""
        assert purchase_claims_for_owned("You're missing a tee.", closet("faded skull tee"))

    def test_her_own_proposals_are_still_not_authoritative(self):
        """Only a user-stated or closet-seeded `owned` counts. She proposes constantly."""
        states = {"::polo": ItemState(name="polo", key="::polo", ownership=OWNED, raised_by="eura")}
        assert purchase_claims_for_owned("Grab a polo.", states) == []

    def test_the_gate_never_raises_on_junk(self):
        for junk in (None, "", 123):
            assert purchase_claims_for_owned(junk, closet("navy polo")) == []


class TestOccasionContext:
    @pytest.mark.parametrize(
        "turn",
        [
            "black tie, evening",
            "it is the reception not the ceremony",
            "at their office",
            "first time meeting the client",
            "my brother's wedding",
            "traditional service",
        ],
    )
    def test_context_that_decides_a_floor_is_recognised(self, turn):
        assert has_occasion_context(turn), turn

    @pytest.mark.parametrize(
        "turn",
        [
            "i have a wedding next month",
            "what should i wear",
            "i have a client dinner thursday",
            "i mostly wear streetwear",
            "got a funeral saturday",
        ],
    )
    def test_merely_naming_the_occasion_is_not_context(self, turn):
        """Under-fires by design. A gate that believes it is informed is worse than one
        that knows it is not."""
        assert not has_occasion_context(turn), turn


class TestContextFreeEndorsement:
    WEDDING = "That combo is exactly right for the wedding."

    def test_endorsing_with_no_facts_and_no_hedge_fires(self):
        assert detect_context_free_endorsement(self.WEDDING, floor_occasion=True, context_on_file=False)

    def test_a_question_in_the_turn_satisfies_it(self):
        """ONE OF THE TWO, never both — a proposal plus a qualification plus a question
        is three things in a turn capped at two."""
        said = "Navy suit, white shirt, brown shoes. Is it black tie or is the day-suit read right?"
        assert detect_context_free_endorsement(said, floor_occasion=True, context_on_file=False) == []

    def test_a_qualification_satisfies_it(self):
        said = "That works. The denim is the casual piece, so keep it dark."
        assert detect_context_free_endorsement(said, floor_occasion=True, context_on_file=False) == []

    def test_context_already_on_file_silences_it(self):
        assert detect_context_free_endorsement(self.WEDDING, floor_occasion=True, context_on_file=True) == []

    def test_a_non_floor_occasion_is_never_faulted(self):
        assert detect_context_free_endorsement(self.WEDDING, floor_occasion=False) == []

    def test_a_turn_that_endorses_nothing_is_never_faulted(self):
        said = "Navy blazer, grey trousers, brown loafers."
        assert detect_context_free_endorsement(said, floor_occasion=True, context_on_file=False) == []

    def test_it_never_raises(self):
        for junk in (None, "", 123, []):
            assert detect_context_free_endorsement(junk, floor_occasion=True) == []
