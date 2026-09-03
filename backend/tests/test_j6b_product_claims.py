"""J6b — she described a product's construction from its title and its price.

TESTED AT THE ARM, NOT JUST THE PREDICATE. Phase I's handoff names this as one of two things a
fresh session must know: "a right predicate proves nothing about whether the arm is reachable in
`_reroll_if_leaked` -- that is where the last two instruments in this codebase went dark with
green predicate tests." C3 is the standing example: `contradicts_silhouette` was built, tested
with 11 passing cases, and nothing called it for a whole round.
"""

from __future__ import annotations

import pytest

import services.llm.persona_client as pc
from controller.product_claims import unsupported_claims

DIPLOMAT = {"brand": "Thursday Boot Co", "title": "Diplomat | Arizona Adobe", "price": "$199"}
#: The same boot as retrieval WOULD have returned it if the row carried construction.
DIPLOMAT_RICH = {
    "brand": "Thursday Boot Co",
    "title": "Diplomat | Arizona Adobe",
    "description": "leather sole, slim last, moc toe",
}


@pytest.fixture
def j6b_on(monkeypatch):
    monkeypatch.setenv("EURA_J6_CLAIM_ABSTENTION", "1")


class TestThePredicate:
    def test_the_waves_own_sentence(self):
        """Reported three times in one wave, verbatim. The row says neither slim nor wedge."""
        hits = unsupported_claims("Thursday's Diplomat in Arizona Adobe. Slim profile, no lug, $199.", [DIPLOMAT])
        assert {h["term"] for h in hits} == {"slim", "lug"}

    def test_a_negative_claim_counts_the_same(self):
        """ "no lug" is not a hedge -- it is an assertion about the construction of a specific
        boot, made from a title that cannot support it."""
        assert unsupported_claims("The Diplomat has no lug sole.", [DIPLOMAT])

    def test_a_supported_claim_is_not_flagged(self):
        assert unsupported_claims("The Diplomat has a leather sole and a slim last.", [DIPLOMAT_RICH]) == []

    def test_general_knowledge_survives(self):
        """G3's GOOD CASE. A grounded mechanism is the product; an invented one is the defect.
        Talking about what a kind of piece is like names no row and must not fire."""
        assert unsupported_claims("A chore coat is generally structured and holds its shape.", [DIPLOMAT]) == []

    def test_a_claim_about_HIM_is_not_a_claim_about_the_row(self):
        """Found by hand-checking the archive rather than anticipated: four instances of
        "it fits the RELAXED direction you're going" about a named hoodie."""
        prods = [{"brand": "Motif", "title": "MOTIF PRINT HOODIE"}]
        assert unsupported_claims("The Motif hoodie fits the relaxed direction you're going.", prods) == []

    def test_the_referent_carries_across_clauses(self):
        """THE FIRST DRAFT FAILED ITS OWN MOTIVATING CASE for this. Requiring the name and the
        claim in the same clause found nothing on "Thursday's Diplomat in Arizona Adobe. Slim
        profile, no lug." -- the product is named in clause 1, both claims are in 2 and 3."""
        hits = unsupported_claims("Thursday's Diplomat. Slim profile.", [DIPLOMAT])
        assert [h["term"] for h in hits] == ["slim"]

    def test_it_is_inert_with_no_products(self):
        assert unsupported_claims("Slim profile, no lug.", []) == []
        assert unsupported_claims("Slim profile, no lug.", None) == []

    def test_it_never_raises(self):
        for bad in (None, 123, "", {"a": 1}):
            assert unsupported_claims(bad, [DIPLOMAT]) == []
        assert unsupported_claims("slim", [None, "x", 5]) == []


