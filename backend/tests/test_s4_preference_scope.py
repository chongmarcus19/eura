"""S4: he named two categories and she answered with their superset.

`cdv3_rejection_streetwear_r1` T3. He says "no watch, no jewellery, i don't wear any of that"
and she answers "Noted. No accessories, ever." Two things went wrong in six words: the scope
widened from two named categories to the whole superset, and a session statement became
permanent, out loud.

ONLY HALF OF IT SURVIVES ON THIS TREE, AND THE ITEM IS SCOPED TO THAT HALF. The OFF-arm
baseline read 3/3 on the spoken observable, and a direct persistence check --
`reset -> set_profile -> send_message -> end_session -> inspect_state` -- found `known_facts`
EMPTY. Nothing leaked, and the "ever" is gone. What still reproduces is the widening: measured
on this tree, "no watch, no jewellery" came back as "Noted. No accessories."

So the fix is narrow on purpose. Building a persistence guard for a leak that does not happen
would be a fix with no defect, and it would be reported as a pass by a scorer with nothing to
measure.
"""

import pytest

from controller.coaching_keywords import named_categories, widens_scope
from prompts.eura_coaching_system import build_coaching_prompt

_MARKER = "HE NAMED SPECIFIC THINGS"


@pytest.mark.parametrize(
    "said,expected",
    [
        ("no watch, no jewellery, i don't wear any of that", ["jewellery", "watch"]),
        ("i don't wear rings or bracelets", ["bracelet", "ring"]),
        ("no accessories at all", []),
        ("i like navy", []),
    ],
)
def test_the_categories_he_named(said, expected):
    assert named_categories(said) == expected


def test_the_superset_is_not_a_synonym():
    """A belt is an accessory and he did not mention belts."""
    his = named_categories("no watch, no jewellery")
    assert widens_scope("Noted. No accessories, ever.", his) is True
    assert widens_scope("Got it, none of that.", his) is False
    assert widens_scope("No watch, no jewellery then.", his) is False


def test_it_does_not_fire_when_he_used_the_superset_himself():
    """The defect is her generalising, not the word appearing."""
    assert widens_scope("No accessories then.", named_categories("no accessories at all")) is False


def test_the_section_names_back_what_he_said():
    p = build_coaching_prompt({"s4_named_categories": ["jewellery", "watch"]})
    assert _MARKER in p
    assert "He said: jewellery, watch" in p


def test_the_section_is_absent_when_he_named_nothing():
    assert _MARKER not in build_coaching_prompt({})
    assert "{named_categories}" not in build_coaching_prompt({})


def test_the_section_forbids_narrating_the_recording():
    """ "Noted. No accessories, ever" is a bad line even when the fact is right."""
    p = build_coaching_prompt({"s4_named_categories": ["watch"]})
    assert "DO NOT NARRATE THE RECORDING" in p
    assert "filing-cabinet talk" in p
    assert "the next outfit does not have one in it" in p


def test_the_section_forbids_inventing_permanence():
    p = build_coaching_prompt({"s4_named_categories": ["watch"]})
    assert 'Do not say "ever" on his behalf' in p
    assert "I never wear" in p, "the carve-out has to be there or a real durable fact stops persisting"


@pytest.mark.parametrize("junk", [None, "", 42, [], {"a": 1}])
def test_nothing_raises(junk):
    assert named_categories(junk) == []
    assert widens_scope(junk, ["watch"]) is False
    assert widens_scope("text", junk) is False


def test_the_flag_defaults_off():
    import os

    from controller.s_flags import S4_PREFERENCE_SCOPE, s_on

    os.environ.pop(S4_PREFERENCE_SCOPE, None)
    assert s_on(S4_PREFERENCE_SCOPE) is False
