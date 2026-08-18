"""Board id 5/18 — "I have a wedding coming up": an EVENT the drop should serve.

OBSERVED, and quoted in `_feedback_reply`'s own bucket-five comment before any of this existed:
"I've got a wedding in September, show me things for that" produced an empty toward, no channel
could carry it, the feed was unchanged in register, and the drop that followed contained a
flannel plaid shirt, a wax bucket hat and two blank crewnecks. Confirmed still true in the
15-message sweep (board id 10), where it was one of six bucket-five dead ends.

THE EXPIRY RULING these pin: an occasion lives for `_OCCASION_WINDOW_DROPS` DROPS, not days.
A date would make feed output a function of the wall clock, which is what `_decay_disabled`
exists to suppress; `drops_shown` is already persisted, is the mart's own cadence, and needs no
clock. The stated date still rides along as text so it can shape the SEARCH — what the date is
for and what governs expiry are two questions.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart import (
    _OCCASION_WINDOW_DROPS,
    Mart,
    _as_occasions,
    _feedback_reply,
    build_feedback_prompt,
)
from services.mart.harness.need_generator import _OCCASION_MAX, _occasion_directive, build_generation_prompt

BUCKET_FIVE = "I can't handle a request like that just yet."


# --- the parser ------------------------------------------------------------------------------


def test_an_occasion_with_no_date_is_still_an_occasion():
    """ "I have a wedding coming up" is complete and actionable. Requiring a date would drop the
    most common phrasing there is."""
    assert _as_occasions([{"occasion": "wedding"}]) == [{"occasion": "wedding", "when": ""}]


def test_the_date_rides_along_as_text():
    assert _as_occasions([{"occasion": "wedding", "when": "September"}]) == [
        {"occasion": "wedding", "when": "September"}
    ]


@pytest.mark.parametrize(
    "bad", [[{"occasion": ""}], [{"occasion": "things"}], [{"occasion": "something"}], [{}], None, "wedding"]
)
def test_empty_and_contentless_occasions_are_dropped(bad):
    """`things` out of "show me things" already poisoned the toward ledger once (board id 18
    item 2). It must not get a second door in."""
    assert _as_occasions(bad) == []


def test_the_same_event_is_not_recorded_twice():
    assert len(_as_occasions([{"occasion": "wedding"}, {"occasion": "Wedding", "when": "May"}])) == 1


# --- the ledger, and the window ------------------------------------------------------------------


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


WEDDING = json.dumps({"occasions": [{"occasion": "wedding", "when": "September"}]})


def test_an_occasion_is_stamped_with_the_drop_it_was_mentioned_at():
    m = _mart()
    m.drops_shown = [[], []]
    _feedback(m, WEDDING)
    assert m.occasions[0]["drop"] == 2


def test_it_stays_live_inside_the_window():
    m = _mart()
    _feedback(m, WEDDING)
    m.drops_shown = [[] for _ in range(_OCCASION_WINDOW_DROPS - 1)]
    assert m._live_occasions()
    assert m.effective_profile()["occasions"] == [{"occasion": "wedding", "when": "September"}]


def test_it_expires_once_the_window_has_passed():
    m = _mart()
    _feedback(m, WEDDING)
    m.drops_shown = [[] for _ in range(_OCCASION_WINDOW_DROPS)]
    assert m._live_occasions() == []
    assert "occasions" not in m.effective_profile()


def test_an_expired_occasion_is_not_written_back_to_the_ledger():
    """It is not history worth keeping — it is a standing instruction we have stopped following,
    and leaving it in the blob invites a future reader to honour it."""
    m = _mart()
    _feedback(m, WEDDING)
    m.drops_shown = [[] for _ in range(_OCCASION_WINDOW_DROPS)]
    assert "occasions" not in m.snapshot()["ledger"]


def test_re_mentioning_refreshes_rather_than_duplicating():
    """Saying "that wedding is coming up" again is the same event, freshly urgent."""
    m = _mart()
    _feedback(m, WEDDING)
    m.drops_shown = [[] for _ in range(_OCCASION_WINDOW_DROPS - 1)]
    _feedback(m, WEDDING)
    assert len(m.occasions) == 1
    assert m.occasions[0]["drop"] == _OCCASION_WINDOW_DROPS - 1


def test_present_only_and_round_trips():
    m = _mart()
    assert "occasions" not in m.snapshot()["ledger"]
    _feedback(m, WEDDING)
    ledger = m.snapshot()["ledger"]
    assert ledger["occasions"] == [{"occasion": "wedding", "when": "September", "drop": 0}]
    assert _mart(state=ledger).occasions == ledger["occasions"]


def test_a_legacy_ledger_with_no_drop_history_reads_occasions_as_current():
    """The safe direction: serving a wedding one drop too long is a mild irrelevance, silently
    dropping one the user is counting on is what they would actually notice."""
    m = _mart(state={"occasions": [{"occasion": "wedding", "when": "", "drop": 0}]})
    assert m._live_occasions()


def test_an_occasion_writes_no_taste():
    """CLAUDE.md: taste extraction never infers a preference from an occasion request. A man
    buying one suit for one wedding has not become a suit person."""
    m = _mart()
    _feedback(m, WEDDING)
    assert m.toward == {} and m.away == {} and m.hard_rejections == []
    assert m.mart_scores()["brand"] == {} and m.mart_scores()["tag"] == {}


# --- the reply --------------------------------------------------------------------------------


def test_the_measured_dead_end_is_closed():
    reply = _feedback_reply([], [], {}, occasions=[{"occasion": "wedding", "when": "September"}])
    assert reply != BUCKET_FIVE
    assert "wedding" in reply


def test_the_reply_says_the_date_back_so_it_can_be_corrected():
    reply = _feedback_reply([], [], {}, occasions=[{"occasion": "wedding", "when": "September"}])
    assert "September" in reply


def test_an_undated_occasion_does_not_render_a_dangling_preposition():
    reply = _feedback_reply([], [], {}, occasions=[{"occasion": "wedding", "when": ""}])
    assert "in ." not in reply and "the wedding ." not in reply
    assert "wedding" in reply


def test_bucket_five_survives_a_message_with_no_occasion():
    assert _feedback_reply([], [], {}, occasions=[]) == BUCKET_FIVE


# --- the generation prompt ------------------------------------------------------------------------


def test_the_directive_names_the_event_and_the_date():
    line = _occasion_directive({"occasions": [{"occasion": "wedding", "when": "September"}]})
    assert "wedding" in line and "September" in line


def test_the_directive_refuses_to_theme_the_whole_drop():
    line = _occasion_directive({"occasions": [{"occasion": "wedding", "when": ""}]})
    assert "ONE or TWO" in line
    assert "not a preference" in line


def test_the_directive_is_capped():
    line = _occasion_directive({"occasions": [{"occasion": f"event {i}", "when": ""} for i in range(5)]})
    assert f"event {_OCCASION_MAX}" not in line


def test_no_occasion_leaves_the_prompt_byte_identical():
    """`build_generation_prompt` is documented AND tested as a cache key."""
    base = {"gender": "men", "taste_identity": "minimalist"}
    assert _occasion_directive(base) == ""
    assert build_generation_prompt(base, n=3) == build_generation_prompt({**base, "occasions": []}, n=3)


def test_an_occasion_changes_the_prompt():
    base = {"gender": "men", "taste_identity": "minimalist"}
    withocc = build_generation_prompt({**base, "occasions": [{"occasion": "wedding", "when": "September"}]}, n=3)
    assert "wedding" in withocc


# --- the classifier prompt --------------------------------------------------------------------------


def test_the_classifier_prompt_asks_for_events_and_keeps_them_out_of_toward():
    p = build_feedback_prompt("I have a wedding coming up")
    assert "occasions" in p
    assert "AN OCCASION IS NOT A TASTE" in p
