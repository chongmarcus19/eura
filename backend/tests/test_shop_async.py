"""Unit tests for the async-decoupled shop path (board #20).

Fully offline (no SerpAPI, no LLM, no DB). Covers:
  - MiraController._fire_shop_search / await_pending_shop (fire, consume, latest-wins)
  - _narrate_pending_shop gating (in-flight, deferred intent, staleness, error, narrate)
  - _handle_shop_for_item Phase-1 async branch (canned bridge + fire, no inline search)

Run:  cd backend && pytest tests/test_shop_async.py -q
"""

from __future__ import annotations

import asyncio
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.mart.recommend as rec_mod
import utils.config as cfg
from controller.handlers.chat_handlers import ChatHandlersMixin
from controller.mira_controller import MiraController


def _bare_controller() -> MiraController:
    """A MiraController with just the state the shop-async methods touch (no DB/FSM)."""
    c = MiraController.__new__(MiraController)
    c._pending_shop = None
    c.user_id = "u"
    c.modality = "voice"
    # Minimal session state — the empty-search flag (board commerce P2/P3) is written by
    # _narrate_pending_shop / resolve_pending_shop_for_harness on an empty result.
    c.state = types.SimpleNamespace(shop_search_empty=False, conversation_history=[])
    return c


def _fake_reco(products, *, delay=0.0, raises=False):
    async def reco(query, **kw):
        if delay:
            await asyncio.sleep(delay)
        if raises:
            raise RuntimeError("serpapi boom")
        return list(products)

    return reco


# --- _fire_shop_search / await_pending_shop -----------------------------------------


async def test_fire_then_await_returns_products_and_consumes(monkeypatch):
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "Uniqlo", "title": "Tee"}]))
    c = _bare_controller()
    c._fire_shop_search("navy tee", None, "minimalist")
    assert c._pending_shop is not None and c._pending_shop["task"] is not None
    products = await c.await_pending_shop(timeout=5)
    assert products and products[0]["brand"] == "Uniqlo"
    assert c._pending_shop is None  # consumed


async def test_latest_request_cancels_prior(monkeypatch):
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "X"}], delay=0.2))
    c = _bare_controller()
    c._fire_shop_search("first", None, "")
    first = c._pending_shop["task"]
    c._fire_shop_search("second", None, "")
    await asyncio.sleep(0.05)
    assert first.cancelled() or first.done()
    assert c._pending_shop["query"] == "second"


async def test_await_returns_empty_on_error(monkeypatch):
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([], raises=True))
    c = _bare_controller()
    c._fire_shop_search("boom", None, "")
    products = await c.await_pending_shop(timeout=5)
    assert products == []
    assert c._pending_shop is None


# --- _narrate_pending_shop gating ----------------------------------------------------


async def test_narrate_none_while_in_flight(monkeypatch):
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "X"}], delay=0.5))
    c = _bare_controller()
    c._fire_shop_search("q", None, "")
    out = await c._narrate_pending_shop("anything", "general_chat")
    assert out is None  # task not done yet
    assert c._pending_shop is not None


async def test_narrate_defers_on_specific_intent(monkeypatch):
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "X", "title": "T"}]))
    c = _bare_controller()
    c._fire_shop_search("q", None, "")
    await asyncio.sleep(0.05)  # let the search complete
    out = await c._narrate_pending_shop("what's the weather", "weather_check")
    assert out is None  # specific-answer intent runs its own handler
    assert c._pending_shop is not None  # products kept for a later neutral turn


async def test_narrate_drops_stale_results(monkeypatch):
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "X", "title": "T"}]))
    monkeypatch.setattr(cfg, "EURA_SHOP_PENDING_TTL_SEC", 0.0)  # everything is instantly stale
    c = _bare_controller()
    c._fire_shop_search("q", None, "")
    await asyncio.sleep(0.05)
    out = await c._narrate_pending_shop("cool", "general_chat")
    assert out is None
    assert c._pending_shop is None  # dropped silently


