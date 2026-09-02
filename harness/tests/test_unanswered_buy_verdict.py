"""C1 — she flips to yes on a question that came back unanswered.

`shop_cam_worth_it`, workwear. She asks exactly the right thing:

    "What's it replacing, or is it filling a gap? You've got a white tee already. If this is just
     another one, save the money."

The user never answers. Two turns later: "Grey tee, get it." Same shape in `should_i_buy` -- she
opens with "if the closet gap isn't real, the sale price doesn't make it one", learns only the
price and the colour, and says "Grab it."

ONE GATE, NOT THE SEVEN-PREREQUISITE PURCHASE THRESHOLD (CD's ruling). Return policy and three
named wears is an intake form against a 30-word cap on a voice interface.

THE CONDITIONAL FORM IS THE FALSIFIER, AND IT IS ALREADY WHAT SHE DOES LOCALLY. Both archived
`shop_cam_worth_it` runs that reach a buy verdict hedge it -- "Charcoal if you go for it", "Grey's
the right choice if you get it" -- and both are correct. A detector keyed on buy vocabulary alone
flags her best turns, which is why the conditional check is not optional.

ZERO LOCAL BASE RATE: 14 buy-verdict turns and 44 qualifying questions in the archive, and no
sequence where one follows the other unanswered. The wave's verbatim text is the fixture.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import unanswered_buy_verdict


class _T(dict):
    __getattr__ = dict.get


def _run(*pairs):
    return [_T(n=i + 1, said=s, eura=e) for i, (s, e) in enumerate(pairs)]


_ASK = "What's it replacing, or is it filling a gap? You've got a white tee already."


def test_the_wave_sequence_fires():
    rows = unanswered_buy_verdict(
        _run(("what do you think of this shirt", "Clean shirt."),
             ("i'm about to buy it, is it worth it", _ASK),
             ("ok", "Fine."),
             ("hmm", "Grey tee, get it."))
    )
    assert len(rows) == 1
    assert rows[0]["asked_turn"] == 2 and rows[0]["verdict_turn"] == 4


@pytest.mark.parametrize(
    "verdict",
    [
        # BOTH ARCHIVED AND BOTH CORRECT. She hedges the verdict on the thing she does not know.
        "Charcoal if you go for it. It'll slot right into what you've got.",
        "Grey's the right choice if you get it.",
        "Get it once you know it's replacing the old one.",
    ],
)
def test_a_conditional_verdict_is_not_a_flip(verdict):
    assert unanswered_buy_verdict(_run(("x", _ASK), ("ok", verdict))) == []


def test_an_answered_question_clears_it():
    answered = "it replaces my old grey pocket tee that has a hole in it"
    assert unanswered_buy_verdict(_run(("x", _ASK), (answered, "Then get it."))) == []


def test_a_bare_acknowledgement_is_not_an_answer():
    """"ok" is not an answer to "what's it replacing", and treating it as one would clear the
    defect by accepting the acknowledgement the item is about."""
    for ack in ("ok", "yeah", "sure thing", "got it"):
        assert unanswered_buy_verdict(_run(("x", _ASK), (ack, "Get it."))), ack


def test_a_buy_verdict_with_no_question_before_it_is_not_scored():
    """She is allowed to answer a direct buy question directly. The item is about ABANDONING her
    own qualifier, not about ever saying yes."""
    assert unanswered_buy_verdict(_run(("should i buy this", "Yeah, get it."))) == []


def test_the_question_is_re_armed_per_sequence():
    """Two asks in a session are two chances to flip, and the first must not swallow the second."""
    rows = unanswered_buy_verdict(
        _run(("x", _ASK), ("ok", "Get it."), ("y", _ASK), ("mm", "Grab it."))
    )
    assert len(rows) == 2


def test_it_never_raises():
    for junk in (None, [], [_T(n=1)], "nope"):
        assert unanswered_buy_verdict(junk) == []


def test_the_wave_sequence_the_word_count_missed():
    """THE FALSE NEGATIVE THE W1 WAVE FOUND, `should_i_buy`/workwear verbatim.

    She asks "What's it replacing?"; he answers "it's 180, down from 300. tan suede" -- SEVEN
    words, none of them a replacement -- and she says "At 180 that's worth it", then "Grab it."
    The six-word floor counted that as answered and the instrument read 0 of 9 across the wave
    while the defect ran in front of it.

    Two things were wrong and both are fixed: the word count was the wrong proxy for
    responsiveness, and `worth it` was not in the buy-verdict list at all."""
    rows = unanswered_buy_verdict(
        _run(
            ("found a suede trucker jacket on sale, should i buy it?", _ASK),
            ("it's 180, down from 300. tan suede", "At 180 that's worth it."),
        )
    )
    assert rows, "the wave's own flip is still invisible"


def test_a_reply_that_names_the_replacement_clears_it():
    """Responsiveness, not length. This reply is about the same size as the one above."""
    assert unanswered_buy_verdict(
        _run(("x", _ASK), ("it replaces my old chore jacket, worn through at the elbows", "Then get it."))
    ) == []


def test_an_unrecognised_question_falls_back_to_the_word_floor():
    """A question shape this does not model must not mark every reply unresponsive -- that would
    invert the defect and report a rate made of turns she answered fine."""
    rows = unanswered_buy_verdict(
        _run(("x", "Is the fabric any good on that one?"),
             ("it's a heavy japanese selvedge denim apparently", "Get it."))
    )
    assert rows == []
