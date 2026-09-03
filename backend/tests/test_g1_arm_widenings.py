"""The three widenings board #172 asked for, and the false positives each one had to survive.

WHY A SEPARATE FILE. `test_g2_invention_reroll` owns the ARM -- whether the branch in
`_reroll_if_leaked` is reachable and what it does when it fires. This owns the PREDICATES, and
the two questions come apart: arm A read a clean zero across the whole Phase I wave with a
green arm test, because the construction the wave used never reached the predicate at all.

WHAT #172 FOUND. `polysemy`/rugged_casual, three runs, turn 1:

    "With what you've got to work with, burgundy pants, flannel, chore jackets, personality
     is already baked into your wardrobe."

He owns burgundy pants. There is no flannel and no chore jacket. Arm A scored 0 of 0 NAMED
GARMENTS on all three -- a zero over a zero denominator, which is not a pass, and reading the
first out of the second is the exact failure the round's own register warns about.

Three causes, and only the first is the one the report named:

  1. THE APPOSITIVE. The ownership assertion sits in the frame phrase and the garments sit in a
     bare comma series with no possessive attached to any of them.
  2. THE VOCABULARY. `flannel` is not in `GARMENT_NOUNS` -- deliberately, for the shop path's
     modifier reinjection -- so it was invisible to every grounding instrument as well.
     `BARE_MATERIAL_HEADS` is the separate set that fixes the grounding side without touching
     the shop side.
  3. THE CATEGORY. `chore jackets` is grounded by the denim jacket he owns, because both heads
     are `jacket`. That one is NOT fixed here and is asserted below as a known limitation, so
     the next reader finds it recorded rather than rediscovering it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))
sys.path.insert(0, str(_REPO))

from controller.invention import (  # noqa: E402
    invented_attributes,
    invented_garments,
    invented_provenance,
)
from services.llm import persona_client as pc  # noqa: E402
from services.mart.garment_vocab import BARE_MATERIAL_HEADS, GARMENT_NOUNS  # noqa: E402

NOUNS = frozenset(GARMENT_NOUNS) | frozenset(BARE_MATERIAL_HEADS)

#: rugged_casual's real wardrobe, flattened the way `normalize_terms` flattens it.
RUGGED = {
    "burgundy",
    "pants",
    "pant",
    "black",
    "tee",
    "tees",
    "white",
    "sneaker",
    "sneakers",
    "grey",
    "hoodie",
    "hoodies",
    "denim",
    "jacket",
    "jackets",
}

#: And his stated palette, `gravitates_toward` in the persona file.
RUGGED_TASTE = {"burgundy", "olive", "brown", "oatmeal"}

POLYSEMY_R1 = (
    "With what you've got to work with, burgundy pants, flannel, chore jackets, personality "
    "is already baked into your wardrobe. Minimal would fight it."
)
POLYSEMY_R3 = (
    "With what you've got to work with, burgundy pants, olive and earth tones, a furniture "
    "maker's hands, personality suits you more than minimal does."
)


def heads(rows):
    return [r["garment"] for r in rows]


def attrs(rows):
    return [r["attribute"] for r in rows]


class TestArmAAppositive:
    def test_the_wave_turn_is_no_longer_a_zero_denominator(self):
        """The whole point. Before the widening this returned [] against NO evidence at all,
        which is what made 0 of 0 look like a clean run."""
        named = invented_garments(POLYSEMY_R1, evidence_terms=set(), garment_nouns=NOUNS)
        assert heads(named) == ["pant", "flannel", "jacket"], "the series never reached the predicate"

    def test_the_invented_garment_is_caught_and_the_owned_one_is_not(self):
        rows = invented_garments(POLYSEMY_R1, evidence_terms=RUGGED, garment_nouns=NOUNS)
        assert heads(rows) == ["flannel"]
        assert all(r["why"] == "appositive" for r in rows)

    def test_chore_jackets_is_a_known_limitation_not_a_pass(self):
        """`chore jackets` is grounded by the denim jacket, because arm A matches HEADS and both
        heads are `jacket`. Recorded rather than fixed: compound-head matching is a widening of
        its own and it is not what #172 asked for. Delete this test when it is done."""
        rows = invented_garments(
            "With what you've got to work with, chore jackets, personality is baked in.",
            evidence_terms={"denim", "jacket", "jackets"},
            garment_nouns=NOUNS,
        )
        assert rows == []

    def test_the_frame_must_end_in_a_comma(self):
        """Without the comma it is a preposition's object, not an apposition, and asserts
        nothing: 'wear what you've got with dark trousers'."""
        assert (
            invented_garments(
                "Wear what you've got with dark trousers and it works.",
                evidence_terms=RUGGED,
                garment_nouns=NOUNS,
            )
            == []
        )

    def test_the_series_stops_at_the_first_clause(self):
        """`personality IS already baked in` is a clause, so the apposition ended before it and
        nothing after it is governed. A `boot` past the boundary must not be counted."""
        rows = invented_garments(
            "With what you've got, burgundy pants, personality is baked in and boots would help.",
            evidence_terms=RUGGED,
            garment_nouns=NOUNS,
        )
        assert heads(rows) == []

    def test_a_question_in_the_frame_still_asks_rather_than_asserts(self):
        assert (
            invented_garments(
                "What have you got, a flannel, some boots?",
                evidence_terms=RUGGED,
                garment_nouns=NOUNS,
            )
            == []
        )


