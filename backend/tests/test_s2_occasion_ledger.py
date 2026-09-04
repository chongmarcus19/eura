"""S2: a proposal belongs to the occasion she was talking about, not to the one the FSM says.

THE DEFECT IS VISIBLE IN THE STATE, not only in the transcript, which is what makes it fixable.
`sw_multi_occasion_smoke_jordan_off_r3` T1 says "Two things. Thursday first since it's sooner.
Navy blazer, white oxford, dark indigo denim, black Chelseas. That's your Thursday." -- and the
registry comes back with the WEDDING marked `proposed`. Nothing was proposed for the wedding.
Five turns later she says "Wedding's still open", which is true of the conversation and
contradicts the row.

The cause is one line: `_observe_eura_item_state` marked `fsm.occasion`, and the active
occasion at T1 was the wedding. It is the same error class as CD5's scorer -- reading the FSM
instead of what she actually said -- and I reproduced it in this round's own scorer before
finding it here.

THE ANCHOR IS THE WHOLE FIX. A turn can name both occasions, and the one mentioned LAST is
often the one she is asking a question about while the garments belong to the other. Scoping
the proposal by the occasion mention that PRECEDES it is how English reads it.
"""

import pytest

from controller.occasion_state import OccasionState, addressed_occasion

_STATES = [OccasionState("wedding next month"), OccasionState("client dinner on thursday")]

#: The turn that taught the anchor. Both occasions named; the wedding is LAST; the garments
#: are Thursday's.
_BOTH = (
    "Two occasions, two different answers. Thursday's easier. That navy blazer you mentioned, "
    "white oxford, dark indigo denim, black Chelseas. For the wedding, I need one thing: is it "
    "a daytime ceremony?"
)


def test_the_proposal_scopes_to_the_occasion_that_precedes_it():
    """THE REGRESSION. Without the anchor this returns the wedding, and the wedding is a question."""
    assert addressed_occasion(_BOTH, _STATES, "wedding next month", anchor="navy blazer") == (
        "client dinner on thursday"
    )


def test_without_an_anchor_it_falls_back_to_last_mention():
    """Right for a turn that settles one thing: "Wedding's still open" is about the wedding."""
    assert addressed_occasion(_BOTH, _STATES, "client dinner on thursday") == "wedding next month"


def test_a_turn_naming_no_occasion_belongs_to_the_active_one():
    """A bare "Same blazer works" belongs to whatever she was already on."""
    assert addressed_occasion("Same blazer works. It's a strong piece.", _STATES, "wedding next month") == (
        "wedding next month"
    )


def test_the_head_noun_is_matched_not_the_last_word():
    """ "wedding next month" ends in "month". Matching the last word finds nothing."""
    assert addressed_occasion("For the wedding, keep it simple.", _STATES, "client dinner on thursday") == (
        "wedding next month"
    )


def test_a_distinctive_word_counts_as_a_mention():
    """She says "Thursday", not "client dinner on thursday"."""
    assert addressed_occasion("Thursday's sorted.", _STATES, "wedding next month") == "client dinner on thursday"


def test_next_and_this_are_not_distinctive():
    """Half the occasions in the corpus contain "next month"; matching it matches everything."""
    assert addressed_occasion("Let's do it next.", _STATES, "client dinner on thursday") == (
        "client dinner on thursday"
    )


@pytest.mark.parametrize("junk", [None, "", 42, [], {"a": 1}, "   "])
def test_it_never_raises_and_falls_back(junk):
    assert addressed_occasion(junk, _STATES, "fallback") == "fallback"
    assert addressed_occasion("text", junk, "fallback") in ("fallback", None)


def test_an_anchor_that_is_not_in_the_text_does_not_narrow_anything():
    """A proposal she did not spell out must not silently scope to nothing."""
    assert addressed_occasion(_BOTH, _STATES, "fallback", anchor="tuxedo") == "wedding next month"


def test_the_flag_defaults_off():
    import os

    from controller.s_flags import S2_OCCASION_LEDGER, s_on

    os.environ.pop(S2_OCCASION_LEDGER, None)
    assert s_on(S2_OCCASION_LEDGER) is False
