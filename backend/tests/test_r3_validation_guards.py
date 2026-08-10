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

The cap. "Less" must not become "none" by repetition. The arithmetic is pinned directly — the
accumulated floor, the explicit-eliminate exemption, and the reversibility budget — because all
three are numbers whose drift shows up nowhere else until a lane silently disappears.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart import (
    ACCUM_FLOOR,
    SCORE_DROP_AT,
    SCORE_FLOOR,
    W_BRAND_DISLIKE,
    W_ELIMINATION,
    W_GESTURE,
    W_SOFT,
    Mart,
    _score_targets,
)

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


def test_away_scores_covers_promoted_terms_too():
    """`away` hides a promoted term (it moves to `rejected`), so if `away_scores` were built from
    the same filtered dict the magnitude would vanish at exactly the moment it matters most."""
    m = _mart(ARM_2)
    _feedback(m)
    view = m.state_view()
    assert view["rejected"] == ["rugged workwear"], view["rejected"]
    assert view["away"] == {}, "promoted terms leave the away bucket"
    assert view["away_scores"]["rugged workwear"] == {"tag:outdoor": -10.0, "tag:workwear": -10.0}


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


# --------------------------------------------------------------------------- #
# Item 1 — accumulation caps below the drop threshold
# --------------------------------------------------------------------------- #


def test_repeated_dial_downs_never_reach_the_drop_threshold():
    """Marcus's ruling: "less should mean there should not be as much of that but not necessarily
    none of it unless a user says no more rugged wear." Before the cap, two `strong`s landed on
    SCORE_FLOOR and the gate deleted the lane."""
    m = _mart(ARM_1)
    seen = []
    for i in range(6):
        _feedback(m, f"less rugged workwear ({i})")  # distinct text so the item-3 guard stays out
        seen.append(m.score_for("tag", "workwear"))

    assert seen[0] == -5.0, "one strong is unchanged"
    assert seen[-1] == ACCUM_FLOOR
    assert all(s > SCORE_DROP_AT for s in seen), seen
    assert ACCUM_FLOOR > SCORE_DROP_AT, "the cap must sit ABOVE the threshold it exists to respect"


def test_the_cap_is_monotonic_a_dial_down_never_lifts_a_score():
    """The trap in a naive clamp: a term already at -10 by explicit elimination, hit with a further
    -5, would be RAISED to the cap — a negative signal making the lane more visible."""
    m = _mart(ARM_2)
    _feedback(m, "no more rugged workwear")
    assert m.score_for("tag", "workwear") == W_ELIMINATION

    m2 = _mart(ARM_1)
    m2.load_state(m.snapshot()["ledger"])
    m2._last_feedback = None
    _feedback(m2, "less rugged workwear")
    assert m2.score_for("tag", "workwear") == W_ELIMINATION, "an eliminate is a ceiling the user set"


def test_only_an_explicit_eliminate_crosses_the_threshold():
    m = _mart(ARM_2)
    _feedback(m, "no more rugged workwear")
    assert m.score_for("tag", "workwear") <= SCORE_DROP_AT
    assert m.score_for("tag", "workwear") == SCORE_FLOOR


def test_the_cap_does_not_touch_the_reversibility_budget():
    """The +3 escape budget (SCORE_DROP_AT to SCORE_FLOOR) is what makes an elimination a threshold
    on a live value rather than a latch. The cap clamps NEGATIVE accumulation only; a positive must
    still lift an eliminated term straight back."""
    m = _mart(ARM_2)
    _feedback(m, "no more rugged workwear")
    assert m.score_for("tag", "workwear") == SCORE_FLOOR

    m._score("rugged workwear", W_SOFT)
    assert m.score_for("tag", "workwear") == SCORE_FLOOR + W_SOFT
    assert m.score_for("tag", "workwear") > SCORE_DROP_AT, "one spoken positive still un-eliminates"


def test_positive_accumulation_is_unclamped():
    m = _mart()
    for _ in range(6):
        m._score("streetwear", W_GESTURE)
    assert m.score_for("tag", "streetwear") == 6 * W_GESTURE


# --------------------------------------------------------------------------- #
# Item 1b — the count door agrees with the score door
# --------------------------------------------------------------------------- #


