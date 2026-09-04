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

_MARKER = "HE JUST TOLD YOU WHAT HE DOES NOT WEAR"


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
    assert "jewellery, watch" in p


def test_the_section_is_absent_when_he_named_nothing():
    assert _MARKER not in build_coaching_prompt({})
    assert "{named_categories}" not in build_coaching_prompt({})


def test_the_section_never_spells_the_thing_it_prevents():
    """THE REGRESSION, AND IT IS THE MOST IMPORTANT TEST IN THIS FILE.

    The first version quoted the failure in order to ban it -- 'No watch, no jewellery is not
    "no accessories"' and 'do not say "ever"'. The ON arm came back "Got it. No accessories,
    ever." The exact cdv3 line, verbatim, on a pack that read 3/3 on the OFF arm. Naming a
    phrase in order to forbid it puts the phrase in the context window, and the model reaches
    for the nearest thing there. Measured: S4 went 3/3 to 1/3 on the arm meant to fix it.

    So the section says what to DO and never spells what it is preventing.
    """
    p = build_coaching_prompt({"s4_named_categories": ["watch", "jewellery"]})
    section = p[p.index(_MARKER) : p.index(_MARKER) + 900]
    assert "accessories" not in section.lower()
    assert '"ever"' not in section.lower()
    assert "noted" not in section.lower()


def test_the_section_still_says_what_to_do():
    p = build_coaching_prompt({"s4_named_categories": ["watch"]})
    assert "Use exactly those words back" in p
    assert "the whole list" in p
    assert "half a sentence" in p, "an answer that grows is its own failure"
    assert "never wears something" in p, "the durable carve-out, or a real fact stops persisting"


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
