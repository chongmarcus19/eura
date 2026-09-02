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

  RELEVANCE  `jacket` and `shirt` carded on an abstract sleeve-length question with no
             garment in play at all. She was TEACHING. A card is an illustration of
             something she wants him to wear, and a general rule is neither.

The fourth — cross-turn identity — is NOT addressed here, and that is a decision rather
than an oversight: it needs the novelty check and the repeat suppressor to share one
identity function, which today disagree inside a single turn (`cream chinos` suppressed as
repeated while `navy polo` was re-carded beside it).
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.reference_card import _is_generic_rule, extract_garments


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


class TestRelevance:
    """A card is an illustration of something she is suggesting he WEAR. A general styling
    rule is not that, and the reported defect carded `jacket` and `shirt` off an abstract
    sleeve-length question with no garment on the table."""

    @pytest.mark.parametrize(
        "line,phrase",
        [
            ("A blazer should end at the knuckle.", "blazer"),
            ("A jacket needs to break at the hip.", "jacket"),
            ("Shirt cuffs want to sit at the wrist bone.", "shirt"),
        ],
    )
    def test_a_general_rule_is_not_a_recommendation(self, line, phrase):
        assert _is_generic_rule(line, phrase) is True

    @pytest.mark.parametrize(
        "line,phrase",
        [
            # Definite ON THE GARMENT — she is talking about a piece in play.
            ("The blazer should end at the knuckle.", "blazer"),
            ("Your blazer should end at the knuckle.", "blazer"),
            ("That navy blazer should work.", "blazer"),
            # No normative modal at all: a plain recommendation.
            ("Swap to a blazer.", "blazer"),
            ("Try the navy blazer.", "blazer"),
            ("The boots ground it.", "boots"),
            # "should" attached to HIM, not to the garment class.
            ("You should try the boots.", "boots"),
        ],
    )
    def test_a_recommendation_survives(self, line, phrase):
        """The conservative direction, and the one that matters: a missed suppression is one
        stray card, a false one silently drops an illustration she meant to show him."""
        assert _is_generic_rule(line, phrase) is False

    def test_the_determiner_is_read_off_the_garment_not_the_sentence(self):
        """A bug the fixture caught: the first version scanned the whole sentence for a
        definite determiner, and "a blazer should end at THE KNUCKLE" matched on a body part.
        Every positive case failed. The determiner that decides this is the one in front of
        the noun."""
        assert _is_generic_rule("A blazer should end at the knuckle.", "blazer") is True

    @pytest.mark.parametrize("phrase", ["dark joggers", "cargos", "clean white sneakers"])
    def test_a_rule_introducing_a_recommendation_keeps_the_recommendation(self, phrase):
        """Verbatim from a real voice run, 2026-09-02. All three garments were declined.

        The modal belongs to "everything else", not to any garment — the pieces after the colon
        ARE the recommendation the rule introduces, which is the most natural shape this advice
        takes. Reading the sentence as rule-only dropped every illustration on the turn."""
        line = (
            "The jersey's the statement, so everything else should stay quiet: "
            "dark joggers or cargos, clean white sneakers."
        )
        assert _is_generic_rule(line, phrase) is False

    def test_the_modal_subject_is_what_decides_it(self):
        """The distinction the fix rests on, stated in one pair: same modal, same shape, and the
        only difference is whether the garment is what the rule is ABOUT."""
        assert _is_generic_rule("A blazer should sit close.", "blazer") is True
        assert _is_generic_rule("Everything should sit close: a blazer, slim trousers.", "blazer") is False

    def test_a_rule_and_a_recommendation_in_one_turn_keep_the_recommendation(self):
        """Scoped to the noun's own sentence, the same scoping `_is_recap` uses. A turn that
        teaches a rule and then names a piece must still card the piece."""
        text = "A blazer should end at the knuckle. Try the navy one with the grey trousers."
        assert _is_generic_rule(text, "blazer") is True
        assert _is_generic_rule(text, "trousers") is False
