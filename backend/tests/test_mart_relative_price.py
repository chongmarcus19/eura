"""Board id 11/16 — "too expensive": a price nudge with no number.

MEASURED across the 15-message sweep (board id 10): "nothing over $80" worked perfectly and
"too expensive" wrote NOTHING, because the classifier prompt explicitly told the model to
discard it ("has no number, so it is not a budget — leave it out entirely"). CD pulled this
ahead of occasion on the grounds that it is one of the most likely things anyone types into
that box.

A ceiling is the user's WORD and stays exactly what they said. This is a LEVER on whatever band
the graph resolves — which is why it is a separate channel, and why most of these tests are
about the interaction between the two.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart import (
    _PRICE_FLOOR,
    _PRICE_STEP,
    _PRICE_STEPS_MAX,
    _as_price_direction,
    _feedback_reply,
    _stepped_ceiling,
    build_feedback_prompt,
    classify_feedback,
)
from services.mart.harness.need_generator import _price_steps


# --- the parser ------------------------------------------------------------------------------


def test_both_directions_parse():
    got = _as_price_direction([{"move": "cheaper", "category": ""}, {"move": "pricier", "category": "boots"}])
    assert got == [{"move": "cheaper", "category": ""}, {"move": "pricier", "category": "boots"}]


@pytest.mark.parametrize("bad", [[{"move": "nope"}], [{"move": ""}], [{}], "lower", None, [1]])
def test_an_unknown_direction_is_dropped_not_guessed(bad):
    """A misread direction moves the user's whole feed the wrong way on price, which is worse than
    hearing nothing at all."""
    assert _as_price_direction(bad) == []


def test_a_bare_string_entry_is_tolerated():
    """Matching `_as_budget`, which takes a bare number as well as `{"ceiling": n}`. A model that
    returns `["lower"]` said something unambiguous and should not be punished for the shape — the
    check that matters is whether the DIRECTION is one we know, and it still is."""
    assert _as_price_direction(["cheaper"]) == [{"move": "cheaper", "category": ""}]


def test_the_old_spellings_are_tolerated_on_the_way_in():
    """`lower`/`higher` were the first draft's vocabulary, and a model may still reach for them.
    Absorbed rather than dropped, exactly as `_as_weighted` still maps the retired `direction`
    strength label."""
    assert _as_price_direction([{"direction": "lower"}]) == [{"move": "cheaper", "category": ""}]
    assert _as_price_direction([{"move": "higher"}]) == [{"move": "pricier", "category": ""}]


def test_the_prompt_does_not_reuse_the_sign_axis_word():
    """`test_the_prompt_never_names_the_strength_tier_after_the_sign_axis` caught the first draft
    of this field, which keyed on `direction` — the word that once inverted the toward/away sign.
    Pinned here too so the rename cannot be quietly undone from this side."""
    assert '"direction"' not in build_feedback_prompt("too expensive")


def test_one_entry_per_category():
    got = _as_price_direction([{"move": "cheaper", "category": "boots"}, {"move": "pricier", "category": "boots"}])
    assert len(got) == 1


# --- the arithmetic --------------------------------------------------------------------------


def test_one_step_is_a_quarter_off():
    assert _stepped_ceiling(400, 1) == pytest.approx(400 * _PRICE_STEP)


def test_it_compounds():
    """Saying it twice means it did not land hard enough the first time."""
    assert _stepped_ceiling(400, 2) == pytest.approx(400 * _PRICE_STEP**2)


def test_it_is_clamped_so_a_nudge_cannot_walk_a_band_to_nothing():
    assert _stepped_ceiling(400, 99) == _stepped_ceiling(400, _PRICE_STEPS_MAX)


def test_higher_raises():
    assert _stepped_ceiling(100, -1) > 100


def test_zero_steps_is_exactly_unchanged():
    assert _stepped_ceiling(400, 0) == 400
    assert _stepped_ceiling(0, 3) == 0


def test_the_floor_never_raises_a_band_that_started_below_it():
    """A floor that pushed a $10 band up would be inventing budget the user never mentioned."""
    low = _PRICE_FLOOR / 2
    assert _stepped_ceiling(low, 3) <= low


def test_the_floor_catches_a_compounded_nudge():
    assert _stepped_ceiling(30, _PRICE_STEPS_MAX) >= min(_PRICE_FLOOR, 30)


# --- accumulation into the ledger --------------------------------------------------------------


def _mart():
    from services.mart.harness.mart import Mart

    m = Mart({"taste_identity": "minimalist"}, looks=[])
    m.feed = {"feed": []}
    return m


def _feedback(m, payload):
    async def _fake(_p: str) -> str:
        return payload

    m.feedback_completer = _fake

    async def _ensure():
        return m.feed

    m.ensure_feed = _ensure  # type: ignore[method-assign]
    return asyncio.run(m.apply_feedback("msg", regen_now=False))


def test_a_nudge_accumulates_and_is_clamped_at_write_time():
    """Clamped in the LEDGER, not only on read: three "cheaper"s and thirty must not look
    identical in the feed while differing in stored state nobody can debug."""
    m = _mart()
    for i in range(6):
        m._last_feedback = None  # each is a distinct message in real use
        _feedback(m, json.dumps({"price_direction": [{"move": "cheaper", "category": ""}]}))
    assert m.price_steps[""] == _PRICE_STEPS_MAX


def test_the_opposite_direction_walks_it_back_to_neutral_and_drops_the_key():
    m = _mart()
    _feedback(m, json.dumps({"price_direction": [{"move": "cheaper", "category": ""}]}))
    assert m.price_steps == {"": 1}
    m._last_feedback = None
    _feedback(m, json.dumps({"price_direction": [{"move": "pricier", "category": ""}]}))
    assert m.price_steps == {}, "neutral must serialize like never-nudged"


def test_price_steps_are_present_only_in_the_ledger():
    m = _mart()
    assert "price_steps" not in m.snapshot()["ledger"]
    _feedback(m, json.dumps({"price_direction": [{"move": "cheaper", "category": ""}]}))
    assert m.snapshot()["ledger"]["price_steps"] == {"": 1}


def test_the_ledger_round_trips():
    m = _mart()
    _feedback(m, json.dumps({"price_direction": [{"move": "cheaper", "category": "boots"}]}))
    ledger = m.snapshot()["ledger"]

    from services.mart.harness.mart import Mart

    m2 = Mart({"taste_identity": "minimalist"}, looks=[], state=ledger)
    assert m2.price_steps == {"boots": 1}
    assert m2.effective_profile()["price_steps"] == {"boots": 1}


def test_a_nudge_writes_no_taste():
    """A price complaint is not a rejection of the garment."""
    m = _mart()
    _feedback(m, json.dumps({"price_direction": [{"move": "cheaper", "category": ""}]}))
    assert m.away == {} and m.toward == {} and m.hard_rejections == []


# --- precedence -------------------------------------------------------------------------------


def test_per_category_beats_global():
    prof = {"price_steps": {"": 1, "boots": 3}}
    assert _price_steps(prof, "boots") == 3
    assert _price_steps(prof, "shirts") == 1


def test_they_do_not_sum():
    """Adding them would make a general grumble compound silently inside every named category."""
    assert _price_steps({"price_steps": {"": 1, "boots": 1}}, "boots") == 1


def test_no_steps_is_zero_for_every_shape():
    for prof in ({}, {"price_steps": None}, {"price_steps": "nope"}, {"price_steps": {"boots": True}}):
        assert _price_steps(prof, "boots") == 0


# --- the reply ---------------------------------------------------------------------------------


def test_the_reply_says_it_without_inventing_a_number():
    """The resolved band it moves is per-category and unknown here; a figure would be one the user
    never said and we cannot check."""
    reply = _feedback_reply([], [], {}, price_direction=[{"move": "cheaper", "category": ""}])
    assert "cheaper" in reply
    assert "$" not in reply


def test_a_price_nudge_is_not_the_zero_write_bucket():
    reply = _feedback_reply([], [], {}, price_direction=[{"move": "cheaper", "category": "boots"}])
    assert reply != "I can't handle a request like that just yet."
    assert "boots" in reply


def test_higher_reads_as_up_not_down():
    reply = _feedback_reply([], [], {}, price_direction=[{"move": "pricier", "category": ""}])
    assert "cheaper" not in reply
    assert "more expensive" in reply


def test_the_pricier_line_is_plain_not_a_quip():
    """Board id 23: "stepping things up a bit" was an AI quip. Plain also says what will actually
    happen — the ceiling moves, which is a price fact rather than a vibe."""
    reply = _feedback_reply([], [], {}, price_direction=[{"move": "pricier", "category": ""}])
    assert "stepping" not in reply.lower()


# --- the prompt ---------------------------------------------------------------------------------


def test_the_prompt_routes_an_unnumbered_complaint_instead_of_discarding_it():
    p = build_feedback_prompt("too expensive")
    assert "price_direction" in p
    assert "leave it out entirely" not in p, "the instruction that caused the measured miss"


def test_the_prompt_keeps_a_price_complaint_out_of_away():
    p = build_feedback_prompt("too expensive")
    assert "not a taste rejection" in p or "not rejecting the GARMENT" in p


def test_classify_reads_the_new_field():
    async def _fake(_p: str) -> str:
        return json.dumps({"price_direction": [{"move": "cheaper", "category": "boots"}]})

    fb = asyncio.run(classify_feedback("too expensive", feed=None, completer=_fake))
    assert fb.price_direction == [{"move": "cheaper", "category": "boots"}]
    assert fb.away == [] and fb.budget == []