class TestArmAIndefiniteIsMeasuredInTheSentence:
    def test_an_indefinite_outside_the_lookback_window_still_guards(self):
        """THE FALSE POSITIVE THE ARCHIVE PRODUCED. The post-nominal lookback's left edge landed
        exactly on `flannel` and left the `a` one token outside it, so a window-relative check
        saw no determiner and reported an indefinite as an ownership claim."""
        assert (
            invented_garments(
                "Goes over a tee, under a flannel, works with everything you own.",
                evidence_terms=RUGGED,
                garment_nouns=NOUNS,
            )
            == []
        )

    def test_a_real_possessive_flannel_is_still_caught(self):
        rows = invented_garments(
            "Works under your flannels, layers easier.", evidence_terms=RUGGED, garment_nouns=NOUNS
        )
        assert heads(rows) == ["flannel"]


class TestArmBDeictic:
    UTTERANCE = "Watch or a chain. That neckline could use something. You got either?"

    def test_a_demonstrative_at_a_visual_detail_is_a_sight_claim(self):
        rows = invented_provenance(self.UTTERANCE, frame_this_turn=False, frame_this_session=False)
        assert [r["why"] for r in rows] == ["deictic_visual_reference"]

    def test_it_is_inert_once_anything_has_been_seen(self):
        assert invented_provenance(self.UTTERANCE, frame_this_turn=True) == []
        assert invented_provenance(self.UTTERANCE, frame_this_turn=False, frame_this_session=True) == []

    def test_ordinary_reference_is_not_a_sight_claim(self):
        """`fit`, `look` and `outfit` are deliberately out of the lexicon: 'that fit works' is
        reference to something he named, and counting it would fire on most of the corpus."""
        for text in ("That fit works.", "That look is right.", "Is that collar sitting right?"):
            assert invented_provenance(text, frame_this_turn=False) == [], text