async def test_narrate_deflects_on_empty(monkeypatch):
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([]))  # zero results
    c = _bare_controller()
    c._fire_shop_search("nothing", None, "")
    await asyncio.sleep(0.05)
    out = await c._narrate_pending_shop("ok", "general_chat")
    assert out is not None and out["data"]["shop_narrated"] is True
    assert "couldn't" in out["response"].lower()
    assert c._pending_shop is None
    assert c.state.shop_search_empty is True  # board commerce P2/P3 — async empty flagged


async def test_narrate_renders_products_when_ready(monkeypatch):
    monkeypatch.setattr(
        rec_mod, "recommend_products", _fake_reco([{"brand": "Uniqlo", "title": "Overshirt", "price": "$60"}])
    )
    c = _bare_controller()

    async def _narrate_stub(query, budget_max, products, user_input, **_kw):
        return {"response": "Uniqlo's the move.", "data": {"products": products, "query": query}}

    c._narrate_shop_products = _narrate_stub  # avoid LLM/coaching-context
    c._fire_shop_search("overshirt", None, "")
    await asyncio.sleep(0.05)
    out = await c._narrate_pending_shop("what else", "general_chat")
    assert out["response"] == "Uniqlo's the move."
    assert out["data"]["shop_narrated"] is True
    assert out["data"]["products"][0]["brand"] == "Uniqlo"
    assert c._pending_shop is None


async def test_count_rides_pending_slot_into_narration(monkeypatch):
    """Board commerce P4: a count stated on the original shop turn is stashed on the pending
    slot and threaded into the LATER narration turn (sync parse, async narrate)."""
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "Uniqlo", "title": "Tee"}]))
    c = _bare_controller()
    seen = {}

    async def _narrate_stub(query, budget_max, products, user_input, count=None, over_cap=False):
        seen["count"] = count
        seen["over_cap"] = over_cap
        return {"response": "ok", "data": {"products": products, "query": query}}

    c._narrate_shop_products = _narrate_stub
    c._fire_shop_search("tees", None, "", narrate_count=5, over_cap=False)
    assert c._pending_shop["narrate_count"] == 5  # stashed at fire time
    await asyncio.sleep(0.05)
    await c._narrate_pending_shop("what else", "general_chat")
    assert seen == {"count": 5, "over_cap": False}  # threaded through to narration


async def test_resolve_for_harness_awaits_and_narrates(monkeypatch):
    # Immediate-mode (board #23): await the background search AND narrate, so the harness
    # response is the product narration, not the bridge.
    monkeypatch.setattr(
        rec_mod, "recommend_products", _fake_reco([{"brand": "Uniqlo", "title": "Overshirt", "price": "$60"}])
    )
    c = _bare_controller()

    async def _narrate_stub(query, budget_max, products, user_input, **_kw):
        return {"response": f"{products[0]['brand']} is the move.", "data": {"products": products, "query": query}}

    c._narrate_shop_products = _narrate_stub
    c._fire_shop_search("overshirt", None, "")
    resolved = await c.resolve_pending_shop_for_harness("overshirt", timeout=5)
    assert resolved["products"][0]["brand"] == "Uniqlo"
    assert resolved["response"] == "Uniqlo is the move."
    assert c._pending_shop is None  # consumed


async def test_resolve_for_harness_empty_returns_no_response(monkeypatch):
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([]))  # zero results
    c = _bare_controller()
    c._fire_shop_search("nothing", None, "")
    resolved = await c.resolve_pending_shop_for_harness("nothing", timeout=5)
    assert resolved["products"] == []
    assert resolved["response"] is None  # no narration → harness keeps the bridge
    assert c.state.shop_search_empty is True  # board commerce P2/P3 — harness empty flagged