def test_two_dial_downs_no_longer_promote_to_rejected():
    """PROMOTE_THRESHOLD is a COUNT and was blind to magnitude, so two soft dial-downs (-6, which
    the gate correctly only demotes) still told the need-gen prompt the user REJECTED the lane.
    That is the R2-era count policy disagreeing with the score model, at the door Pass G did not
    touch."""
    m = _mart(ARM_1)
    _feedback(m, "less rugged workwear")
    _feedback(m, "less rugged workwear again")
    assert m.away == {"rugged workwear": 2}
    assert m.state_view()["rejected"] == []
    assert m.state_view()["away"] == {"rugged workwear": 2}, "it stays visible as a dial-down"
    assert "less rugged workwear" in m.effective_profile()["preferences"]
    assert "rugged workwear" not in m.effective_profile()["rejections"]


def test_an_explicit_eliminate_promotes_on_the_first_utterance():
    """The other half: promotion is now EARLIER for the user who meant it, not just later for the
    one who did not. Under the count rule "no more X" needed saying twice."""
    m = _mart(ARM_2)
    _feedback(m, "no more rugged workwear")
    assert m.state_view()["rejected"] == ["rugged workwear"]
    assert "rugged workwear" in m.effective_profile()["rejections"]
    assert "less rugged workwear" not in m.effective_profile()["preferences"]


def test_an_unroutable_term_promotes_on_the_eliminate_band_not_on_the_count():
    """A term that resolves to no graph target writes no score, so a score-only predicate would
    make it unpromotable forever — and 62.5% of away terms are in that state. The eliminate BAND
    is recorded for exactly this case."""
    elim = '{"toward": [], "away": [{"term": "nothing flashy", "strength": "eliminate"}], "target_negative": []}'
    soft = '{"toward": [], "away": [{"term": "nothing flashy", "strength": "soft"}], "target_negative": []}'

    m = _mart(soft)
    _feedback(m, "a bit less flashy")
    _feedback(m, "a bit less flashy please")
    assert m.state_view()["rejected"] == [], "repetition alone does not promote an unroutable term"

    m2 = _mart(elim)
    _feedback(m2, "no more flashy")
    assert m2.state_view()["rejected"] == ["nothing flashy"]


def test_a_legacy_ledger_already_past_the_threshold_still_reads_as_rejected():
    """A blob written BEFORE the cap can hold an accumulated -10. The predicate reads the live
    score as well as the recorded band, so hydrating one does not silently un-reject a lane."""
    m = _mart()
    m.load_state({"away": {"rugged workwear": 2}, "tag_scores": {"workwear": {"score": -10.0, "ts": None}}})
    assert m.state_view()["rejected"] == ["rugged workwear"]


# --------------------------------------------------------------------------- #
# Board id 28 — an off-graph brand on the gesture channel must not write a lane
# --------------------------------------------------------------------------- #

_FEED = {
    "feed": [
        {
            "type": "item",
            "title": "Magellan Outdoors Men's Chukka Boot",
            "brand": "Magellan Outdoors",
            "source": "academy.com",
        },
        {"type": "item", "title": "Taylor Stitch Moto Shirt", "brand": "Taylor Stitch", "source": "taylorstitch.com"},
        {
            "type": "look",
            "look_id": "rugged_casual_fall",
            "name": "Rugged-Casual Fall",
            "taste_lane": "rugged casual fall",
            "palette": "muted earthy tones",
        },
    ]
}


def _carded() -> Mart:
    m = Mart({"gender": "men"}, looks=[])
    m.feed, m.dirty = dict(_FEED), False
    return m


def _ref(title, source):
    return {"title": title, "source": source}


def test_an_off_graph_brand_name_no_longer_writes_a_lane_score():
    """The defect, as measured on Marcus's arc. `brand_slug("Magellan Outdoors")` is "", and
    `_parse_taste` matches by SUBSTRING, so "outdoor" inside "Outdoors" moved the whole outdoor lane
    off one card tap. The asymmetry was the tell — `workwear` never moved, because it is not in the
    merchant's name."""
    m = _carded()
    m._score("rugged workwear", -5.0)
    before = {k: v["score"] for k, v in m.tag_scores.items()}

    asyncio.run(m.apply_signal("negative", _ref("Magellan Outdoors Men's Chukka Boot", "academy.com")))

    assert {k: v["score"] for k, v in m.tag_scores.items()} == before, "a merchant's spelling moved a lane"
    assert m.brand_scores == {}, "and it is off-graph, so there is no brand target either"


