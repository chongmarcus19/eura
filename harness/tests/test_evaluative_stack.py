"""V3-REOPENED — she stacks evaluative adjectives and names nothing.

FROM MARCUS'S TASTE-PROTOCOL NOTES, four of them:

    "Maybe instead of just clean sharp confident, eura can be more descriptive of what she likes.
     clean sharp confident are just very generic and eura doesn't come off as observant"
    "She loves saying 'sharp'."
    "right read but little substance in her response. It needs substance but still concise"

V3 WAS CLOSED LAST ROUND, ON AN INSTRUMENT. `formulae` counts named FORMULAS -- "the whole fit",
"doing everything" -- and by that measure the item closed. The founder's read disagrees, and the
S1 score is why he can: EVERY ONE of these is a `partial` on a frame she READ CORRECTLY. She names
the right garment and then describes it with adjectives. A gate that counts false statements will
never see that, and neither will one that counts seven specific phrases.

SO THIS COUNTS THE SHAPE, NOT THE PHRASE. Measured over 2,643 archived turns: `clean` appears in
11.5%, `solid` 5.6%, `sharp` 2.9%, and the stack fires on 3.4%. Unlike the four occasion and
commerce items on this branch, it has a real local base rate -- because it is on the persona the
archive is 87% made of.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import evaluative_stack


@pytest.mark.parametrize(
    "spoken",
    [
        "Clean, sharp, confident. That works.",
        "Solid shirt. Clean, unfussy, totally yours to wear.",
        "This is solid for dinner. It feels considered without being fussy.",
    ],
)
def test_a_stack_with_nothing_underneath_it_fires(spoken):
    assert len(evaluative_stack(spoken)) >= 2, spoken


@pytest.mark.parametrize(
    "spoken",
    [
        # THE FALSIFIER. Adjectives ARE allowed when she says why -- the item is about substance,
        # not about her having no opinions.
        "Clean and sharp because the shorter jacket keeps the waist visible.",
        "Solid and easy — the wider leg balances the heavier boot.",
        "Sharp. The collar structure is what stops it reading casual.",
    ],
)
def test_a_stack_that_names_a_mechanism_is_fine(spoken):
    assert evaluative_stack(spoken) == [], spoken


@pytest.mark.parametrize("spoken", ["Clean shirt.", "That's solid.", "Sharp."])
def test_one_adjective_is_ordinary_speech(spoken):
    """Flagging a single `clean` would push her toward not having opinions, which is the opposite
    of the fix."""
    assert evaluative_stack(spoken) == [], spoken


def test_a_real_observation_is_not_a_stack():
    assert evaluative_stack("The trousers are what's making it. Everything else follows.") == []


def test_repeats_of_one_adjective_are_not_a_stack():
    """Two of the SAME word is repetition, which `repeated_lines` owns. This item is about variety
    of assertion with no observation, so the set is deduplicated."""
    assert evaluative_stack("Clean. Really clean. Clean lines.") == []


def test_it_never_raises():
    for junk in ("", None, 3, "…"):
        assert evaluative_stack(junk) == []