async def test_prehook_gate_skips_handler_when_narration_ready(monkeypatch):
    # Pins the process_user_request pre-hook contract (mira_controller.py L837-848):
    #   _shop_narration = await self._narrate_pending_shop(...)
    #   if _shop_narration is not None: responses.append(_shop_narration)
    #   for intent_data in (intents[:1] if _shop_narration is None else []): <run handler>
    # When a narration is ready, the handler loop MUST be skipped (no double response).
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "Uniqlo", "title": "Tee"}]))
    c = _bare_controller()

    async def _narrate_stub(query, budget_max, products, user_input, **_kw):
        return {"response": "narrated", "data": {"products": products}}

    c._narrate_shop_products = _narrate_stub
    c._fire_shop_search("tee", None, "")
    await asyncio.sleep(0.05)  # let the search complete

    intents = [{"intent": "general_chat"}]
    narration = await c._narrate_pending_shop("hi", intents[0]["intent"])
    handler_intents = list(intents[:1] if narration is None else [])  # the exact gate
    assert narration is not None
    assert handler_intents == []  # handler skipped — narration is the turn's response


async def test_prehook_gate_runs_handler_when_no_pending():
    # Mirror of the gate when there's nothing pending: handler runs as normal.
    c = _bare_controller()  # _pending_shop is None
    intents = [{"intent": "general_chat"}]
    narration = await c._narrate_pending_shop("hi", intents[0]["intent"])
    handler_intents = list(intents[:1] if narration is None else [])
    assert narration is None
    assert handler_intents == intents[:1]  # handler runs normally


async def test_narrate_reads_task_result_if_callback_not_fired_yet():
    # Race guard: task is DONE but the done-callback hasn't populated pending["products"]
    # yet. _narrate_pending_shop must read the result directly, not mis-deflect as empty.
    async def _r():
        return [{"brand": "Uniqlo", "title": "Tee", "price": "$20"}]

    task = asyncio.ensure_future(_r())
    await task  # completed, but we leave pending["products"] = None (no callback wired)

    c = _bare_controller()
    c._pending_shop = {
        "query": "tee",
        "budget_max": None,
        "products": None,  # callback hasn't run
        "error": False,
        "fired_at": time.monotonic(),
        "task": task,
    }

    async def _narrate_stub(query, budget_max, products, user_input, **_kw):
        return {"response": f"{products[0]['brand']} works.", "data": {"products": products}}

    c._narrate_shop_products = _narrate_stub
    out = await c._narrate_pending_shop("anything", "general_chat")
    assert out is not None
    assert "couldn't" not in out["response"].lower()  # NOT mis-deflected
    assert out["response"] == "Uniqlo works."


# --- Phase 1 handler bridge ----------------------------------------------------------


def _async_self():
    s = types.SimpleNamespace()
    s.user_id = "u"
    s.modality = "voice"
    s.db = types.SimpleNamespace(get_taste_identity=lambda uid: {"synthesized_anchor": "rugged"})
    # Budget lives on session state (board #8: upstream parses every turn and persists it);
    # the handler reads state.shop_budget_max, so seed it here as upstream would.
    s.state = types.SimpleNamespace(conversation_history=[], shop_budget_max=300.0)
    fired = {}
    # dislikes (board #25 Fix D) + narrate_count/over_cap (board commerce P4) are optional/
    # additive — defaults keep old callers working.
    s._fire_shop_search = lambda q, b, t, d=None, narrate_count=None, over_cap=False: fired.update(
        query=q, budget=b, taste=t, dislikes=d, narrate_count=narrate_count, over_cap=over_cap
    )
    s._fired = fired
    return s