def test_the_item_exclusion_still_lands_when_the_score_is_refused():
    """CD board id 28: the signal is captured on two other channels and only the numeric one is
    refused. If the exclusion went with it, the fix would be worse than the defect — the user would
    tap "not this" and see it again."""
    m = _carded()
    asyncio.run(m.apply_signal("negative", _ref("Magellan Outdoors Men's Chukka Boot", "academy.com")))
    # `_std_id` lowercases the title — the exclusion key is normalized, not the display string.
    assert ["magellan outdoors men's chukka boot", "academy.com"] in m.disliked_items


def test_an_on_graph_brand_gesture_still_writes_its_brand_score():
    m = _carded()
    asyncio.run(m.apply_signal("negative", _ref("Taylor Stitch Moto Shirt", "taylorstitch.com")))
    assert m.score_for("brand", "taylor_stitch") == -W_BRAND_DISLIKE  # R5 Pass E (36d)
    assert m.tag_scores == {}, "an on-graph brand resolves to a brand, never to its tags"


def test_a_look_gesture_still_resolves_its_lane_to_tags():
    """THE LINE THE FIX MUST NOT CROSS. A look reacts as a UNIT and its `taste_lane` is *meant* to
    reach graph tags (CD #200) — that is the only surviving gesture path into a lane. `brand_only`
    is opt-in precisely so this default is preserved; making it the default would silently delete a
    ratified mechanism and every existing test would still pass."""
    m = _carded()
    asyncio.run(m.apply_signal("negative", "rugged_casual_fall"))
    assert m.score_for("tag", "outdoor") == -W_GESTURE
    assert m.score_for("tag", "workwear") == -W_GESTURE


def test_typed_feedback_still_resolves_an_off_graph_lane_term_to_tags():
    """The other line. `brand_only` is scoped to the gesture path; typed language resolving through
    `_parse_taste` is correct and CD ruled it must not be touched."""

    async def completer(_p):
        return ARM_1

    m = Mart({"gender": "men"}, looks=[], feedback_completer=completer)
    m.feed, m.dirty = {"feed": [], "size": 0}, False

    async def regen(**_kw):
        m.dirty = False
        return m.feed

    m.regenerate = regen  # type: ignore[method-assign]
    asyncio.run(m.apply_feedback("less rugged workwear"))
    assert m.score_for("tag", "outdoor") == -5.0 and m.score_for("tag", "workwear") == -5.0


def test_the_refusal_is_logged_and_says_which_nothing_it_is(caplog):
    """G2's rule: a dropped signal that says nothing is the silent-zero class. The two refusals are
    logged distinctly because an off-graph BRAND is the accepted TestFlight gap and feeds the Tier 3
    discovery worklist, while an unroutable TASTE term is the ordinary case."""
    m = _carded()
    with caplog.at_level("WARNING"):
        asyncio.run(m.apply_signal("negative", _ref("Magellan Outdoors Men's Chukka Boot", "academy.com")))
    msgs = [r.getMessage() for r in caplog.records]
    assert any("OFF-GRAPH BRAND" in m and "Magellan Outdoors" in m for m in msgs), msgs
    assert any("-2.7" in m for m in msgs), "the lost delta is named"  # W_BRAND_DISLIKE (36d)


def test_score_targets_brand_only_is_opt_in():
    """A unit-level pin on the default, because every caller that does NOT pass it depends on the
    fallthrough — typed feedback, look lanes, `away_magnitudes` and `_is_rejected` all read lanes."""
    assert _score_targets("Magellan Outdoors") == [("tag", "outdoor")]
    assert _score_targets("Magellan Outdoors", brand_only=True) == []
    assert _score_targets("Taylor Stitch", brand_only=True) == [("brand", "taylor_stitch")]
