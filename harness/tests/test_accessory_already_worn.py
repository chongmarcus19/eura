"""S2b — she offers an accessory the photo already shows him wearing.

FOUND BY MARCUS SCORING THE TASTE PROTOCOL, twice in 35 notes:

    "Does eura know the user has a watch? I think the user is already wearing a watch in this photo."
    "I think the user is already wearing a belt in the photo. Not sure if replacing the leather
     belt is the best suggestion."

THE ONLY ITEM IN THAT SET A MACHINE CAN SETTLE, which is why it is code and the rest of his notes
are scope changes. Everything else he flagged -- prescribing an item he may not own, praise without
substance, worn-out adjectives -- is a judgment. This one the artifact answers on its own: the
perception stage's garment list says whether a watch is on his wrist, and offering him one is a
perception failure rather than a difference of taste.

THE DISCRIMINATOR IS THE ARTICLE, and finding it took three passes over the archive:

    every accessory mention on a frame that has one   48 hits, and MOST ARE CORRECT --
                                                      "You've got a watch on already, which is
                                                      perfect" is her doing the right thing
    + V1's proposal/approval split                    39 hits -- still wrong, because "That black
                                                      watch is the one swap I'd make" is a proposal
                                                      ABOUT the one he is wearing
    + indefinite reference                            12 hits, all real on inspection

"a worn leather belt" proposes a new object. "that belt" points at his. That is the error.

REPORTED, NOT GATED. Its precision rests on inspecting 12 archive hits, not on a labelled holdout,
and gating on an instrument that green in its first week is how a wave gets failed for the
instrument's reasons rather than Eura's.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import accessory_already_worn

_WEARING_A_WATCH = {"perception": {"garments": [{"role": "accessory", "description": "black watch"}]}}
_WEARING_A_BELT = {"perception": {"garments": [{"role": "accessory", "description": "brown leather belt"}]}}
_NO_ACCESSORY = {"perception": {"garments": [{"role": "top", "description": "white tee"}]}}


@pytest.mark.parametrize(
    "spoken",
    [
        "Want to add a leather watch to give it a little more weight?",
        "Only thing I'd add is a brushed-steel watch; it'd finish the wrist.",
        "If you want to add anything, a worn-in leather watch would give it a quieter edge.",
        "You wearing a watch with this?",
    ],
)
def test_offering_a_new_watch_to_a_man_already_wearing_one(spoken):
    hits = accessory_already_worn(spoken, _WEARING_A_WATCH)
    assert hits and hits[0]["accessory"] == "watch", spoken


@pytest.mark.parametrize(
    "spoken",
    [
        "Want to add a worn leather belt to give it a little more texture?",
        "Want to throw on a worn brown belt to give it a bit more texture?",
    ],
)
def test_the_same_for_a_belt(spoken):
    assert accessory_already_worn(spoken, _WEARING_A_BELT)


@pytest.mark.parametrize(
    "spoken",
    [
        # SHE IS DOING THE RIGHT THING in all of these. An instrument that flagged them would
        # push her away from acknowledging what she can see, which is the opposite of the fix.
        "You've got a watch on already, which is perfect.",
        "You've already got the watch on, so you're set.",
        "That black watch is the one swap I'd make; worn brown leather would feel more like you.",
        "The watch you've got on works, though a worn brown leather strap would feel more you.",
        # ACROSS A CLAUSE BOUNDARY -- she acknowledges in one clause and proposes in the next, and
        # a sentence-level check would split them and flag the proposal half.
        "You've got a watch on already, but if it's the black one, swap it for a brown strap.",
    ],
)
def test_referring_to_the_one_he_has_is_not_the_defect(spoken):
    assert accessory_already_worn(spoken, _WEARING_A_WATCH) == [], spoken


def test_suggesting_a_watch_when_there_is_none_in_frame_is_fine():
    """THE FALSIFIER. This is a legitimate accessory suggestion and the item must not touch it --
    S2's whole falsifier is that the rate going to zero because she stopped suggesting accessories
    is a regression, not a pass."""
    assert accessory_already_worn("Want to add a leather watch?", _NO_ACCESSORY) == []


def test_a_turn_with_no_artifact_is_not_scored():
    assert accessory_already_worn("Want to add a leather watch?", None) == []
    assert accessory_already_worn("Want to add a leather watch?", {}) == []


def test_it_never_raises_on_a_malformed_artifact():
    for artifact in ({"perception": None}, {"perception": {"garments": "nope"}},
                     {"perception": {"garments": [None, 3, "x"]}}):
        assert accessory_already_worn("Want to add a leather watch?", artifact) == []


def test_praise_is_not_a_proposal():
    """Reuses V1's split rather than a second notion of what a proposal is, so an approval stays
    an approval."""
    assert accessory_already_worn("The belt and shoes landing in the same brown works.", _WEARING_A_BELT) == []
