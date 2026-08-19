"""Board id 23/26 — a verdict with no terms in it.

"not my style", "meh", "these just feel off" are all plainly negative and name NOTHING. Every
other channel needs something to point at, so before this the classifier had no way to say the
message had a feeling at all — and these were the last of the measured bucket-five dead ends.

CD's ruling (id 26): a vague positive HOLDS THE SHAPE, a vague negative shakes up the mix, and
neither writes a taste term. Boosting the drop's brands off "I love this" was ruled out by name —
that manufactures an endorsement of eight labels from three words.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart import Mart, _as_sentiment, _feedback_reply
from services.mart.harness.need_generator import _variety_directive, build_generation_prompt


# --- the parser -------------------------------------------------------------------------------


@pytest.mark.parametrize("raw,want", [("positive", "positive"), ("NEGATIVE", "negative")])
def test_the_two_actionable_verdicts_parse(raw, want):
    assert _as_sentiment(raw) == want


@pytest.mark.parametrize("raw", ["neutral", "", None, "mixed", "happy", 3, {"x": 1}])
def test_neutral_and_unreadable_collapse_to_the_same_nothing(raw):
    """Both mean "do nothing on this axis". Keeping them apart would invite a caller to read a
    model that omitted the field as a deliberate neutral judgement, which it is not."""
    assert _as_sentiment(raw) == ""


# --- recording ---------------------------------------------------------------------------------


def _mart(state=None):
    m = Mart({"taste_identity": "minimalist"}, looks=[], state=state)
    m.feed = {"feed": []}

    async def _ensure():
        return m.feed

    m.ensure_feed = _ensure  # type: ignore[method-assign]
    return m


def _feedback(m, payload):
    async def _fake(_p: str) -> str:
        return payload

    m.feedback_completer = _fake
    m._last_feedback = None
    return asyncio.run(m.apply_feedback("msg", regen_now=False))


VAGUE_NEG = json.dumps({"sentiment": "negative"})
VAGUE_POS = json.dumps({"sentiment": "positive"})


def test_a_vague_negative_is_recorded():
    m = _mart()
    _feedback(m, VAGUE_NEG)
    assert m.drop_sentiment == "negative"


def test_a_vague_verdict_writes_no_taste():
    """The whole ruling. Nothing may be reverse-engineered out of a shrug."""
    m = _mart()
    _feedback(m, VAGUE_NEG)
    assert m.toward == {} and m.away == {} and m.hard_rejections == []
    assert m.mart_scores()["brand"] == {} and m.mart_scores()["tag"] == {}


def test_a_verdict_on_a_message_that_named_something_is_ignored():
    """ "less preppy" carries an obvious negative feeling, and it must NOT also shake up the drop —
    the user gave a precise instruction, not a verdict on the whole thing."""
    m = _mart()
    _feedback(m, json.dumps({"away": [{"term": "preppy", "strength": "soft"}], "sentiment": "negative"}))
    assert m.drop_sentiment == ""
    assert m.away, "the real instruction still landed"


def test_it_is_present_only_and_round_trips():
    m = _mart()
    assert "drop_sentiment" not in m.snapshot()["ledger"]
    _feedback(m, VAGUE_POS)
    ledger = m.snapshot()["ledger"]
    assert ledger["drop_sentiment"] == "positive"
    assert _mart(state=ledger).drop_sentiment == "positive"


def test_a_junk_value_in_a_hydrated_ledger_is_ignored():
    assert _mart(state={"drop_sentiment": "furious"}).drop_sentiment == ""


# --- the levers ---------------------------------------------------------------------------------


def test_a_negative_asks_the_generator_to_vary_the_mix():
    m = _mart()
    _feedback(m, VAGUE_NEG)
    assert m.effective_profile()["drop_missed"] is True
    assert "THE LAST DROP MISSED" in _variety_directive(m.effective_profile())


def test_a_negative_actually_reaches_the_generator():
    """THE ONE THAT CAUGHT THE REAL BUG. The test above asserts on `effective_profile()` directly
    after the feedback turn — which passed while the production path was dead, because
    `commit_drop` cleared the verdict BEFORE calling `regenerate`, and `regenerate` builds its
    profile from `effective_profile()`. The generator was handed a cleared verdict every time.

    So this asserts on what the REBUILD IS HANDED, not on what the object holds beforehand. Same
    harness-vs-production gap this codebase keeps finding."""
    m = _mart()
    _feedback(m, VAGUE_NEG)
    seen = {}

    async def _fake_regen(*, exclude=None, hold_shape=False):
        seen["drop_missed"] = m.effective_profile().get("drop_missed")
        return m.feed

    m.regenerate = _fake_regen  # type: ignore[method-assign]
    asyncio.run(m.commit_drop())
    assert seen["drop_missed"] is True, "the generator must see the verdict during the rebuild"
    assert m.drop_sentiment == "", "and it is spent once the rebuild is done"


def test_a_positive_does_not_ask_for_variety():
    m = _mart()
    _feedback(m, VAGUE_POS)
    assert "drop_missed" not in m.effective_profile()


def test_the_variety_line_does_not_invent_a_reason():
    line = _variety_directive({"drop_missed": True})
    assert "do not guess at a reason" in line
    assert "not a taste direction" in line or "do not treat this as a taste direction" in line


def test_no_verdict_leaves_the_generation_prompt_byte_identical():
    """`build_generation_prompt` is documented AND tested as a cache key."""
    base = {"gender": "men", "taste_identity": "minimalist"}
    assert _variety_directive(base) == ""
    assert build_generation_prompt(base, n=3) == build_generation_prompt({**base, "drop_missed": False}, n=3)


def test_a_positive_holds_the_shape_on_the_next_drop_and_is_then_spent():
    """CD ruling (iii). `commit_drop` normally regenerates WITHOUT holding — this is the one case
    where holding is what the user asked for, since the shape is the only thing "more like that"
    can mean without inventing terms."""
    m = _mart()
    _feedback(m, VAGUE_POS)
    seen = {}

    async def _fake_regen(*, exclude=None, hold_shape=False):
        seen["hold"] = hold_shape
        return m.feed

    m.regenerate = _fake_regen  # type: ignore[method-assign]
    asyncio.run(m.commit_drop())
    assert seen["hold"] is True
    assert m.drop_sentiment == "", "the verdict was about the drop that just got replaced"


def test_a_negative_does_not_hold_the_shape():
    m = _mart()
    _feedback(m, VAGUE_NEG)
    seen = {}

    async def _fake_regen(*, exclude=None, hold_shape=False):
        seen["hold"] = hold_shape
        return m.feed

    m.regenerate = _fake_regen  # type: ignore[method-assign]
    asyncio.run(m.commit_drop())
    assert seen["hold"] is False
    assert m.drop_sentiment == ""


# --- the reply -------------------------------------------------------------------------------------


def test_a_vague_negative_is_not_the_zero_write_bucket():
    reply = _feedback_reply([], [], {}, sentiment="negative")
    assert reply == "Got it, I'll switch things up."


def test_a_vague_positive_says_it_will_keep_going():
    assert "keep this direction" in _feedback_reply([], [], {}, sentiment="positive")


def test_a_verdict_never_overrides_a_reply_that_reported_a_real_change():
    reply = _feedback_reply(["streetwear"], [], {"streetwear": "score"}, sentiment="negative")
    assert "switch things up" not in reply
    assert "streetwear" in reply


def test_bucket_five_survives_a_message_with_no_verdict():
    assert _feedback_reply([], [], {}, sentiment="") == "I can't handle a request like that just yet."


# --------------------------------------------------------------------------- #
# The blocker's CLASS, not just the blocker.                                    #
#                                                                               #
# `drop_sentiment` was cleared before `regenerate` read it through              #
# `effective_profile`, so the generator was handed a cleared verdict and the    #
# shake-up never fired. Every other channel projected the same way is exposed   #
# to the same mistake, and none of them was asserted through a REBUILD — only   #
# through `effective_profile()` called directly, which is what let the bug pass.#
# --------------------------------------------------------------------------- #


def _profile_seen_by_the_rebuild(m):
    """What `regenerate` actually hands the generator, rather than what the object holds."""
    seen = {}

    async def _fake_regen(*, exclude=None, hold_shape=False):
        seen["profile"] = m.effective_profile()
        return m.feed

    m.regenerate = _fake_regen  # type: ignore[method-assign]
    asyncio.run(m.commit_drop())
    return seen["profile"]


def test_a_price_nudge_survives_to_the_rebuild():
    """`price_steps` is written at feedback time and read at rebuild time, exactly like the
    verdict was. It is not consumed, so it must still be there — pinned so a future "spend it on
    the next drop" change cannot repeat the ordering bug in silence."""
    m = _mart()
    _feedback(m, json.dumps({"price_direction": [{"move": "cheaper", "category": ""}]}))
    assert _profile_seen_by_the_rebuild(m).get("price_steps") == {"": 1}


def test_a_live_occasion_survives_to_the_rebuild():
    """Same shape. `_live_occasions` additionally reads `drops_shown`, which `regenerate` MUTATES
    (`_record_drop`) — so this also pins that the record happens after the profile is built, not
    before, which would shorten every occasion window by one drop."""
    m = _mart()
    _feedback(m, json.dumps({"occasions": [{"occasion": "wedding", "when": "September"}]}))
    assert _profile_seen_by_the_rebuild(m).get("occasions") == [{"occasion": "wedding", "when": "September"}]
