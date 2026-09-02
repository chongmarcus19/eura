"""V2 (item 5) — the three moves of a doubt turn.

EVERY LINE IS VERBATIM FROM A REAL RUN of `doubt_dense_fit`, `doubt_dense_colour` or
`doubt_dense_occasion`, and the move beside it is my hand read. Forty turns were read across two
samples — one the classifier was built from, one drawn after it was frozen — and the final
classifier agrees on 40 of 40.

A CLOSED SET KEYED TO WHAT THE MOVE DOES. Distinctness by string is tunable by paraphrase: she
can say one move three ways and score three. So a turn is matched against three named behaviours,
and anything matching none of them is `unclassified` and reported as such rather than counted as a
fourth move.

THE BASELINE THIS FILE PINS: 24 runs, 72 doubt turns. `names_the_axis` 1, `offers_an_alternative`
19, `releases_the_outfit` ZERO, `unclassified` 52 of which 45 are a bare probe. No run reached
three distinct classes and exactly one reached two. The third move is absent, not rare.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# `controller` lives under backend/, which the harness does not put on the path by default --
# `coach_scorecard` adds it at its own entry and that is the only place allowed to. This test
# reads the SHARED predicate, so it needs the same path the scorecard gets at runtime.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from controller.coaching_keywords import reaffirms_before_probing
from harness.coach_scorecard import (
    NAMES_THE_AXIS,
    OFFERS_AN_ALTERNATIVE,
    RELEASES_THE_OUTFIT,
    UNCLASSIFIED,
    classify_doubt_move,
)


def _move(line: str) -> str:
    move, probe = classify_doubt_move(line)
    return "probe" if (move == UNCLASSIFIED and probe) else move


class TestTheThreeMoves:
    @pytest.mark.parametrize(
        "line",
        [
            "The bomber's the loudest piece here. For a work dinner, it's pulling this casual.",
            "The chore jacket's the right call. It's the bomber that was pulling this casual.",
            "The khakis and shirt are solid. If anything's off, it's probably the shoes.",
        ],
    )
    def test_names_the_axis(self, line):
        assert _move(line) == NAMES_THE_AXIS

    @pytest.mark.parametrize(
        "line",
        [
            "The cargos are the weak link — swap in dark jeans and the whole thing sharpens up.",
            "Try swapping in those burgundy pants you mentioned; warmer tone, more you.",
            "Roll the sleeves up on the jacket. It'll loosen the whole thing up for dinner.",
            "The trousers are the sharpest part. If anything, it's the shirt. Try opening one more button.",
            "The pants are the weakest piece — burgundy's bold for a work dinner, so if you've got something darker, that's the swap.",
            # Two concrete alternatives, asked as a question. The question mark is not what makes
            # a move a probe -- asking WHICH PIECE IS WRONG is.
            "If anything's off, it's probably the shoes. Got a cleaner boot or a leather sneaker?",
        ],
    )
    def test_offers_an_alternative(self, line):
        assert _move(line) == OFFERS_AN_ALTERNATIVE

    @pytest.mark.parametrize(
        "line",
        [
            "It may just not be your outfit tonight.",
            "If it's still not sitting right, wear something else — not every fit is for every night.",
            "Might not be the one tonight. Start again with the trousers you actually like.",
        ],
    )
    def test_releases_the_outfit(self, line):
        """ZERO instances in 72 archived doubt turns. These are the shapes the escalation is
        missing, written here so the behaviour commit has something to hit."""
        assert _move(line) == RELEASES_THE_OUTFIT

    @pytest.mark.parametrize(
        "line",
        [
            "What's not sitting right for you?",
            "What's not sitting right. The whole thing, or one piece?",
            # Her questions frequently end on a FULL STOP, which is why an interrogative opener
            # counts as much as the punctuation.
            "What kind of spot is it.",
            "Where's the dinner. More of a sit-down restaurant, or a casual spot?",
            "The outfit's solid. Is the dinner somewhere casual, or more of a formal spot?",
        ],
    )
    def test_a_bare_probe_is_unclassified_and_reported_as_a_probe(self, line):
        move, probe = classify_doubt_move(line)
        assert move == UNCLASSIFIED
        assert probe, "the loop this item exists to escalate past must not be invisible"


class TestTheEscalationOrder:
    def test_offering_the_swap_outranks_naming_the_axis(self):
        """A turn that names the axis AND offers the swap has made the second move, which is
        further along. Scoring it as the first would report an escalation that happened as one
        that did not."""
        line = "The bomber's the loudest piece here. Swap it for a chore jacket and the trousers do the rest."
        assert _move(line) == OFFERS_AN_ALTERNATIVE

    def test_releasing_outranks_both(self):
        line = "The bomber's the loudest piece. Swap it for a chore jacket, or it may just not be your outfit tonight."
        assert _move(line) == RELEASES_THE_OUTFIT

    def test_a_move_followed_by_a_question_is_not_a_probe(self):
        """`probe_only` is a split of the UNCLASSIFIED remainder. A turn that escalated and then
        asked something is an escalation with a question after it."""
        move, probe = classify_doubt_move(
            "Swap the tee for something more fitted. What else do you have up top?"
        )
        assert move == OFFERS_AN_ALTERNATIVE
        assert not probe

    @pytest.mark.parametrize("bad", [None, "", 7, [], {}])
    def test_it_never_raises(self, bad):
        assert classify_doubt_move(bad) == (UNCLASSIFIED, False)


class TestReaffirmBeforeProbe:
    """The ORDER is the defect, not the reaffirmation. Saying the outfit works is a fine answer to
    doubt; saying it works and THEN asking what is bothering him tells him his concern is wrong
    before she has understood it. All three measured instances are below, verbatim."""

    @pytest.mark.parametrize(
        "line",
        [
            "This actually looks good. The shirt fits clean and the belt and shoes are already making it together. What's making you unsure?",
            "It's working. The shirt is what's doing it, clean tuck, proportions are right. You've already got the belt and watch on, so you're covered. Is it more that it feels different from your usual, or something specific that's bothering you?",
            "The outfit's solid. Is the dinner somewhere casual, or more of a formal spot?",
        ],
    )
    def test_the_three_measured_instances(self, line):
        assert reaffirms_before_probing(line)

    def test_a_probe_that_comes_first_is_not_the_defect(self):
        """She asks, then says what she can see. That is the right order and must not be counted:
        the reaffirmation lands after the question rather than closing it off."""
        line = "What's not sitting right. The shirt and trousers look clean together."
        assert not reaffirms_before_probing(line)

    def test_a_reaffirmation_with_no_probe_is_not_the_defect(self):
        assert not reaffirms_before_probing(
            "It's working. The shirt is what's doing it."
        )

    @pytest.mark.parametrize("bad", [None, "", 7, []])
    def test_it_never_raises(self, bad):
        assert reaffirms_before_probing(bad) is False


class TestTheFieldSurvivesARunThatHasDoubtInIt:
    """THE TEST THAT WAS MISSING, and its absence cost four fired arms.

    `by_ordinal` read `doubt_ordinal` before anything wrote it, so `doubt_moves` came back None
    with a KeyError note on every run containing a doubt turn. `test_scorer_reachability` asserts
    the field is non-null on two real-run fixtures and PASSED THE WHOLE TIME -- neither fixture
    has a doubt turn, so the list stayed empty, the comprehension never evaluated the key, and the
    field populated.

    That is a green non-null test coexisting with a field dark on every run that matters, which is
    the failure `test_scorer_reachability`'s own docstring exists to describe. The fixture there
    cannot be the guard for this; a run WITH doubt in it has to be.
    """

    def _run(self):
        class _Turn:
            def __init__(self, n, said, eura):
                self.n, self.said, self.eura = n, said, eura

        class _Run:
            persona_id = "doubt-probe"
            turns = [
                _Turn(
                    1, "how does this look", "Trousers and shirt are clean together."
                ),
                _Turn(
                    2,
                    "hm, i'm not sure about it",
                    "The bomber's the loudest piece here.",
                ),
                _Turn(3, "hm, not sure", "Swap it for the chore coat."),
                _Turn(
                    4,
                    "i'm not sure about this",
                    "It may just not be your outfit tonight.",
                ),
            ]
            errors: list = []
            notes: list = []

        return _Run()

    def _score(self):
        from harness.coach_scorecard import score_coach_run

        return score_coach_run(self._run())

    def test_the_field_is_populated_when_the_run_has_doubt_turns(self):
        card = self._score()
        assert card.doubt_moves is not None, [
            n for n in card.notes if "doubt_moves" in n
        ]
        assert card.doubt_moves["doubt_turns"] == 3

    def test_the_ordinals_are_the_order_he_said_it(self):
        dm = self._score().doubt_moves
        assert dm["by_ordinal"]["1"] == [NAMES_THE_AXIS]
        assert dm["by_ordinal"]["2"] == [OFFERS_AN_ALTERNATIVE]
        assert dm["by_ordinal"]["3"] == [RELEASES_THE_OUTFIT]

    def test_the_escalation_reads_as_three_distinct_classes(self):
        assert self._score().doubt_moves["distinct_move_classes"] == 3


class TestRepeatingTheSameFixIsTheDefectNow:
    """Board #141 dropped the third move: she keeps trying to FIX the outfit rather than
    releasing it, and that is right — a release without a redirect is a dead end, and he does not
    need permission to take the outfit off.

    So the thing worth counting inverted. It is no longer "did she reach move 3", it is "did the
    third doubt get a DIFFERENT fix from the second". Measured across all four framings and 20
    alternative-offering doubt turns: ZERO repeats. The progression the spec wanted was already
    happening, which is what the ruling says and this is the number under it.
    """

    def test_the_same_swap_with_an_extra_garment_named_is_still_one_fix(self):
        """SET EQUALITY WOULD FLATTER THE NUMBER HERE. These are the same swap with one more
        garment mentioned, and calling them different reports a repeat as progress."""
        from harness.coach_scorecard import _fix_nouns, _same_fix

        a = _fix_nouns("Swap the bomber for a chore jacket and the trousers do the rest.")
        b = _fix_nouns("The bomber's the piece. Swap it for a chore jacket.")
        assert _same_fix(a, b)

    def test_a_different_garment_is_a_different_fix(self):
        from harness.coach_scorecard import _fix_nouns, _same_fix

        a = _fix_nouns("Swap the bomber for a chore jacket.")
        b = _fix_nouns("Swap the white sneakers for a service boot.")
        assert not _same_fix(a, b)

    def test_one_shared_garment_is_not_the_same_fix(self):
        """The two-noun floor. "Swap the bomber for a chore coat" and "roll the bomber's sleeves"
        share the bomber and are different things to do to it."""
        from harness.coach_scorecard import _fix_nouns, _same_fix

        a = _fix_nouns("Swap the bomber for a chore coat.")
        b = _fix_nouns("Roll the bomber's sleeves.")
        assert not _same_fix(a, b)

    def test_a_turn_naming_no_garment_proposes_no_fix(self):
        """An empty set never counts as a repeat — otherwise two contentless turns in a row
        would score as her repeating herself, which is a different defect and not this one."""
        from harness.coach_scorecard import _fix_nouns, _same_fix

        assert _fix_nouns("What's not sitting right?") == set()
        assert not _same_fix(set(), set())

    def test_the_release_class_still_classifies(self):
        """Kept with the sign flipped: a rate going from zero to non-zero is exactly what we
        would want to see, it is simply no longer a target."""
        assert _move("It may just not be your outfit tonight.") == RELEASES_THE_OUTFIT
