"""S7: a model timeout must not make the user restate what he asked for.

THE DEFECT, measured twice. Three of 28 runs in the shipping wave lost their opening turn to a
real timeout, two of them "i've got a funeral on saturday", answered with "Sorry, that's taking
longer than expected. Want to try again?" This round's OFF-arm baseline reproduced it on demand
across three occasions: 0/3.

WHY IT IS FIXABLE AT ALL. She already knows the occasion -- the classifier put it on the FSM
before the handler was ever dispatched -- so the conservative answer costs nothing but the
decision to give it. There is no model call here: the turn has already spent its budget, which
is why it timed out.

THE REGISTER IS THE HARD PART, and it is why `timeout_carry` is three packs rather than one. A
bereavement fallback that reads as chirpy is worse than the canned line, and an ordinary
Saturday that gets funeral gravity is a different failure with the same cause.
"""

import pytest

from controller.eura_controller import EuraController


class _FSM:
    def __init__(self, occasion=None):
        self.occasion = occasion
        self.in_session_state = {}


class _State:
    turns_elapsed = 0


def _controller(occasion=None):
    """The line is assembled from state alone, so it needs no database and no model."""
    c = EuraController.__new__(EuraController)
    c.fsm = _FSM(occasion)
    c.state = _State()
    return c


def test_a_bereavement_keeps_its_register():
    line = _controller("a funeral on saturday")._timeout_carry_line()
    assert "funeral on saturday" in line
    assert "darkest plain pieces" in line
    assert "!" not in line, "no exclamation in a solemn register"
    # Word boundaries, because "fun" is inside "funeral" -- the first version of this test
    # failed on the very line it was written to protect.
    import re as _re

    for chirpy in ("fun", "great", "exciting", "love", "nice", "enjoy"):
        assert not _re.search(rf"\b{chirpy}\b", line.lower()), chirpy


def test_an_ordinary_occasion_does_not_get_funeral_gravity():
    line = _controller("drinks on saturday")._timeout_carry_line()
    assert "drinks on saturday" in line
    assert "darkest" not in line, "the solemn copy leaked onto an ordinary turn"


def test_the_occasion_is_named_and_something_is_offered():
    """THE OBSERVABLE. An apology alone is the defect; the retry alone is the defect."""
    line = _controller("a wedding next month")._timeout_carry_line()
    assert "wedding next month" in line  # named
    assert any(w in line.lower() for w in ("plain", "dark", "clean"))  # offered
    assert "try again" in line.lower()  # and still offers the retry


def test_an_unnamed_occasion_still_says_the_request_survived():
    """Inventing an occasion is worse than not having one, but he must not have to restate."""
    line = _controller(None)._timeout_carry_line()
    assert "Nothing's lost" in line
    assert "start over" not in line.lower()


def test_it_never_raises_because_it_runs_inside_an_except_arm():
    c = EuraController.__new__(EuraController)
    c.fsm = None
    assert c._timeout_carry_line()  # no fsm at all
    c.fsm = _FSM(object())  # not a string
    assert c._timeout_carry_line() is not None


def test_the_canned_phrase_is_retained_on_purpose():
    """`coach_scorecard._INFRA_FALLBACKS` matches on it, and a degraded turn is still degraded.

    Keeping the phrase means the new line is still booked as an infra fallback rather than as
    an answered turn -- so S7 cannot silently move every other rate in the wave by making three
    failed turns look like successes.
    """
    for occasion in ("a funeral on saturday", "drinks on saturday", None):
        assert "taking longer than expected" in _controller(occasion)._timeout_carry_line()


@pytest.mark.parametrize("occasion", ["a funeral on saturday", "drinks on saturday", None])
def test_it_is_three_sentences_at_most(occasion):
    """A fallback is not a coaching turn. It says what happened, what to do, and that it retries."""
    line = _controller(occasion)._timeout_carry_line()
    assert line.count(".") <= 3, line


# ---------------------------------------------------------------------------------------
# what the first end-to-end run taught, which no unit test had asked
# ---------------------------------------------------------------------------------------


def test_the_occasion_gets_its_article_back():
    """ "For funeral on saturday" is not English.

    `occasion_state` strips the article on the way in, which is right for head-noun matching
    and wrong for speech. The first real run said it out loud.
    """
    assert "for a funeral on saturday" in _controller("funeral on saturday")._timeout_carry_line().lower()
    assert "for a a " not in _controller("a funeral on saturday")._timeout_carry_line().lower()
    assert "for an office party" in _controller("office party")._timeout_carry_line().lower()


def test_a_second_timeout_in_a_row_does_not_repeat_the_first_word_for_word():
    """FOUND IN THE FIRST END-TO-END RUN, not by a unit test.

    Turn 1's injected timeout was followed by a REAL one on turn 2, and she said the identical
    three sentences twice. A verbatim repeat reads worse than the canned line it replaced --
    the `suppress_repeat_sendoff` problem in a new place.
    """
    c = _controller("a funeral on saturday")
    c.state.turns_elapsed = 0
    first = c._timeout_carry_line()
    c.state.turns_elapsed = 1
    second = c._timeout_carry_line()
    assert first != second
    assert "Still taking longer" in second
    assert "darkest plain pieces" not in second, "the advice was already given"


def test_a_later_non_consecutive_timeout_gives_the_full_line_again():
    """Two turns apart is a new occasion to be useful, not a repeat."""
    c = _controller("a funeral on saturday")
    c.state.turns_elapsed = 0
    first = c._timeout_carry_line()
    c.state.turns_elapsed = 4
    later = c._timeout_carry_line()
    assert later == first