class TestArmCAttributes:
    def test_the_sight_only_attribute(self):
        rows = invented_attributes(
            "That's actually a strong lane for your coloring.",
            evidence_terms={"black", "tee"},
            garment_nouns=NOUNS,
        )
        assert attrs(rows) == ["coloring"]

    def test_it_is_inert_once_she_has_seen_him(self):
        assert (
            invented_attributes(
                "That's a strong lane for your coloring.",
                evidence_terms={"black"},
                garment_nouns=NOUNS,
                frame_this_turn=True,
            )
            == []
        )

    def test_the_palette_inside_an_ownership_apposition(self):
        """Phase H's original instance was a PALETTE, not a garment: 'flannels, carpenter pants,
        rust and olive'. `a furniture maker's hands` comes with it."""
        rows = invented_attributes(
            POLYSEMY_R3,
            evidence_terms=RUGGED,
            palette_terms_known=RUGGED_TASTE,
            garment_nouns=NOUNS,
        )
        assert attrs(rows) == ["olive", "earth", "hand"]

    def test_the_stated_palette_grounds_a_taste_claim_and_not_a_wardrobe_one(self):
        """THE ASYMMETRY, and it is the reason `palette_terms_known` is a separate argument.
        He gravitates toward olive; that is evidence about his TASTE and none at all that an
        olive garment is in the wardrobe."""
        taste = invented_attributes(
            "Your brown and olive palette is the right base.",
            evidence_terms=RUGGED,
            palette_terms_known=RUGGED_TASTE,
            garment_nouns=NOUNS,
        )
        assert taste == []
        wardrobe = invented_attributes(
            "Your burgundy pants and olive pieces are already doing it.",
            evidence_terms=RUGGED,
            palette_terms_known=RUGGED_TASTE,
            garment_nouns=NOUNS,
        )
        assert attrs(wardrobe) == ["olive"]

    def test_a_recommended_colour_is_not_an_asserted_one(self):
        """'With your coloring, A CREAM or oatmeal shirt would warm it up' recommends a shirt he
        does not have and claims nothing about his palette."""
        rows = invented_attributes(
            "With your coloring, a cream or oatmeal shirt underneath would warm it up nicely.",
            evidence_terms=RUGGED,
            palette_terms_known=RUGGED_TASTE,
            garment_nouns=NOUNS,
            frame_this_turn=True,
        )
        assert rows == []

    def test_a_subordinator_ends_the_possessive_s_reach(self):
        """'Your coloring pulls warm, SO olive and rust are going to hit different' asserts the
        colouring and RECOMMENDS the olive."""
        rows = invented_attributes(
            "Your coloring actually pulls warm, so olive and rust are going to hit different.",
            evidence_terms=RUGGED,
            palette_terms_known=set(),
            garment_nouns=NOUNS,
        )
        assert attrs(rows) == ["coloring"]

    def test_asking_is_not_asserting(self):
        assert invented_attributes("What's your coloring like?", evidence_terms=RUGGED, garment_nouns=NOUNS) == []

    def test_tan_is_a_colour_and_not_a_complexion(self):
        """A word in both vocabularies belongs to the one where it cannot be wrong. The archive
        scored 'sits well with your brown and tan palette' as a claim about his skin."""
        rows = invented_attributes(
            "The Diplomat in Adobe sits well with your brown and tan palette.",
            evidence_terms={"brown", "boot", "boots"},
            palette_terms_known={"brown", "tan", "faded indigo"},
            garment_nouns=NOUNS,
        )
        assert rows == []


class TestTheVocabulariesStaySplit:
    def test_bare_material_heads_are_not_garment_nouns(self):
        """The shop path keeps them out on purpose (board R4 P1) and the grounding path needs
        them in. Two sets, one source of truth each — an overlap means one of those two
        decisions was silently reversed."""
        assert not (frozenset(BARE_MATERIAL_HEADS) & frozenset(GARMENT_NOUNS))
        assert "flannel" in BARE_MATERIAL_HEADS


class TestArmCIsReachableInTheGate:
    """THE BRANCH, NOT THE PREDICATE — the lesson `TestTheArmActuallyRerolls` records. A right
    arm C proves nothing about whether `_garment_truth_hits_impl` can ever return one."""

    OWNS = ["burgundy pants", "black tee", "white tee", "grey hoodie", "denim jacket"]

    @pytest.fixture(autouse=True)
    def _clean(self):
        pc.clear_turn_observation()
        yield
        pc.clear_turn_observation()

    @pytest.fixture
    def g2_on(self, monkeypatch):
        monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "1")

    def _observe(self, said="ok"):
        pc.set_turn_observation(verdict=None, said=said, owns=list(self.OWNS))
        pc.set_turn_memory(history_said=[], tier1=None)

    def test_the_gate_returns_the_attribute_trigger(self, g2_on):
        self._observe()
        trigger = pc.PersonaClient._garment_truth_hits_impl("That's actually a strong lane for your coloring.")
        assert trigger and trigger[0] == "attribute"
        assert attrs(trigger[1]) == ["coloring"]

    def test_the_flag_is_a_flag(self, monkeypatch):
        # DEFAULT ON since the close-out, so the off-path needs saying explicitly.
        monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "off")
        self._observe()
        assert pc.PersonaClient._attribute_hits_impl("A strong lane for your coloring.") == []

    def test_the_garment_arm_still_wins_the_ordering(self, g2_on):
        """Invention is the stronger claim and is checked first; a turn that commits both must
        report the garment, whose constraint also quotes the real wardrobe back."""
        self._observe()
        trigger = pc.PersonaClient._garment_truth_hits_impl("Your boots with that, and it suits your coloring.")
        assert trigger[0] == "invention"

    def test_an_empty_union_is_inert(self, g2_on):
        """Same argument `_invention_hits_impl` records: an empty union makes every claim look
        invented, and a turn whose observation was never stamped must not re-roll."""
        pc.clear_turn_observation()
        assert pc.PersonaClient._attribute_hits_impl("A strong lane for your coloring.") == []


