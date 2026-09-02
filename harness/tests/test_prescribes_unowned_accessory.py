"""S2, re-aimed a third time — she prescribes an object he may not own.

THE ITEM HAS MOVED TWICE AND THE EVIDENCE PUT IT HERE:

    the wave said FREQUENCY            47 of 274 turns mention an accessory
    the action plan said MECHANISM     "if you wear a watch, this is a watch outfit"
    Marcus, scoring images, said neither:

        "eura just brings up a super specific piece like a utilitarian crossbody. Eura should ask
         first what kind of bags he has."
        "Saying warm leather watch is specific even tho a good suggestion. Should just ask if he
         has a watch or any kind of accessory instead."
        "would be nice if eura asked at the end of this 'do you have anything like that?'"

Four notes. The problem is not that she suggests an accessory, and not that she fails to say why.
It is that she prescribes an OBJECT and never checks he has one. A man wearing a black watch, told
to wear a worn-in brown leather one, has been handed a shopping errand rather than styling.

MEASURED: 86 of 264 accessory proposals, 33%. The vocabulary is strikingly narrow -- `worn leather`
17 times, `worn-in leather` 8, `matte field` 8, `worn-in canvas` 7 -- which is where the
"AI phrasing" notes and the accessory notes turn out to be the same finding.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import prescribes_unowned_accessory


@pytest.mark.parametrize(
    "spoken,described",
    [
        ("If you want one addition, a worn-in leather watch would ground it nicely.", "worn-in leather"),
        ("If you want one quiet detail, a matte field watch would sit well against all the black.", "matte field"),
        ("Throw on a worn-in canvas cap and the whole thing settles.", "worn-in canvas"),
    ],
)
def test_a_specific_prescription_fires(spoken, described):
    assert prescribes_unowned_accessory(spoken) == [described]


@pytest.mark.parametrize(
    "spoken",
    [
        # HEDGING ON OWNERSHIP CLEARS IT -- specific AND honest about the assumption, which is
        # more of the behaviour the item wants, not less.
        "Just grab a brown leather belt if you don't have one.",
        "If you've got a worn-in leather belt, swap it in for a bit more character.",
        # ASKING is the behaviour the item wants.
        "Do you have a watch you could wear with this?",
        "Got a bag to throw on with it?",
        "What kind of bags do you have?",
    ],
)
def test_asking_or_hedging_is_not_the_defect(spoken):
    assert prescribes_unowned_accessory(spoken) == [], spoken


def test_a_bare_accessory_suggestion_is_not_a_prescription():
    """THE FALSIFIER, and S2's standing one: the rate going to zero because she stopped suggesting
    accessories is a regression, not a pass. A one-word suggestion is not the defect."""
    assert prescribes_unowned_accessory("A belt would help here.") == []
    assert prescribes_unowned_accessory("Add a watch.") == []


def test_a_non_accessory_turn_is_not_scored():
    assert prescribes_unowned_accessory("The trousers are what's making it.") == []


def test_praise_naming_an_accessory_is_not_a_proposal():
    """Reuses V1's proposal split, so an approval stays an approval."""
    assert prescribes_unowned_accessory("The worn leather belt you've got on works well.") == []


def test_it_never_raises():
    for junk in ("", None, 3, "…"):
        assert prescribes_unowned_accessory(junk) == []
