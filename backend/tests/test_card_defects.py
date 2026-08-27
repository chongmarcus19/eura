"""W6 — the card defects, which share a root in how garment nouns come out of spoken text.

Two are fixed here and both are SCOPE or GRAMMAR corrections rather than word-list
additions, which is the standing rule: if a fix is "add the word to the list", ask what
class the word belongs to.

  POLYSEMY   "[CARD] them suits" from "The weight of them suits what you've got on", and
             "[CARD] boots suit" from "His boots suit the coat". `_used_as_a_verb` looked
             only FORWARD, at what follows the word. Both cases are decided by what is
             BEHIND it: a complete subject noun phrase, so the polysemous word is in the
             verb slot.

  NEGATION   "the white sneakers do not work here" carded the sneakers while she was
             recommending against them. `_NEGATION_RE` scopes forward only — the negator
             has to precede the piece — and English puts the negator AFTER the subject in
             the commonest frame there is.

The other two W6 defects are NOT addressed here, and that is a decision rather than an
oversight: relevance needs W2's act to reach the card gate, and cross-turn identity needs
the novelty check and the repeat suppressor to share one identity function rather than
disagreeing within a single turn.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.reference_card import extract_garments


class TestPolysemy:
    """A garment noun never modifies another garment noun across a finite-verb slot."""

    def test_a_pronoun_subject_makes_it_a_verb(self):
        """The reported defect, verbatim. It reproduces the known open one ("personality
        suits you") from the other direction — that one IS caught by the forward test, this
        one is not, because what follows here is "what"."""
        assert extract_garments("The weight of them suits what you've got on.") == []

    def test_a_garment_subject_makes_it_a_verb(self):
        assert extract_garments("His boots suit the coat.") == ["coat"]

    def test_the_known_open_defect_stays_fixed(self):
        assert extract_garments("That personality suits you.") == []

    @pytest.mark.parametrize(
        "line,want",
        [
            # A material modifier is not a garment, so the compound survives.
            ("That wool suit is sharp.", ["wool suit"]),
            # Neither word here is polysemous, so the rule is not even reachable.
            ("A shirt jacket works.", ["shirt jacket"]),
            ("The suit is sharp.", ["suit"]),
            ("Wear the boots.", ["boots"]),
            ("The tank works.", ["tank"]),
        ],
    )
    def test_real_garments_are_untouched(self, line, want):
        assert extract_garments(line) == want

    @pytest.mark.parametrize("line", ["I like those boots.", "These pants work."])
    def test_a_demonstrative_is_a_determiner_not_a_subject(self, line):
        """A regression I INTRODUCED, caught by the fixture: "those" and "these" can precede
        a noun, so treating them as subject pronouns lost a perfectly good card. Only
        pronouns that can never precede a noun are in the set."""
        assert extract_garments(line)


class TestNegationScopesBothWays:
    @pytest.mark.parametrize(
        "line",
        [
            "The white sneakers do not work here.",
            "The white sneakers don't work here.",
            "The sneakers are not right for this.",
            "The loafers would not work with that.",
        ],
    )
    def test_a_post_posed_negator_suppresses_the_piece(self, line):
        assert extract_garments(line) == [], line

    def test_the_forward_scope_still_works(self):
        assert extract_garments("Lose the white sneakers — go with the boots.") == ["boots"]

    def test_it_does_not_reach_back_across_a_clause_boundary(self):
        """The expensive failure mode, and the reason the clause end is tight on both sides.
        A recommendation silently dropped is invisible; a stray card is merely wrong."""
        assert extract_garments("The boots ground it, the sneakers do not work.") == ["boots"]
        assert extract_garments("The boots ground it. The sneakers do not work.") == ["boots"]

    def test_an_ordinary_positive_line_is_untouched(self):
        assert extract_garments("The boots ground it, the sneakers work.") == ["boots", "sneakers"]

    def test_a_plain_statement_of_fit_still_cards(self):
        """ "not" appearing nowhere means nothing to suppress — the negative control for a
        pattern that could easily over-fire on ordinary prose."""
        assert extract_garments("The chinos are wide.") == ["chinos"]