class TestTheArmIsReachable:
    """C3 was built, tested and never called for a whole round. This is the test that would
    have caught that."""

    def _stamp(self, products):
        pc.set_turn_observation(verdict=None, said="find me boots", owns=[])
        pc.set_turn_products(products)

    def test_the_arm_fires(self, j6b_on):
        self._stamp([DIPLOMAT])
        assert pc.PersonaClient._product_claim_impl("Thursday's Diplomat in Arizona Adobe. Slim profile, no lug, $199.")

    def test_the_flag_is_a_flag(self, monkeypatch):
        monkeypatch.setenv("EURA_J6_CLAIM_ABSTENTION", "0")
        self._stamp([DIPLOMAT])
        assert pc.PersonaClient._product_claim_impl("Slim profile, no lug.") == []

    def test_it_is_inert_on_a_turn_with_no_catalogue(self, j6b_on):
        """Every coaching turn takes this path. It must cost a dict lookup and nothing else."""
        self._stamp([])
        assert pc.PersonaClient._product_claim_impl("Those trousers are slim and structured.") == []

    def test_set_turn_products_survives_an_earlier_observation(self, j6b_on):
        """The narrator stamps AFTER `set_turn_observation`; the stamp must not wipe the read."""
        pc.set_turn_observation(verdict={"x": 1}, said="hi", owns=["boots"])
        pc.set_turn_products([DIPLOMAT])
        obs = pc._turn_observation()
        assert obs["verdict"] == {"x": 1}
        assert obs["owns"] == ["boots"]
        assert obs["products"] == [DIPLOMAT]

    def test_the_constraint_names_the_claim_not_a_ban(self, j6b_on):
        """Hands back a FACT rather than a sentence to recite -- the standing shape, because every
        one of these defects resamples a new phrasing and a quoted line is what the phrase list
        `sensory_truth` records having lost to."""
        self._stamp([DIPLOMAT])
        hits = pc.PersonaClient._product_claim_impl("Thursday's Diplomat. Slim profile, no lug.")
        text = pc._product_claim_constraint(hits)
        assert "Diplomat" in text
        assert '"slim"' in text and '"lug"' in text
        # THE GENERAL-KNOWLEDGE ESCAPE STAYS OPEN, attached to the CATEGORY rather than the row.
        # G3's good case is the product; a constraint that closed this would trade one defect for
        # a worse one.
        assert "generally like" in text
        # AND THE SYNONYM DOOR IS SHUT. The first constraint said "say what you actually know"
        # and the live canary regenerated the identical claim; naming the words to delete without
        # this line invites "sleek" for "slim", which is the same assertion in different clothes.
        assert "synonyms" in text


class TestTheRerollIsOffByMeasurement:
    """THE RULING THIS ITEM ENDED ON. The detection works; the constraint does not clear the
    defect, and it was tried twice live before this was decided."""

    def test_the_arm_counts_but_does_not_reroll_by_default(self, j6b_on):
        from services.llm import persona_client as pc_mod

        assert pc_mod._j6b_enabled() is True
        assert pc_mod._j6b_rerolls() is False

    def test_reroll_is_reachable_for_an_experiment(self, monkeypatch):
        from services.llm import persona_client as pc_mod

        monkeypatch.setenv("EURA_J6_CLAIM_ABSTENTION", "reroll")
        assert pc_mod._j6b_enabled() is True
        assert pc_mod._j6b_rerolls() is True

    def test_the_counter_exists_and_is_declared(self):
        """Declared rather than created on first write, so a turn where it did not fire reads as
        MEASURED-AND-ZERO rather than as a key that happens to be absent."""
        assert "unsupported_product_claim_seen" in pc.LEAK_GATE_STATS

    def test_the_docstring_carries_the_reason_the_constraint_cannot_win(self):
        """The retrieved row is title, brand, price, category and two URLs. No description, no
        material, no sole. If someone later deletes this reasoning and turns the re-roll on, the
        second Sonnet call is paid on every shop turn for nothing."""
        doc = pc._j6b_rerolls.__doc__ or ""
        assert "retrieval never fetched any" in doc
        assert "Two live fires, two failures" in doc