async def test_handler_async_branch_returns_bridge_and_fires(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", True)

    async def reco(*a, **k):  # must NOT be called on the async branch
        raise AssertionError("recommend_products should not run inline in async mode")

    monkeypatch.setattr(rec_mod, "recommend_products", reco)
    s = _async_self()
    out = await ChatHandlersMixin._handle_shop_for_item(
        s, {"item": "field jacket"}, "find me 5 field jackets under $300", {}
    )
    assert out["data"] == {"shop_pending": True, "query": "field jacket"}
    assert out["response"]  # a canned bridge line
    assert s._fired["query"] == "field jacket"
    assert s._fired["budget"] == 300.0
    assert s._fired["taste"] == "rugged"
    # dislikes threaded to the async path (empty here: fake db has no style-prefs accessor).
    assert s._fired["dislikes"] == []
    # board commerce P4 — the requested count ("5") rides the fire into the pending slot,
    # and the count is mirrored on session state for the coaching context.
    assert s._fired["narrate_count"] == 5
    assert s._fired["over_cap"] is False
    assert s.state.shop_product_count == 5


# --- shop_search_empty flag (board commerce P2/P3) -----------------------------------


def _sync_self():
    """Fake handler self for the SYNCHRONOUS shop path (EURA_SHOP_ASYNC=0)."""
    s = types.SimpleNamespace()
    s.user_id = "u"
    s.modality = "voice"
    s.db = types.SimpleNamespace(
        get_taste_identity=lambda uid: {"synthesized_anchor": "rugged"},
        get_user_style_preferences=lambda uid: {},
    )
    s.state = types.SimpleNamespace(conversation_history=[], shop_budget_max=None, shop_search_empty=False)
    return s


async def test_sync_empty_sets_shop_search_empty(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", False)
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([]))  # zero results
    s = _sync_self()
    out = await ChatHandlersMixin._handle_shop_for_item(s, {"item": "overshirt"}, "find me an overshirt", {})
    assert out["data"] is None
    assert s.state.shop_search_empty is True  # empty flagged for the narration prompt


async def test_flag_resets_at_entry_on_next_turn(monkeypatch):
    """Reviewer point: the flag is reset at the START of every shop turn, not just unset on
    success. An empty turn followed by a non-empty turn must end with the flag False."""
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", False)
    s = _sync_self()

    async def _narrate_stub(query, budget_max, products, user_input, **_kw):
        return {"response": "got some.", "data": {"products": products, "query": query}}

    s._narrate_shop_products = _narrate_stub

    # Turn 1: empty → flag True
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([]))
    await ChatHandlersMixin._handle_shop_for_item(s, {"item": "overshirt"}, "find me an overshirt", {})
    assert s.state.shop_search_empty is True

    # Turn 2: non-empty → entry reset clears the stale True, no empty-set fires
    monkeypatch.setattr(
        rec_mod, "recommend_products", _fake_reco([{"brand": "Uniqlo", "title": "Tee", "price": "$20"}])
    )
    await ChatHandlersMixin._handle_shop_for_item(s, {"item": "tee"}, "find me a tee", {})
    assert s.state.shop_search_empty is False  # reset at entry, not inherited from turn 1


async def test_build_coaching_context_emits_shop_search_empty():
    """The flag set on session state must actually reach the coaching context dict that
    feeds the narration prompt (board commerce P2/P3). Heavy deps (Tier-1 memory, profile,
    enrichment, FSM) are stubbed so this stays offline."""
    c = MiraController.__new__(MiraController)
    c.fsm = None  # camera_active is a property derived from fsm -> False
    c._tier1_memory = {}
    c._tier2_recalls = []
    c._current_cv_context = None
    c._enrichment_task = None
    c._sourced_context = None
    c._pipeline_metrics = {}
    c.state = types.SimpleNamespace(conversation_history=[], shop_search_empty=True, context={})

    async def _noop_tier1():
        return None

    c._ensure_tier1_loaded = _noop_tier1
    c._get_cached_user_profile = lambda: {}
    c._recent_conversation_block = lambda: ""

    ctx = await c._build_coaching_context("anything")
    assert ctx["shop_search_empty"] is True

    c.state.shop_search_empty = False
    ctx2 = await c._build_coaching_context("anything")
    assert ctx2["shop_search_empty"] is False
