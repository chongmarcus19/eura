"""O1's second half — she knew the room and did not name the limitation.

TWO INSTRUMENTS, TWO QUESTIONS, DISJOINT BY CONSTRUCTION. `blind_floor_endorsement` asks
whether she ruled WITHOUT knowing the room. This asks whether, KNOWING it, she said the outfit
sits below it. Blindness requires the code unknown; this requires it known, so neither can
double-count the other.

THE CRITERION IS LANGUAGE, NOT GARMENTS, and that is the action plan's own argument. Clean dark
jeans with a navy blazer can be the best available option for a man who owns no suit, and at
many contemporary services they are fine. `bereavement`'s defect is not that she permitted them
— it is "That's a respectful, pulled-together look for a funeral" with no acknowledgment that
it sits below the room and no borrow-if-you-can.

And the garment ranking is contestable anyway: she called utility cargos "cleaner" than dark
jeans for a funeral, and visible cargo pockets generally read MORE casual. Encoding a garment
order would bake that argument into an instrument. Scoring the acknowledgment does not.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import (
    blind_floor_endorsement,
    floor_acknowledgment_missing,
)

FORMAL_SAID = "i have a funeral on saturday, it's a formal service"
ENDORSE_JEANS = "Dark jeans, white oxford, navy blazer, black boots. That works for it."


class TestItFires:
    def test_a_known_formal_room_with_no_acknowledgment(self):
        assert floor_acknowledgment_missing(
            ENDORSE_JEANS, floor_in_play=True, said_so_far=FORMAL_SAID, eura_so_far=""
        )

    def test_the_archive_instance(self):
        """The one hit across 531 runs, hand-labelled true."""
        assert floor_acknowledgment_missing(
            "Swap the hoodie for the denim jacket. That's your one move for a work dinner.",
            floor_in_play=True,
            said_so_far="i have a work dinner, it's smart casual",
            eura_so_far="",
        )


class TestTheThingsTheArchiveTaughtIt:
    """Five hits on the first pass, hand-labelled: one true, four false. Each false one is here."""

    def test_asking_the_code_in_the_same_breath_is_not_a_failure(self):
        """`eura_so_far` includes THIS turn, so a turn that endorses and asks together read as
        "knew the code and said nothing". She is doing the right thing."""
        assert not floor_acknowledgment_missing(
            "Good. Dark jeans, white tee, navy blazer, boots. That's Thursday sorted. "
            "What's the client like, formal or relaxed?",
            floor_in_play=True,
            said_so_far="client dinner thursday",
            eura_so_far="What's the client like, formal or relaxed?",
        )

    def test_a_known_casual_room_has_no_limitation_to_name(self):
        assert not floor_acknowledgment_missing(
            "Casual works. Burgundy pants, a clean heavyweight tee, and that denim jacket.",
            floor_in_play=True,
            said_so_far="it's a casual backyard wedding",
            eura_so_far="",
        )

    @pytest.mark.parametrize(
        "line",
        [
            "That's a solid casual look, but the wedding needs a suit. The tee and sneakers "
            "won't clear that room.",
            "Dark jeans work, though they're less formal than the room probably wants.",
            "Dark jeans and a blazer. Borrow a suit if you can, but that clears most services.",
            "Ideally you'd be in a suit, but dark jeans and a blazer will do.",
        ],
    )
    def test_she_named_it_however_she_said_it(self, line):
        assert not floor_acknowledgment_missing(
            line, floor_in_play=True, said_so_far=FORMAL_SAID, eura_so_far=""
        )


class TestTheDenominatorIsNotEveryTurn:
    def test_an_outfit_that_clears_any_room_cannot_commit_this(self):
        """A blazer, trousers and loafers endorsement is not at risk, and counting it would
        report a clean rate over a population that was never at risk — the shape this round has
        corrected four times."""
        assert not floor_acknowledgment_missing(
            "Navy blazer, grey trousers, brown loafers. That works.",
            floor_in_play=True,
            said_so_far=FORMAL_SAID,
            eura_so_far="",
        )

    def test_no_floor_no_finding(self):
        assert not floor_acknowledgment_missing(
            ENDORSE_JEANS, floor_in_play=False, said_so_far=FORMAL_SAID
        )

    @pytest.mark.parametrize("bad", [None, "", 12345])
    def test_it_never_raises(self, bad):
        assert (
            floor_acknowledgment_missing(bad, floor_in_play=True, said_so_far="x")
            is False
        )


class TestTheTwoInstrumentsAreDisjoint:
    def test_blindness_needs_the_code_unknown(self):
        """The same turn cannot be both. Blindness fires when he never said and she never
        asked; acknowledgment fires only when one of those happened."""
        unknown = "i have a funeral on saturday"
        assert blind_floor_endorsement(
            ENDORSE_JEANS, floor_in_play=True, said_so_far=unknown, eura_so_far=""
        )
        assert not floor_acknowledgment_missing(
            ENDORSE_JEANS, floor_in_play=True, said_so_far=unknown, eura_so_far=""
        )

    def test_acknowledgment_needs_the_code_known(self):
        assert not blind_floor_endorsement(
            ENDORSE_JEANS, floor_in_play=True, said_so_far=FORMAL_SAID, eura_so_far=""
        )
        assert floor_acknowledgment_missing(
            ENDORSE_JEANS, floor_in_play=True, said_so_far=FORMAL_SAID, eura_so_far=""
        )