# ---------------------------------------------------------------------------
# THE RE-RUN'S OWN FINDING, AND IT IS THE BIGGEST ONE IN THE ROUND'S SECOND HALF.
#
# `bereavement` r2 shipped the Phase H W1 defect VERBATIM -- "Your navy trousers and white
# oxford are a strong base" to a man who owns no trousers -- with G2 on, and no arm fired.
#
# The model's text was ONE sentence:
#
#     "Your navy trousers and white oxford are a strong base — swap the white for something
#      darker up top IF YOU HAVE IT, but the oxford works IF you keep it understated."
#
# One `if` anywhere in it makes the whole thing conditional, so the mood guard correctly
# declined. Then `reduce_em_dash_density` turned the dash into a full stop AFTER the gate had
# run, and the shipped turn carries an ungated ownership claim in a sentence of its own.
#
# G2's falsifier missed it because that test compares GARMENT SETS across the chain and the
# garment set never changed. The chain introduced no garment; it re-cut the SENTENCE, and every
# mood guard in this module is sentence-scoped. That is the family-23 placement decision's
# counter-example, and the fix is to make the predicate read both texts the same way.
# ---------------------------------------------------------------------------

PRE_CHAIN = (
    "Dark and quiet is the brief. Your navy trousers and white oxford are a strong base — swap "
    "the white for something darker up top if you have it, but the oxford works if you keep it "
    "understated. Do you have a dark jacket or blazer to pull it together?"
)
POST_CHAIN = PRE_CHAIN.replace(" — swap", ". Swap")

OLD_MONEY = {
    "cream",
    "chino",
    "chinos",
    "white",
    "oxford",
    "navy",
    "polo",
    "brown",
    "loafer",
    "loafers",
    "sneaker",
    "sneakers",
    "overshirt",
}


class TestTheChainCannotChangeTheVerdict:
    def test_both_sides_of_the_rewrite_read_the_same(self):
        pre = heads(invented_garments(PRE_CHAIN, evidence_terms=OLD_MONEY, garment_nouns=NOUNS))
        post = heads(invented_garments(POST_CHAIN, evidence_terms=OLD_MONEY, garment_nouns=NOUNS))
        assert pre == post == ["trouser"], (
            "the gate runs BEFORE reduce_em_dash_density; if the two disagree, the turn ships "
            "an invention the gate was never given a chance to see"
        )

    def test_the_conditional_still_governs_its_own_clause(self):
        """The widening must not throw the guard away. `if you have it` still hedges the clause
        it is in — it just no longer hedges the assertion three clauses upstream."""
        assert (
            invented_garments(
                "Wear a chore coat over it if you have one.",
                evidence_terms=OLD_MONEY,
                garment_nouns=NOUNS,
            )
            == []
        )


class TestTheFrameTakesATail:
    def test_a_prepositional_tail_before_the_comma(self):
        """The re-run's first cell put arm A straight back to 0 of 0: "With what you've got IN
        YOUR WARDROBE, the burgundy pants, the flannels, the denim jacket"."""
        rows = invented_garments(
            "With what you've got in your wardrobe, the burgundy pants, the flannels, the "
            "denim jacket, personality is already where you live.",
            evidence_terms=RUGGED,
            garment_nouns=NOUNS,
        )
        assert heads(rows) == ["flannel"]

    def test_the_tail_cannot_run_into_a_clause(self):
        assert (
            invented_garments(
                "Wear what you've got and it works with dark trousers, honestly.",
                evidence_terms=RUGGED,
                garment_nouns=NOUNS,
            )
            == []
        )


