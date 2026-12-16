"""A text shop turn's wait fits inside the handler that hosts it, and a timed-out turn keeps its cards.

PROD, 2026-09-10 16:36, "find me some uniqlo shirts" on the text door:

    18.730  handler start (timeout=25s)
    19.023  first_party: uniqlo sells nothing on Shopify -- widening to open web
    41.677  shop_search_empty ... attempts=2 timeout=11.0s ReadTimeout (SerpAPI, 22.9s)
    41.696  shop_async_search_ms=22945 (5 results)          <- PRODUCTS IN HAND
    43.731  Handler 'shop_for_item' timed out after 25s     <- narration had 2s
    43.741  response_data is None                            <- the 5 products, gone

The text peek waited EURA_SHOP_SEARCH_TIMEOUT + 0.5 = 25.5s inside a handler killed at 25.0s,
so any search slower than ~14s was guaranteed to lose the turn AND the products it found. Two
marks now: narrate if the search lands early enough, reveal plain if it lands late, and if the
dispatcher still has to kill the handler, ship whatever the slot holds.

Run:  cd backend && pytest tests/test_shop_text_budget.py -q
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import utils.config as cfg
from controller.handlers.chat_handlers import ChatHandlersMixin
from controller.eura_controller import _HANDLER_TIMEOUTS, EuraController

PRODUCTS = [{"brand": "Uniqlo", "title": "Oxford Shirt", "price": 39.9, "url": "https://x/1"}]
BUDGET = float(_HANDLER_TIMEOUTS["shop_for_item"])


def _text_self(peeks, monkeypatch=None):
    """A text-door handler whose peek answers from `peeks` in order and records each timeout.

    With `monkeypatch`, the handler's clock is a fake that the peek advances by the timeout it
    was given -- so the second mark is measured the way prod measures it, against time actually
    spent waiting, not against a stub that returns instantly.
    """
    s = types.SimpleNamespace()
    s.clock = 1000.0
    if monkeypatch is not None:
        from controller.handlers import chat_handlers as _ch

        monkeypatch.setattr(_ch, "time", types.SimpleNamespace(monotonic=lambda: s.clock))
    s.user_id = "u"
    s.modality = "text"
    s.db = types.SimpleNamespace(get_taste_identity=lambda uid: {"synthesized_anchor": "clean"})
    s.state = types.SimpleNamespace(conversation_history=[], shop_budget_max=None)
    s._tier1_memory = {}
    s._pending_shop = {"query": "uniqlo shirts", "report": {}}
    s._fire_shop_search = lambda *a, **k: None
    s.peek_timeouts = []
    s.dropped = 0

    async def _ensure_tier1_loaded():
        return None

    async def _peek(timeout):
        s.peek_timeouts.append(timeout)
        s.clock += timeout  # the wait ran its full course
        return peeks.pop(0) if peeks else None

    async def _narrate(*a, **k):
        raise AssertionError("narration must not run on the plain-reveal path")

    async def _await_resolution(pending, deadline):
        return True

    s._ensure_tier1_loaded = _ensure_tier1_loaded
    s.peek_pending_shop = _peek
    s._narrate_shop_products = _narrate
    s._drop_pending_shop = lambda: setattr(s, "dropped", s.dropped + 1)
    s._schedule_shop_delivery = lambda: (_ for _ in ()).throw(AssertionError("text never bridges"))
    s._schedule_shop_link_patch = lambda q: None
    s.await_shop_resolution = _await_resolution
    return s


@pytest.fixture
def shop_on(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", True)
    return monkeypatch


async def _turn(s):
    return await ChatHandlersMixin._handle_shop_for_item(s, {"item": "uniqlo shirts"}, "find me some uniqlo shirts", {})


# ---------------------------------------------------------------------------
# 1. The two marks.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_first_peek_leaves_room_to_narrate(shop_on):
    """25.5s inside a 25s handler was the bug. The first mark is budget minus the narration reserve."""
    s = _text_self(peeks=[PRODUCTS], monkeypatch=shop_on)
    await _turn(s)
    assert s.peek_timeouts[0] == pytest.approx(BUDGET - cfg.EURA_SHOP_TEXT_NARRATION_RESERVE_SEC)
    assert s.peek_timeouts[0] < BUDGET


@pytest.mark.asyncio
async def test_a_search_that_lands_late_ships_plain_instead_of_dying(shop_on):
    """The prod turn: search lands after the narration mark but before the handler dies."""
    s = _text_self(peeks=[None, PRODUCTS], monkeypatch=shop_on)
    out = await _turn(s)

    assert out["data"]["products"] == PRODUCTS
    assert out["response"] == "I found a few options for uniqlo shirts."
    assert len(s.peek_timeouts) == 2, "one wait for a narrated result, one for a plain one"
    # The two waits together land exactly on the reveal mark: the whole budget minus the reserve.
    assert s.peek_timeouts[0] == pytest.approx(BUDGET - cfg.EURA_SHOP_TEXT_NARRATION_RESERVE_SEC)
    assert sum(s.peek_timeouts) == pytest.approx(BUDGET - cfg.EURA_SHOP_TEXT_REVEAL_RESERVE_SEC)
    assert s.dropped == 1


@pytest.mark.asyncio
async def test_a_search_that_never_lands_still_deflects(shop_on):
    s = _text_self(peeks=[None, None])
    out = await _turn(s)
    assert "Couldn't pull anything clean" in out["response"]
    assert out["data"] == {"query": "uniqlo shirts"}
    assert s.state.shop_search_empty is True
    assert s.dropped == 1


@pytest.mark.asyncio
async def test_a_late_closest_pick_reveal_names_the_missing_brand(shop_on, monkeypatch):
    """Closest picks for a brand nothing verified as ship on the plain reveal too, and the plain
    line must still lead with the miss — the reveal is exactly the path with no narrator."""
    closest = [{**PRODUCTS[0], "brand": "Muji", "closest_to_brand": "Uniqlo"}]
    s = _text_self(peeks=[None, closest], monkeypatch=monkeypatch)
    out = await _turn(s)
    assert out["response"].startswith("Uniqlo isn't somewhere I can buy from"), out
    assert out["data"]["products"] == closest


@pytest.mark.asyncio
async def test_the_marks_are_measured_from_handler_start_not_from_the_peek(shop_on):
    """Work above the peek (profile loads today, the search planner next) spends the dispatcher's
    25s before the first peek starts. Both marks must still land inside the kill."""
    s = _text_self(peeks=[None, None], monkeypatch=shop_on)

    async def _slow_tier1():
        s.clock += 3.0  # three seconds of pre-peek work

    s._ensure_tier1_loaded = _slow_tier1
    await _turn(s)
    assert s.peek_timeouts[0] == pytest.approx(BUDGET - 3.0 - cfg.EURA_SHOP_TEXT_NARRATION_RESERVE_SEC)
    assert 3.0 + sum(s.peek_timeouts) == pytest.approx(BUDGET - cfg.EURA_SHOP_TEXT_REVEAL_RESERVE_SEC)


@pytest.mark.asyncio
async def test_a_search_still_running_at_the_reveal_mark_is_deferred_not_cancelled(shop_on):
    """Commerce probe 2026-09-15: late results were cancelled at ~23s. Keep the task and reveal
    on the next message."""
    s = _text_self(peeks=[None, None], monkeypatch=shop_on)
    s._pending_shop["task"] = types.SimpleNamespace(done=lambda: False)
    out = await _turn(s)
    assert out["response"].startswith("Still pulling those")
    assert out["data"] == {"query": "uniqlo shirts", "shop_deferred": True}
    assert s._pending_shop["deferred_text"] is True
    assert s.dropped == 0, "the in-flight search must not be cancelled"


@pytest.mark.asyncio
async def test_a_deferred_text_result_is_narrated_on_the_next_message(shop_on):
    c = EuraController.__new__(EuraController)
    c.modality = "text"

    async def _search():
        await asyncio.sleep(0.05)
        return PRODUCTS

    task = asyncio.ensure_future(_search())
    c._pending_shop = {"query": "uniqlo shirts", "task": task, "deferred_text": True, "report": {}, "fired_at": 0.0}
    c.state = types.SimpleNamespace(shop_search_empty=False)

    def _done(t):
        c._pending_shop["products"] = t.result()

    task.add_done_callback(_done)

    async def _narrate(query, budget_max, products, user_input, **kw):
        return {"response": "The oxford is the pick.", "data": {"products": products, "query": query}}

    c._narrate_shop_products = _narrate
    import time as _time

    c._pending_shop["fired_at"] = _time.monotonic()
    out = await c._narrate_pending_shop("ok", "general_chat")
    assert out is not None and out["data"]["products"] == PRODUCTS


def test_voice_delivery_waits_longer_than_the_voice_search_can_run():
    """Review of the plan: a 40s search would outlive a 30s delivery wait and silently drop voice
    results. The delivery wait is derived from the voice ceiling; only text runs longer."""
    from controller import shop_transport

    assert shop_transport._DELIVERY_WAIT_SEC > cfg.EURA_SHOP_SEARCH_TIMEOUT
    assert cfg.EURA_SHOP_TEXT_SEARCH_TIMEOUT >= cfg.EURA_SHOP_SEARCH_TIMEOUT


@pytest.mark.asyncio
async def test_voice_is_untouched(shop_on):
    """Voice keeps its short peek and its bridge; the two marks are a text-door repair."""
    s = _text_self(peeks=[None])
    s.modality = "voice"
    s._schedule_shop_delivery = lambda: setattr(s, "bridged", True)
    out = await _turn(s)
    assert s.peek_timeouts == [cfg.EURA_SHOP_INFLIGHT_AWAIT_SEC]
    assert out["data"]["shop_pending"] is True
    assert s.bridged is True


# ---------------------------------------------------------------------------
# 2. The dispatcher's salvage.
# ---------------------------------------------------------------------------


def _controller(pending):
    c = EuraController.__new__(EuraController)
    c._pending_shop = pending
    c.state = types.SimpleNamespace(session_id="sess")
    return c


def test_salvage_ships_what_the_slot_holds():
    c = _controller({"query": "uniqlo shirts", "budget_max": 80.0, "products": PRODUCTS, "task": None})
    out = c._timeout_keep_shop_products()
    assert out["data"] == {"products": PRODUCTS, "query": "uniqlo shirts", "budget_max": 80.0}
    assert "uniqlo shirts" in out["response"]
    assert c._pending_shop is None, "the slot is consumed so the next turn does not narrate it again"


@pytest.mark.parametrize(
    "pending",
    [
        None,
        {"query": "q", "products": None, "task": None},
        {"query": "q", "products": [], "task": None},
        {"query": "q", "products": PRODUCTS, "task": None, "cards_delivered": True},
        {"query": "q", "products": PRODUCTS, "task": None, "narrated": True},
    ],
)
def test_salvage_declines_when_there_is_nothing_new_to_show(pending):
    c = _controller(pending)
    assert c._timeout_keep_shop_products() is None
    assert c._pending_shop is pending, "declining must not touch the slot"


@pytest.mark.asyncio
async def test_a_timed_out_shop_handler_returns_its_products(monkeypatch):
    """Through the real dispatcher: the handler is killed, the products still come back."""
    c = _controller({"query": "uniqlo shirts", "budget_max": None, "products": PRODUCTS, "task": None})
    c._inject_timeout = True  # S7's real wait_for, 0.05s clock

    async def _hangs(self, params, user_input, context):
        await asyncio.sleep(5)

    monkeypatch.setattr(EuraController, "_handle_shop_for_item", _hangs)
    out = await c._execute_handler("shop_for_item", {}, "find me some uniqlo shirts", {})
    assert out["data"]["products"] == PRODUCTS


@pytest.mark.asyncio
async def test_a_timed_out_shop_handler_with_nothing_in_hand_falls_back_as_before(monkeypatch):
    c = _controller({"query": "uniqlo shirts", "budget_max": None, "products": None, "task": None})
    c._inject_timeout = True
    c.fsm = None

    async def _hangs(self, params, user_input, context):
        await asyncio.sleep(5)

    monkeypatch.setattr(EuraController, "_handle_shop_for_item", _hangs)
    out = await c._execute_handler("shop_for_item", {}, "find me some uniqlo shirts", {})
    assert out["data"] is None
    assert "taking longer" in out["response"]
