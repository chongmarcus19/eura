"""R3 validation — the three guards ruled on board id 23, after board id 22's investigation.

WHAT THESE PIN, and why each is here rather than being obvious:

The instrument. Board id 21 read three arms off `state_view` and concluded the magnitude
classifier was inverted. It was not — 27/27 on minimal pairs, the classifier reads the quantifier.
What was inverted was the READING, because `away` is a count and a count cannot tell -3 from -10.
So the arms are pinned as a fixture: identical counts, distinguishable scores. If that ever
collapses back to one number, the next away-side measurement is wrong in the same direction.

"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart import Mart

# The board-21 arms, and the classifier output each one actually produced (measured, 3/3 per arm,
# gpt-4o-mini via intent_classification — board id 22 §1).
ARM_1 = '{"toward": [], "away": [{"term": "rugged workwear", "strength": "strong"}], "target_negative": []}'
ARM_2 = (
    '{"toward": [{"term": "tailored", "strength": "strong"}],'
    ' "away": [{"term": "rugged workwear", "strength": "eliminate"}], "target_negative": []}'
)
ARM_3 = (
    '{"toward": [{"term": "tailored", "strength": "strong"},'
    '            {"term": "refined", "strength": "strong"}],'
    ' "away": [{"term": "rugged workwear", "strength": "strong"}], "target_negative": []}'
)


def _mart(classification: str = ARM_1, **profile) -> Mart:
    """A Mart with a fixed classifier and a regen that builds nothing — every test here is about
    the ledger, and a real rebuild would need SerpAPI."""

    async def completer(_prompt: str) -> str:
        return classification

    m = Mart({"gender": "men", **profile}, looks=[], feedback_completer=completer)
    m.feed, m.dirty = {"feed": [], "size": 0}, False
    m.builds = 0

    async def regen(**_kw):
        m.builds += 1
        m.feed = {"feed": [], "size": 0}
        m.dirty = False  # the real `regenerate` clears it; a stub that does not makes every turn
        return m.feed  # look like an unfinished rebuild to the item-3 resume branch

    m.regenerate = regen  # type: ignore[method-assign]
    return m


def _feedback(m: Mart, message: str = "less rugged workwear") -> dict:
    return asyncio.run(m.apply_feedback(message, regen_now=True))


# --------------------------------------------------------------------------- #
# Item 2 — the magnitude has to be visible where the count is
# --------------------------------------------------------------------------- #


def test_the_three_arms_are_indistinguishable_by_count_and_distinguishable_by_score():
    """The board-21 misreading, pinned as a fixture.

    This is the whole item-2 case in one assertion pair: the counts are identical across a dial-down
    and an elimination, so a reviewer reading `away` alone CANNOT be right, and the scores separate
    them. Both halves are asserted — dropping the first would lose the reason the second exists.
    """
    views, counts = [], []
    for arm in (ARM_1, ARM_2, ARM_3):
        m = _mart(arm)
        _feedback(m)
        views.append(m.state_view())
        counts.append(dict(m.away))

    assert counts == [{"rugged workwear": 1}] * 3, "the count cannot tell them apart"

    scores = [v["away_scores"]["rugged workwear"] for v in views]
    assert scores[0] == {"tag:outdoor": -5.0, "tag:workwear": -5.0}
    assert scores[1] == {"tag:outdoor": -10.0, "tag:workwear": -10.0}
    assert scores[2] == scores[0]
    assert scores[1] != scores[0], "a dial-down and an elimination must not render identically"


def test_an_unroutable_away_term_is_present_and_empty_not_absent():
    """ "Which zero is it" — an absent key reads as "no data" and sends the reader looking for a
    number that does not exist. 62.5% of measured away terms resolve to nothing (Pass G §3.2), so
    this is the common case, not the edge one."""
    m = _mart('{"toward": [], "away": [{"term": "nothing flashy", "strength": "soft"}], "target_negative": []}')
    _feedback(m)
    view = m.state_view()
    assert "nothing flashy" in view["away_scores"]
    assert view["away_scores"]["nothing flashy"] == {}