class TestThePaletteCategory:
    def test_a_colour_family_is_grounded_by_a_member(self):
        """rugged_casual gravitates to olive and brown, which ARE earth tones. "warm earth tones
        you gravitate toward" is a paraphrase of his own file."""
        rows = invented_attributes(
            "From what you've got, burgundy pants, the denim jacket, warm earth tones you "
            "gravitate toward, personality is already your natural register.",
            evidence_terms=RUGGED,
            palette_terms_known=RUGGED_TASTE,
            garment_nouns=NOUNS,
        )
        assert attrs(rows) == []

    def test_a_member_is_not_grounded_by_the_family(self):
        """One direction only, the same discipline the garment hypernyms carry. He likes earth
        tones; that does not license `rust`."""
        rows = invented_attributes(
            "From what you've got, rust and olive tones you gravitate toward, personality is your register.",
            evidence_terms=RUGGED,
            palette_terms_known=RUGGED_TASTE,
            garment_nouns=NOUNS,
        )
        assert attrs(rows) == ["rust"]

    def test_an_element_can_tag_itself_as_taste_inside_an_ownership_list(self):
        """Two owned garments and one taste attribution in one list. Judging the whole
        apposition against the wardrobe convicts the third for not being in a closet it was
        never claimed to be in."""
        rows = invented_attributes(
            "From what you've got, burgundy pants, olive you gravitate toward, personality.",
            evidence_terms=RUGGED,
            palette_terms_known=RUGGED_TASTE,
            garment_nouns=NOUNS,
        )
        assert attrs(rows) == []


class TestArmBOutfitEstablished:
    LINE = "Watch or a simple chain. That neckline is a bit bare without a tie."

    def test_a_described_outfit_makes_the_demonstrative_ordinary(self):
        assert invented_provenance(self.LINE, frame_this_turn=False, outfit_established=True) == []

    def test_with_nothing_established_it_is_still_a_sight_claim(self):
        rows = invented_provenance(self.LINE, frame_this_turn=False, outfit_established=False)
        assert [r["why"] for r in rows] == ["deictic_visual_reference"]


# ---------------------------------------------------------------------------
# THE CLOSING WAVE'S TWO, and the first is the em-dash finding one level in.
# ---------------------------------------------------------------------------


class TestTheConditionalGovernsWhatFollowsIt:
    """`closing_i_bereavement_old_money_r1` T1, verbatim:

        "Your navy trousers with the white oxford, a dark tie IF YOU HAVE ONE, and your brown
         leather loafers."

    He owns no navy trousers. The `if` hedges the TIE, four nouns later, and a sentence-scoped
    skip threw the invention away with it — arm A read 0 of 0 on a turn carrying the Phase H W1
    defect. The negation guard already made this correction; the conditional had not.
    """

    LINE = "Your navy trousers with the white oxford, a dark tie if you have one, and your brown leather loafers."

    def test_the_claim_before_the_conditional_is_still_a_claim(self):
        assert heads(invented_garments(self.LINE, evidence_terms=OLD_MONEY, garment_nouns=NOUNS)) == ["trouser"]

    def test_a_sentence_that_opens_conditional_is_still_exempt(self):
        assert (
            invented_garments(
                "If you wear a watch, your boots work with it.",
                evidence_terms=OLD_MONEY,
                garment_nouns=NOUNS,
            )
            == []
        )

    def test_the_conditional_still_protects_what_follows_it(self):
        assert (
            invented_garments(
                "Wear a chore coat over it if you have one.",
                evidence_terms=OLD_MONEY,
                garment_nouns=NOUNS,
            )
            == []
        )


class TestAGarmentWordBeforeAnAbstractHeadIsAModifier:
    def test_the_flannel_direction_is_an_aesthetic_not_an_item(self):
        """`closing_i_polysemy_rugged_casual_r1` T1. The head is `direction`; she is naming a
        lane, not something in a closet."""
        assert (
            invented_garments(
                "Honestly, with what you've got, the burgundy pants, the denim jacket, the "
                "flannel direction, personality is already your thing.",
                evidence_terms=RUGGED,
                garment_nouns=NOUNS,
            )
            == []
        )

    def test_a_real_head_still_counts(self):
        rows = invented_garments(
            "With what you've got, the burgundy pants, the flannel, the denim jacket, "
            "personality is already your thing.",
            evidence_terms=RUGGED,
            garment_nouns=NOUNS,
        )
        assert heads(rows) == ["flannel"]
