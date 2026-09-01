"""The correction turn, end to end through the real handler.

Prod 2026-09-01, the two turns this exists for:

    USER: This isn't really streetwear anymore
    EURA: Yeah, the line blurs fast. You said "edgy" when you started. That's actually
          broader than streetwear...                                    [no search ran]
    USER: I just want streetwear hoodies
    EURA: Fair enough. The Rockstar Original Mystery Hoodie at $15 is the low-commitment
          grab...                                       [the pick he had just rejected]

Both classified `suggest_improvements`, both rerouted to `fashion_question` (`reason=no_frame`),
which has no search in it. These drive `_maybe_reroute_shop_correction` on a real session state.
"""

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import utils.config as cfg
from controller.handlers.selection_handlers import SelectionHandlersMixin
from controller.session_state import SessionState

# The strip that was on screen when he corrected her — merino/technical, for a streetwear ask.
_WRONG_STRIP = [
    {"brand": "Unbound Merino", "title": "Unbound Merino Men Merino Compact Travel Hoodie", "category": "hoodies"},
    {"brand": "Duckworth", "title": "Duckworth Merino Wool Powder Hoody Fleece Sweatshirt", "category": "hoodies"},
    {"brand": "BYLT", "title": "Mens Brushed Bamboo Hoodie Black", "category": "hoodies"},
]


def _self_with_strip(monkeypatch, *, products=None, fresh=True):
    """A handler double holding a real SessionState with picks on screen."""
    monkeypatch.setattr(cfg, "EURA_SHOP_CONTINUITY", True)
    s = types.SimpleNamespace()
    state = SessionState(user_id="u1")
    state.turns_elapsed = 3
    state.note_shop_turn("hoodies", "streetwear")
    state.turns_elapsed = 4 if fresh else 40
    state.last_shop_products = _WRONG_STRIP if products is None else products
    s.state = state

    called = {}

    async def _shop(params, user_input, context):
        called["params"] = params
        called["user_input"] = user_input
        return {"response": "searched", "data": {"products": []}}

    s._handle_shop_for_item = _shop
    s._calls = called
    return s


@pytest.mark.asyncio
async def test_a_correction_routes_into_search_not_into_coaching(monkeypatch):
    """The whole defect in one assertion: this turn must reach the shop handler."""
    me = _self_with_strip(monkeypatch)
    out = await SelectionHandlersMixin._maybe_reroute_shop_correction(
        me, {}, "This isn't really streetwear anymore", {}
    )
    assert out is not None, "the correction fell through to the coaching reroute again"
    assert me._calls["params"]["item"] == "hoodies", "the search lost the garment under discussion"


@pytest.mark.asyncio
async def test_the_reassertion_is_carried_not_rejected(monkeypatch):
    """THE INVERSION. "streetwear" is what he WANTS; putting it in the rejection list would demote
    exactly the brands he is asking for."""
    me = _self_with_strip(monkeypatch)
    await SelectionHandlersMixin._maybe_reroute_shop_correction(me, {}, "I just want streetwear hoodies", {})

    assert me.state.last_shop_aesthetic == "streetwear"
    assert "streetwear" not in me.state.shop_negative_terms
    assert "streetwear" not in me.state.shop_negative_attributes


@pytest.mark.asyncio
async def test_the_rejection_names_what_the_shelf_actually_served(monkeypatch):
    """Read off the RESULTS, never off the utterance — the utterance contains no rejected term."""
    me = _self_with_strip(monkeypatch)
    await SelectionHandlersMixin._maybe_reroute_shop_correction(me, {}, "I just want streetwear hoodies", {})
    assert set(me.state.shop_negative_attributes) == {"merino", "travel", "bamboo"}


@pytest.mark.asyncio
async def test_two_corrections_accumulate_rather_than_replace(monkeypatch):
    """A user who rejects two directions over two turns means both."""
    me = _self_with_strip(monkeypatch)
    await SelectionHandlersMixin._maybe_reroute_shop_correction(me, {}, "I just want streetwear hoodies", {})
    me.state.last_shop_products = [{"brand": "X", "title": "Corporate Business Quarter Zip", "category": "tops"}]
    await SelectionHandlersMixin._maybe_reroute_shop_correction(me, {}, "only streetwear", {})

    assert {"merino", "travel", "bamboo"} <= set(me.state.shop_negative_attributes)
    assert "corporate" in me.state.shop_negative_attributes


@pytest.mark.asyncio
async def test_an_ordinary_improvement_question_is_left_alone(monkeypatch):
    """ "what would you change about this" is the handler's real job and must still reach it."""
    me = _self_with_strip(monkeypatch)
    out = await SelectionHandlersMixin._maybe_reroute_shop_correction(me, {}, "what would you change", {})
    assert out is None
    assert me._calls == {}


@pytest.mark.asyncio
async def test_a_correction_with_no_picks_on_screen_is_not_a_shop_turn(monkeypatch):
    """Without a strip there is nothing to correct — this is a coaching turn."""
    me = _self_with_strip(monkeypatch, products=[])
    out = await SelectionHandlersMixin._maybe_reroute_shop_correction(
        me, {}, "This isn't really streetwear anymore", {}
    )
    assert out is None


@pytest.mark.asyncio
async def test_a_stale_strip_does_not_reopen_a_finished_hunt(monkeypatch):
    """Forty turns later, "only streetwear" is a conversation, not a re-search."""
    me = _self_with_strip(monkeypatch, fresh=False)
    out = await SelectionHandlersMixin._maybe_reroute_shop_correction(me, {}, "only streetwear", {})
    assert out is None


@pytest.mark.asyncio
async def test_the_flag_off_leaves_the_old_path_exactly_as_it_was(monkeypatch):
    me = _self_with_strip(monkeypatch)
    monkeypatch.setattr(cfg, "EURA_SHOP_CONTINUITY", False)
    out = await SelectionHandlersMixin._maybe_reroute_shop_correction(
        me, {}, "This isn't really streetwear anymore", {}
    )
    assert out is None


@pytest.mark.asyncio
async def test_the_inversion_guard_covers_the_attribute_axis_too(monkeypatch):
    """The lane list is usually empty on open-web results and the attribute list is the populated
    one, so guarding only the first would guard the wrong half."""
    me = _self_with_strip(monkeypatch)
    me.state.shop_negative_attributes = ["streetwear"]  # as if a derivation had inverted
    me.state.shop_negative_terms = ["streetwear"]
    await SelectionHandlersMixin._maybe_reroute_shop_correction(me, {}, "I just want streetwear hoodies", {})

    assert "streetwear" not in me.state.shop_negative_terms
    assert "streetwear" not in me.state.shop_negative_attributes
