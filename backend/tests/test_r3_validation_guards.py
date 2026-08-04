"""R3 validation — the three guards ruled on board id 23, after board id 22's investigation.

WHAT THESE PIN, and why each is here rather than being obvious:

The instrument. Board id 21 read three arms off `state_view` and concluded the magnitude
classifier was inverted. It was not — 27/27 on minimal pairs, the classifier reads the quantifier.
What was inverted was the READING, because `away` is a count and a count cannot tell -3 from -10.
So the arms are pinned as a fixture: identical counts, distinguishable scores. If that ever
collapses back to one number, the next away-side measurement is wrong in the same direction.

The duplicate. Two identical `apply_feedback` calls reached the server in the board-21 run, and
nothing anywhere said so. The damage was not the wasted call: it was that two `strong` dial-downs
summed to the elimination floor, promoted on a count, and burned the good drop into the no-repeat
window. The guard is pinned together with its two escape hatches, because a guard that also blocks
a deliberate repeat is a worse bug than the one it fixes.

"""

from __future__ import annotations

import asyncio
import contextlib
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


# --------------------------------------------------------------------------- #
# Item 3 — the duplicate guard
# --------------------------------------------------------------------------- #


def test_an_immediately_repeated_message_changes_nothing_and_builds_nothing():
    """The board-21 event. Two identical sends produced two builds, doubled every magnitude, and
    promoted on the count. Under the guard the second send is inert on all three."""
    m = _mart(ARM_3)
    _feedback(m, "less rugged workwear, I want more tailored and refined pieces now")
    after_one = (dict(m.toward), dict(m.away), m.score_for("tag", "workwear"), m.builds)

    turn = _feedback(m, "less rugged workwear, I want more tailored and refined pieces now")

    assert (dict(m.toward), dict(m.away), m.score_for("tag", "workwear"), m.builds) == after_one
    assert turn["duplicate"] is True
    assert turn["regenerated"] is False
    assert m.toward == {"tailored": 1, "refined": 1}, "the counter is a call counter — it must read 1"


def test_the_duplicate_is_recorded_as_a_turn_rather_than_swallowed():
    """A silently-dropped call is the same class of failure as a silently-doubled one: the panel
    has to be able to say a duplicate arrived. This is the `unresolved` treatment, one door over."""
    m = _mart()
    _feedback(m)
    _feedback(m)
    assert len(m.history) == 2
    assert m.history[-1]["duplicate"] is True
    assert m.history[-1]["turn"] == 2, "it consumed a turn; it just changed nothing"
    assert "nothing changed" in m.history[-1]["reply"].lower(), "it must not echo a second success"


def test_an_intervening_drop_reopens_the_guard():
    """CD's constraint: the guard gates on RECENCY within a turn window, never on content. A user
    who sees the regenerated feed and says the same thing again means it."""
    m = _mart()
    _feedback(m)
    asyncio.run(m.commit_drop())
    _feedback(m)
    assert m.away == {"rugged workwear": 2}, "the second send landed"
    assert not any(h.get("duplicate") for h in m.history)


def test_an_intervening_gesture_reopens_the_guard():
    m = _mart()
    _feedback(m)
    m.feed = {"items": [{"title": "Iron Ranger", "brand": "Red Wing", "source": "redwing.com"}], "looks": []}
    asyncio.run(m.apply_signal("negative", "Iron Ranger"))
    _feedback(m)
    assert m.away.get("rugged workwear") == 2, "the second send landed"


def test_a_new_session_reopens_the_guard_even_on_a_hydrated_ledger():
    """The guard is SESSION-LOCAL and deliberately not persisted. Carrying it in the ledger would
    block a user who reopens the app and repeats themselves — which is the deliberate repeat CD's
    constraint protects, and it would be invisible to them."""
    m = _mart()
    _feedback(m)
    _feedback(m)  # blocked
    assert m.away == {"rugged workwear": 1}

    reopened = _mart()
    reopened.load_state(m.snapshot()["ledger"])
    _feedback(reopened)
    assert reopened.away == {"rugged workwear": 2}, "a later session is not a duplicate"


def test_a_retry_after_a_failed_rebuild_finishes_the_rebuild_without_rewriting_the_ledger():
    """THE RETRY THIS GUARD IS ACTUALLY FOR, and the reason it is armed before the rebuild.

    `apply_feedback` writes the ledger and THEN rebuilds, and the rebuild is the only part that
    calls out to Anthropic (`need_generation`, `feed_judge`). So an auth / credit / rate failure
    lands after the ledger is already mutated and before the turn is ever recorded — there is no
    history entry to key on, and the client sees an error and retries.

    Both halves matter. Blocking the retry outright would leave the ledger saying "less rugged
    workwear" over a feed still full of it, which is a silent wrong state and worse than the
    duplicate. Letting it through doubles the magnitude, which is the board-21 event.
    """
    m = _mart(ARM_1)
    boom = {"n": 0}

    async def failing_regen(**_kw):
        boom["n"] += 1
        raise RuntimeError("anthropic: 401 — credit balance too low")

    m.regenerate = failing_regen  # type: ignore[method-assign]
    with contextlib.suppress(RuntimeError):
        _feedback(m, "less rugged workwear")
    assert m.away == {"rugged workwear": 1}, "the ledger write landed before the failure"
    assert m.history == [], "the turn was never recorded — there is nothing to key a guard on"
    assert m.dirty is True

    m.builds = 0

    async def ok_regen(**_kw):
        m.builds += 1
        m.feed, m.dirty = {"feed": [], "size": 0}, False
        return m.feed

    m.regenerate = ok_regen  # type: ignore[method-assign]
    turn = _feedback(m, "less rugged workwear")

    assert m.away == {"rugged workwear": 1}, "the retry must not write the ledger a second time"
    assert m.score_for("tag", "workwear") == -5.0, "and must not double the magnitude"
    assert turn["duplicate"] is True and turn["resumed"] is True
    assert m.builds == 1, "the rebuild the first attempt owed is completed"
    assert m.dirty is False


def test_a_retry_after_a_SUCCESSFUL_rebuild_is_a_pure_noop():
    """The other side of the resume branch: nothing is owed, so nothing is rebuilt. Without this
    distinction the guard would burn a SerpAPI pull and advance the no-repeat window on every
    duplicate — which is half the damage it exists to prevent."""
    m = _mart(ARM_1)
    _feedback(m)
    assert m.dirty is False and m.builds == 1
    turn = _feedback(m)
    assert turn["duplicate"] is True and "resumed" not in turn
    assert turn["regenerated"] is False
    assert m.builds == 1


def test_a_different_message_is_never_a_duplicate():
    m = _mart()
    _feedback(m, "less rugged workwear")
    _feedback(m, "less rugged workwear ")  # one trailing space — not byte-identical
    assert m.away == {"rugged workwear": 2}
