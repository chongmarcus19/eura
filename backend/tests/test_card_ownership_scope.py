"""M2 (item 3) — a card may not sell him a garment the same turn says he owns.

MEASURED ACROSS THE ARCHIVE, not constructed: 78 cards in 38 runs, and the exit criterion is
ZERO cards on a garment the turn asserts he owns. Two survived, both on `own_then_buy`, and both
are below verbatim. The suppression machinery was working everywhere else — `already_owned` fired
89 times and `claimed_all_owned` 61 — which is why the two that got through were invisible to
every count.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.reference_card import claims_all_owned, extract_garments  # noqa: E402


class TestOwnershipIsAFactAboutTheGarment:
    """Every suppression marks TOKEN SPANS, so a garment she names twice in one turn was
    suppressed on the mention carrying the cue and free on the other."""

    def test_a_garment_named_twice_is_owned_on_both_mentions(self):
        """Verbatim, `own_then_buy` T3. `already_owned` fired on "the white oxford" and `carded`
        fired on the same garment in the recap list two clauses later — both outcomes, one turn,
        one garment."""
        text = (
            "You do. The white oxford I flagged is in your wardrobe. Blazer, grey trousers, "
            "white oxford, brown loafers. You're not buying anything."
        )
        assert not any("oxford" in g for g in extract_garments(text))

    def test_the_other_garments_in_the_recap_are_unaffected(self):
        """The promotion is per-GARMENT, not per-turn-blanket. Nothing else in that sentence was
        claimed as owned by the cue, so a rule that silenced the whole turn would be hiding the
        defect rather than fixing it."""
        text = (
            "You do. The white oxford I flagged is in your wardrobe. Blazer, grey trousers, "
            "white oxford, brown loafers."
        )
        got = extract_garments(text)
        assert any("blazer" in g for g in got)
        assert any("trousers" in g for g in got)

    def test_only_ownership_is_promoted_never_negation(self):
        """A negation is genuinely LOCAL. "not the black boots, the brown ones" names the same
        garment twice and means opposite things about the two mentions; promoting that would
        suppress the piece she is actually recommending."""
        text = "Not the black boots. The brown boots are the ones for this."
        assert any("boot" in g for g in extract_garments(text))


class TestTheOutfitIsATotality:
    """`the whole thing` was in the totality list and `the outfit` was not, which is the far more
    common way she says it."""

    def test_already_got_the_outfit_is_a_whole_outfit_claim(self):
        """Verbatim, `own_then_buy` T2. B1 passed, and the recap list behind it carded the oxford
        he had just been told he owns."""
        assert claims_all_owned(
            "Nothing, actually. You've already got the outfit. Blazer, trousers, loafers, white oxford."
        )

    @pytest.mark.parametrize(
        "line",
        [
            "I have got the outfit ready for you.",
            "You want the outfit to feel considered.",
            "The outfit works for a client dinner.",
        ],
    )
    def test_it_takes_an_ownership_claim_too_not_just_the_word(self, line):
        """`the outfit` alone is not a claim about whose it is. Without the ownership half this
        would silence every turn that says the word."""
        assert not claims_all_owned(line)


class TestTieIsAGarmentAndAlsoAVerb:
    """`tie` was missing from the vocabulary, and the sentence in the same pack is why: "a leather
    belt in tan or cognac TO TIE THE LOAFERS TOGETHER". Adding the noun without the verb rule
    would have sold him a necktie out of a clause about a belt."""

    def test_the_infinitive_with_an_object_is_a_verb(self):
        got = extract_garments(
            "The one thing worth adding is a leather belt in tan or cognac to tie the loafers together."
        )
        assert not any("tie" in g for g in got), got
        assert any("belt" in g for g in got), got

    def test_a_bare_preposition_before_a_garment_is_not_an_infinitive(self):
        """ "switch TO BOOTS" — `to` before a polysemous word is an infinitive marker only when a
        noun phrase follows it."""
        assert any("boot" in g for g in extract_garments("Switch to boots for dinner."))


class TestTieIsBothAGarmentAndAVerb:
    """M2's other half. "A navy knit tie" reached the card path as item_name NAVY KNIT and the
    lookup returned a GREATS ROYALE KNIT SNEAKER — the collision the report names on runs 68 and
    72, still sitting in the archive. `tie` was not in `GARMENT_NOUNS`, so the compound walk,
    which heads RIGHTMOST through adjacent garment nouns, stopped on `knit`.

    IT COULD NOT BE ADDED UNTIL THE VERB GUARD LEARNED TO ASK WHAT FOLLOWS. `_used_as_a_verb`
    stated an invariant in its own comment — "`_POLYSEMOUS_GARMENTS` carries none of the words
    that head a real garment compound" — and `tie` breaks it: "knit tie" is a real compound with a
    polysemous head. With `tie` added and nothing else changed, "A navy knit tie" extracted
    NOTHING, because the guard read `knit` as a subject and `tie` as a finite verb.
    """

    def test_the_collision_resolves_to_the_right_garment(self):
        got = extract_garments("A navy knit tie. Adds polish to the blazer-and-oxford combo.")
        assert got == ["navy knit tie"], got

    def test_the_belt_clause_still_does_not_card_a_tie(self):
        """Same pack, two turns apart. The infinitive rule is what holds this one."""
        got = extract_garments(
            "The one thing worth adding is a leather belt in tan or cognac to tie the loafers together."
        )
        assert not any("tie" in g for g in got), got
        assert any("belt" in g for g in got), got

    @pytest.mark.parametrize(
        "line,want",
        [
            # THE TWO DEFECTS THE SUBJECT TEST EXISTS FOR. Both keep working: a finite verb has
            # an object or a complement behind it.
            ("His boots suit the coat.", ["coat"]),
            ("The weight of them suits what you've got on.", []),
            ("That personality suits you.", []),
            # And a compound whose head is polysemous is a noun phrase, because nothing follows.
            ("A navy knit tie.", ["navy knit tie"]),
        ],
    )
    def test_the_object_test_separates_the_verb_from_the_compound_head(self, line, want):
        """ "his boots SUIT the coat" and "a navy knit TIE." are the same three tokens in the same
        order — determiner, garment noun, polysemous garment noun. Nothing to the LEFT can
        separate them, which is why the rule now looks right."""
        assert extract_garments(line) == want
