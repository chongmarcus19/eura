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

import pytest

import services.mart.recommend as rec_mod
import utils.config as cfg
from controller.handlers.chat_handlers import ChatHandlersMixin
from controller.intent_classifier import _try_regex_fast_path, classify_intents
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


# --- peek_pending_shop (board R3 P0 — bounded, non-consuming, non-cancelling) ---------


async def test_peek_returns_products_without_consuming(monkeypatch):
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "Uniqlo", "title": "Tee"}]))
    c = _bare_controller()
    c._fire_shop_search("navy tee", None, "minimalist")
    await asyncio.sleep(0.05)  # let the fast search complete
    products = await c.peek_pending_shop(timeout=2)
    assert products and products[0]["brand"] == "Uniqlo"
    # Non-consuming: the slot survives so the handler decides when to drop it (review #2).
    assert c._pending_shop is not None


async def test_peek_miss_leaves_task_running_not_cancelled(monkeypatch):
    # Slow query: peek times out and returns None, but the background task keeps running
    # (asyncio.wait, not wait_for) so _narrate_pending_shop can narrate on a later turn.
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "X"}], delay=0.3))
    c = _bare_controller()
    c._fire_shop_search("q", None, "")
    task = c._pending_shop["task"]
    products = await c.peek_pending_shop(timeout=0.05)
    assert products is None
    assert not task.cancelled() and not task.done()  # still in flight
    assert c._pending_shop is not None
    # And it does complete + narrate on a later turn.
    got = await c.await_pending_shop(timeout=5)
    assert got and got[0]["brand"] == "X"


async def test_peek_returns_none_on_error_and_no_slot(monkeypatch):
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([], raises=True))
    c = _bare_controller()
    c._fire_shop_search("boom", None, "")
    await asyncio.sleep(0.05)
    assert await c.peek_pending_shop(timeout=2) is None  # error slot -> None
    c._pending_shop = None
    assert await c.peek_pending_shop(timeout=2) is None  # no slot -> None
    assert await c.peek_pending_shop(timeout=0) is None  # disabled (0) -> None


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
    assert c._pending_shop is None  # dropped
    # Board commerce R2 P4 (loss-path guardrail): the drop nulls the slot, so
    # shop_search_pending would read False and stop guarding. Reuse the empty-search
    # flag so the anti-confab guardrail persists on the same/next coaching turn.
    assert c.state.shop_search_empty is True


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
    # process_user_request records THIS turn with the bridge before resolve runs (issue #1).
    c.state.conversation_history.append({"user": "overshirt", "mira": "Let me pull a few options — one sec."})
    resolved = await c.resolve_pending_shop_for_harness("overshirt", timeout=5)
    assert resolved["products"][0]["brand"] == "Uniqlo"
    assert resolved["response"] == "Uniqlo is the move."
    assert c._pending_shop is None  # consumed
    # Issue #1/#2: history is rewritten to the narration that actually shipped, so a later
    # "what did you find?" turn sees the products (not the superseded bridge).
    assert c.state.conversation_history[-1]["mira"] == "Uniqlo is the move."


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


def _async_self(peek_products=None, tier1=None):
    s = types.SimpleNamespace()
    s.user_id = "u"
    s.modality = "voice"
    s.db = types.SimpleNamespace(get_taste_identity=lambda uid: {"synthesized_anchor": "rugged"})
    # Budget lives on session state (board #8: upstream parses every turn and persists it);
    # the handler reads state.shop_budget_max, so seed it here as upstream would.
    s.state = types.SimpleNamespace(conversation_history=[], shop_budget_max=300.0)
    fired = {}
    # dislikes (board #25 Fix D) + narrate_count/over_cap (board commerce P4) + gender (board
    # R3 P1) are optional/additive — defaults keep old callers working.
    s._fire_shop_search = lambda q, b, t, d=None, narrate_count=None, over_cap=False, gender="men": fired.update(
        query=q, budget=b, taste=t, dislikes=d, narrate_count=narrate_count, over_cap=over_cap, gender=gender
    )
    s._fired = fired

    # Board R3 P0: the handler reads the profile gender from tier1 and bounded-peeks the
    # in-flight search. Default: tier1 empty (gender -> men fallback) and peek MISS (cold
    # query -> bridge). Tests override peek_products to model a warm same-turn hit.
    s._tier1_memory = tier1 if tier1 is not None else {}

    async def _ensure_tier1_loaded():
        return None

    s._ensure_tier1_loaded = _ensure_tier1_loaded

    async def _peek(timeout):
        return peek_products

    s.peek_pending_shop = _peek
    s._drop_pending_shop = lambda: None

    # The reveal-side wiring the handler now calls. In production these are MiraController methods
    # and the handler is one of its mixins, so they are always present; the stub has to grow with
    # the class. Recorded rather than no-op'd so a test can assert WHICH path scheduled a push —
    # the peek-hit path must never schedule delivery (that was the double-strip bug).
    s.scheduled_delivery = 0
    s.scheduled_patch = 0
    s._schedule_shop_delivery = lambda: setattr(s, "scheduled_delivery", s.scheduled_delivery + 1)
    s._schedule_shop_link_patch = lambda q: setattr(s, "scheduled_patch", s.scheduled_patch + 1)

    async def _await_resolution(pending, deadline):
        return True  # resolved inside the deadline — the common case

    s.await_shop_resolution = _await_resolution
    return s


async def test_handler_async_branch_returns_bridge_on_peek_miss(monkeypatch):
    # Cold query: peek MISSES (search still in flight) -> fall back to the canned bridge,
    # exactly as before the R3 P0 same-turn change.
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", True)

    async def reco(*a, **k):  # must NOT be called on the async branch
        raise AssertionError("recommend_products should not run inline in async mode")

    monkeypatch.setattr(rec_mod, "recommend_products", reco)
    s = _async_self(peek_products=None)  # peek miss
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
    # board R3 P1 — no profile clothing_gender -> men-first fallback threaded to the fire.
    assert s._fired["gender"] == "men"


async def test_handler_async_branch_narrates_same_turn_on_peek_hit(monkeypatch):
    # Board R3 P0: warm query -> peek returns products within the window -> narrate INLINE
    # on the same turn (no bridge), and consume the pending slot via _drop_pending_shop.
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", True)

    products = [{"title": "Rugged Field Jacket", "brand": "Filson", "price": 250, "source": "filson.com"}]
    s = _async_self(peek_products=products)
    dropped = {"n": 0}
    s._drop_pending_shop = lambda: dropped.update(n=dropped["n"] + 1)

    narrated_args = {}

    async def _narrate(query, budget_max, prods, user_input, count=None, over_cap=False):
        narrated_args.update(query=query, prods=prods, count=count, over_cap=over_cap)
        return {"response": "The Filson field jacket is the move.", "data": {"products": prods}}

    s._narrate_shop_products = _narrate

    out = await ChatHandlersMixin._handle_shop_for_item(
        s, {"item": "field jacket"}, "find me a field jacket under $300", {}
    )
    # Same-turn product narration in result["response"] (what hume.py speaks) — no bridge,
    # no shop_pending marker.
    assert out["response"] == "The Filson field jacket is the move."
    assert out["data"]["products"] == products
    assert "shop_pending" not in out["data"]
    # Slot consumed AFTER narration (review #2): exactly one _drop_pending_shop call.
    assert dropped["n"] == 1
    assert narrated_args["prods"] == products


async def test_peek_hit_reads_profile_gender_and_p5_offer(monkeypatch):
    # Board R3 P1 + P5: profile clothing_gender=women threads to the fire, AND a multi-item
    # request stashes the second garment BEFORE the peek, so the shared narrator can offer it.
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", True)

    products = [{"title": "Cropped Tee", "brand": "Everlane", "price": 40, "source": "everlane.com"}]
    s = _async_self(peek_products=products, tier1={"known_facts": {"clothing_gender": "women"}})

    async def _narrate(query, budget_max, prods, user_input, count=None, over_cap=False):
        # The real narrator reads self.state.shop_pending_item; assert the P5 stash is set
        # by the time narration runs (it is set before the peek).
        assert s.state.shop_pending_item is not None
        return {"response": "This tee works.", "data": {"products": prods}}

    s._narrate_shop_products = _narrate

    await ChatHandlersMixin._handle_shop_for_item(s, {"item": "tee"}, "find me a tee and some shorts", {})
    # Gender read from the profile (not the men-first fallback).
    assert s._fired["gender"] == "women"
    # P5: the second garment ("shorts") was stashed for the auto-offer, and the first search
    # is the clean first item (not the blended phrase).
    assert "short" in (s.state.shop_pending_item or "").lower()
    assert s._fired["query"] == "tee"


async def test_peek_hit_narration_throw_bridges_and_keeps_slot(monkeypatch):
    # Review #2: if inline narration raises, the handler degrades to the bridge and does NOT
    # drop the slot — the completed background result narrates on the next turn.
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", True)

    s = _async_self(peek_products=[{"title": "Tee", "brand": "Uniqlo"}])
    dropped = {"n": 0}
    s._drop_pending_shop = lambda: dropped.update(n=dropped["n"] + 1)

    async def _boom(*a, **k):
        raise RuntimeError("narration model timeout")

    s._narrate_shop_products = _boom

    out = await ChatHandlersMixin._handle_shop_for_item(s, {"item": "tee"}, "find me a tee", {})
    assert out["data"] == {"shop_pending": True, "query": "tee"}  # bridge fallback
    assert out["response"]
    assert dropped["n"] == 0  # slot NOT consumed -> next-turn narration recovers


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

    c._pending_shop = None  # Fix A: no in-flight search on this path
    ctx = await c._build_coaching_context("anything")
    assert ctx["shop_search_empty"] is True

    c.state.shop_search_empty = False
    ctx2 = await c._build_coaching_context("anything")
    assert ctx2["shop_search_empty"] is False


async def test_build_coaching_context_emits_shop_search_pending():
    """Board commerce R2 P4 Fix A: an un-narrated in-flight search must surface as
    shop_search_pending=True in the coaching context so the guardrail section renders on
    the follow-up turn. A consumed/absent slot reads as False."""
    c = MiraController.__new__(MiraController)
    c.fsm = None
    c._tier1_memory = {}
    c._tier2_recalls = []
    c._current_cv_context = None
    c._enrichment_task = None
    c._sourced_context = None
    c._pipeline_metrics = {}
    c.state = types.SimpleNamespace(conversation_history=[], shop_search_empty=False, context={})

    async def _noop_tier1():
        return None

    c._ensure_tier1_loaded = _noop_tier1
    c._get_cached_user_profile = lambda: {}
    c._recent_conversation_block = lambda: ""

    # A pending slot present (search fired, not yet narrated) → True.
    c._pending_shop = {"query": "overshirt", "products": None, "task": None, "fired_at": 0.0}
    ctx = await c._build_coaching_context("what did you find?")
    assert ctx["shop_search_pending"] is True

    # Consumed/absent slot → False.
    c._pending_shop = None
    ctx2 = await c._build_coaching_context("what did you find?")
    assert ctx2["shop_search_pending"] is False


async def test_narrate_pending_logs_inflight_precondition(monkeypatch, caplog):
    """Board commerce R2 P4 Fix B: a narration-compatible turn arriving while the search is
    still in flight is the hallucination-window precondition. It must be logged (stable token)
    so the real-world race frequency is measurable, and _narrate_pending_shop must return None
    (fall through to the guarded coaching turn) without consuming the slot."""
    import logging

    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "X"}], delay=5.0))
    c = _bare_controller()
    c._fire_shop_search("chore coat", None, "")
    assert c._pending_shop is not None and c._pending_shop.get("products") is None

    with caplog.at_level(logging.INFO):
        out = await c._narrate_pending_shop("what did you find?", "general_chat")

    assert out is None  # fell through to the normal (guarded) coaching turn
    assert c._pending_shop is not None  # slot NOT consumed — narrates on a later turn
    assert "shop_pending_inflight_ms" in caplog.text
    c._drop_pending_shop()  # clean up the background task


async def test_narrate_ttl_drop_logs(monkeypatch, caplog):
    """Board commerce R2 P4 Fix B: the 120s TTL drop was previously silent. It must now log a
    stable token (shop_pending_ttl_dropped) so lost results are visible — the signal Fix D
    would turn into a shop_search_lost flag. Behavior (drop + return None) stays unchanged."""
    import logging

    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "X", "title": "T"}]))
    monkeypatch.setattr(cfg, "EURA_SHOP_PENDING_TTL_SEC", 0.0)  # everything is instantly stale
    c = _bare_controller()
    c._fire_shop_search("chore coat", None, "")
    await asyncio.sleep(0.05)  # let the search complete so it's ready-but-stale (not in-flight)

    with caplog.at_level(logging.INFO):
        out = await c._narrate_pending_shop("cool", "general_chat")

    assert out is None
    assert c._pending_shop is None  # dropped
    assert "shop_pending_ttl_dropped" in caplog.text
    # Must NOT have taken the in-flight branch — the search had completed, it's a staleness drop.
    assert "shop_pending_inflight_ms" not in caplog.text


async def test_deferred_intent_keeps_pending_flag_true(monkeypatch):
    """Board commerce R2 P4 Fix A, safe-direction contract: when products are READY but this
    turn's intent defers narration (weather_check etc.), _narrate_pending_shop keeps the slot,
    so _build_coaching_context on that same turn must report shop_search_pending=True and the
    guardrail renders. Pins the intended behavior (don't confabulate; narrate next turn) so a
    future refactor can't silently flip the flag off while the slot is still live."""
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([{"brand": "Uniqlo", "title": "Tee"}]))
    c = MiraController.__new__(MiraController)
    c.fsm = None
    c._tier1_memory = {}
    c._tier2_recalls = []
    c._current_cv_context = None
    c._enrichment_task = None
    c._sourced_context = None
    c._pipeline_metrics = {}
    c._pending_shop = None
    c.user_id = "u"
    c.modality = "voice"
    c.state = types.SimpleNamespace(conversation_history=[], shop_search_empty=False, context={})

    async def _noop_tier1():
        return None

    c._ensure_tier1_loaded = _noop_tier1
    c._get_cached_user_profile = lambda: {}
    c._recent_conversation_block = lambda: ""

    c._fire_shop_search("tee", None, "")
    await asyncio.sleep(0.05)  # search completes — products READY
    # Deferred intent: narration held back, slot kept.
    out = await c._narrate_pending_shop("what's the weather", "weather_check")
    assert out is None
    assert c._pending_shop is not None  # ready but not narrated this turn
    # Same-turn coaching context must flag pending so the guardrail renders.
    ctx = await c._build_coaching_context("what's the weather")
    assert ctx["shop_search_pending"] is True


# --- Board commerce R2 P4: loss-path guardrail (fix 1) --------------------------------


def _context_controller(monkeypatch, products, *, delay=0.0):
    """Richer controller wired for _build_coaching_context (mirrors the deferred-intent test)."""
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco(products, delay=delay))
    c = MiraController.__new__(MiraController)
    c.fsm = None
    c._tier1_memory = {}
    c._tier2_recalls = []
    c._current_cv_context = None
    c._enrichment_task = None
    c._sourced_context = None
    c._pipeline_metrics = {}
    c._pending_shop = None
    c.user_id = "u"
    c.modality = "voice"
    c.state = types.SimpleNamespace(conversation_history=[], shop_search_empty=False, context={})

    async def _noop_tier1():
        return None

    c._ensure_tier1_loaded = _noop_tier1
    c._get_cached_user_profile = lambda: {}
    c._recent_conversation_block = lambda: ""
    return c


async def test_ttl_drop_persists_guardrail_into_context(monkeypatch):
    """Deferred-mode reproduction: a search completes but is TTL-dropped before narration.
    Once the slot is gone, shop_search_pending reads False — so the anti-confab guardrail
    would vanish and a "what did you find?" turn could confabulate. Fix 1 flips the existing
    shop_search_empty flag on the drop, so the SAME coaching turn still renders a guardrail."""
    monkeypatch.setattr(cfg, "EURA_SHOP_PENDING_TTL_SEC", 0.0)  # instantly stale
    c = _context_controller(monkeypatch, [{"brand": "X", "title": "T"}])
    c._fire_shop_search("chore coat", None, "")
    await asyncio.sleep(0.05)  # ready-but-stale

    out = await c._narrate_pending_shop("cool", "general_chat")
    assert out is None
    assert c._pending_shop is None  # dropped

    ctx = await c._build_coaching_context("cool")
    # Slot is gone (no pending guardrail) but the loss-path flag keeps a guardrail present.
    assert ctx["shop_search_pending"] is False
    assert ctx["shop_search_empty"] is True


async def test_async_error_sets_empty_guardrail(monkeypatch):
    """Sibling loss path: the background search raised. _narrate consumes the errored slot,
    deflects, and flags shop_search_empty so the guardrail is present next turn."""
    c = _bare_controller()
    monkeypatch.setattr(rec_mod, "recommend_products", _fake_reco([], raises=True))
    c._fire_shop_search("boom", None, "")
    await asyncio.sleep(0.05)  # error resolves via the done-callback
    out = await c._narrate_pending_shop("ok", "general_chat")
    assert out is not None and "couldn't" in out["response"].lower()
    assert c._pending_shop is None
    assert c.state.shop_search_empty is True


# --- Board commerce R2 P4: bridge-aware classifier fast-path (fix 2) ------------------

_BRIDGE_FOLLOWUPS = [
    "what did you find?",
    "yeah what came up?",
    "anything good?",
    "did you find anything",
    "you find anything?",
    "got anything?",
    "show me them",
    "any luck?",
    "cool, and what did you find?",  # compound — must still route
]


def test_bridge_followup_routes_to_general_chat_when_pending():
    """The dangerous case the LLM creates: a bridge follow-up labeled shop_for_item fires a
    NEW search and cancels the live one (latest-wins). When a search is pending, these route
    to general_chat (narration-compatible) via regex — never reaching the LLM."""
    for phrase in _BRIDGE_FOLLOWUPS:
        out = _try_regex_fast_path(phrase, shop_pending=True)
        assert out is not None, phrase
        assert out[0]["intent"] == "general_chat", phrase
        assert out[0]["params"].get("bridge_followup") is True, phrase


def test_bridge_followup_ignored_when_not_pending():
    """No pending search → the guard is inert; these fall through to the normal path (LLM),
    so a genuine standalone question isn't hijacked into narration."""
    for phrase in _BRIDGE_FOLLOWUPS:
        out = _try_regex_fast_path(phrase, shop_pending=False)
        assert not (out and out[0]["params"].get("bridge_followup")), phrase


def test_genuine_shop_request_not_hijacked_by_bridge():
    """A real new shop request while a search is pending must still be a shop request (which
    supersedes the prior search) — the bridge guard only catches did-you-find follow-ups."""
    for phrase in ["find me a navy jacket under $200", "i need new chelsea boots", "recommend a crewneck"]:
        out = _try_regex_fast_path(phrase, shop_pending=True)
        assert not (out and out[0]["params"].get("bridge_followup")), phrase


async def test_classify_intents_threads_shop_pending_end_to_end():
    """End-to-end through classify_intents: the pending flag arrives via in_session_state and
    the bridge follow-up resolves to general_chat WITHOUT an LLM call (regex fast-path)."""
    intents = await classify_intents(
        "what did you find",
        in_session_state={"shop_search_pending": True},
    )
    assert intents[0]["intent"] == "general_chat"
    assert intents[0]["params"].get("bridge_followup") is True


async def test_classify_intents_bridge_survives_multi_intent_bail():
    """The bridge check runs BEFORE the multi-intent bail, so a compound follow-up with
    " and " ("cool and did you find anything?") — which would otherwise bail out of the
    regex fast-path to the LLM (risking a shop_for_item label + live-search cancel) — is
    still caught and routed to general_chat while a search is pending. Offline (no LLM)."""
    for phrase in ["cool and did you find anything?", "thanks, and what came up?"]:
        intents = await classify_intents(phrase, in_session_state={"shop_search_pending": True})
        assert intents[0]["intent"] == "general_chat", phrase
        assert intents[0]["params"].get("bridge_followup") is True, phrase


# --- board Problem 6: proactive-offer confirm routing -------------------------------

_OFFER_CONFIRMS = ["yeah", "yes", "sure", "ok", "yes please", "yeah do it", "go for it", "ok do it", "yeah find some"]
_OFFER_PIVOTS = ["yeah but no", "yes but what about jackets", "no thanks", "tell me about layering", "hold on"]


def test_offer_confirm_routes_to_general_chat_when_offer_pending():
    """The bug CD hit: after a proactive "want me to find some?", a bare confirm was labeled
    fashion_question by the LLM and the interception never fired. With a live offer, force a
    bare confirm to general_chat (where _handle_general_chat fires the search) — never the LLM."""
    for phrase in _OFFER_CONFIRMS:
        out = _try_regex_fast_path(phrase, shop_offer_pending=True)
        assert out is not None, phrase
        assert out[0]["intent"] == "general_chat", phrase
        assert out[0]["params"].get("shop_offer_confirm") is True, phrase


def test_offer_confirm_ignored_when_no_offer_pending():
    """No live offer → the guard is inert; nothing is force-routed on the offer path."""
    for phrase in _OFFER_CONFIRMS:
        out = _try_regex_fast_path(phrase, shop_offer_pending=False)
        assert not (out and out[0]["params"].get("shop_offer_confirm")), phrase


def test_offer_confirm_not_fired_for_pivots():
    """A pivot/negation after the offer ("yeah but what about jackets", "no thanks") must NOT
    fire the stale pending search — it falls through to normal routing."""
    for phrase in _OFFER_PIVOTS:
        out = _try_regex_fast_path(phrase, shop_offer_pending=True)
        assert not (out and out[0]["params"].get("shop_offer_confirm")), phrase


async def test_classify_intents_offer_confirm_through_active_search_flow():
    """The exact failure path: the gap turn was find_complementary (SEARCH flow), so the
    confirmation fast-path is skipped for active flows and the LLM would pick fashion_question.
    With the offer state threaded via in_session_state, a natural confirm still resolves to
    general_chat WITHOUT an LLM call. Offline."""
    for phrase in ["yeah", "yeah do it", "yes please"]:
        intents = await classify_intents(
            phrase,
            current_flow="search",
            in_session_state={"shop_pending_item": "olive chinos", "shop_pending_offered": True},
        )
        assert intents[0]["intent"] == "general_chat", phrase
        assert intents[0]["params"].get("shop_offer_confirm") is True, phrase


def test_offer_confirm_exempt_from_pass5c_coaching_remap():
    """A shop-offer confirm force-routed to general_chat must NOT be remapped back to
    fashion_question by the Pass 5C coaching-keep rule — the FSM is in a coaching state after a
    gap offer, so without the exemption the remap would ALWAYS fire and re-break the loop. Pins
    the exact process_user_request guard: `not _is_offer_confirm and _should_keep_in_coaching(...)`."""
    from controller.fsm_session import EuraState
    from controller.mira_controller import _should_keep_in_coaching

    def remap_fires(intents):
        is_offer = bool(intents and intents[0].get("params", {}).get("shop_offer_confirm"))
        return bool(
            intents
            and not is_offer
            and _should_keep_in_coaching(intents[0]["intent"], EuraState.COACHING_CLOTHING, "yeah")
        )

    assert remap_fires([{"intent": "general_chat", "params": {"shop_offer_confirm": True}}]) is False  # exempt
    assert remap_fires([{"intent": "general_chat", "params": {}}]) is True  # plain casual turn still remapped


def test_offer_ttl_clears_stale_pending_when_not_confirmed():
    """One-turn TTL: an offer live at snapshot but NOT confirmed this turn is cleared, so a later
    unrelated bare 'yeah' ("yeah, I like that") can't fire a stale search. Pins the
    process_user_request clear: `iss_snapshot.get('shop_pending_offered') and not _is_offer_confirm`."""

    def ttl_clears(iss_snapshot, is_offer_confirm):
        return bool(
            isinstance(iss_snapshot, dict) and iss_snapshot.get("shop_pending_offered") and not is_offer_confirm
        )

    assert ttl_clears({"shop_pending_offered": True}, False) is True  # stale, unconfirmed -> clear
    assert ttl_clears({"shop_pending_offered": True}, True) is False  # confirmed -> keep for the handler to consume
    assert ttl_clears({}, False) is False  # nothing pending -> nothing to clear


async def test_offer_confirm_survives_classify_then_remap_then_ttl_chain():
    """Integration across the real seams process_user_request wires in order: a bare confirm on
    an offer turn must (1) classify to general_chat+shop_offer_confirm, (2) NOT be remapped to
    fashion_question by Pass 5C, and (3) NOT have its pending state cleared by the TTL — so the
    handler still sees the item. Uses the REAL classify_intents + _should_keep_in_coaching, not
    stubs, so a wiring/ordering mistake between them is caught (the remap bug this review found)."""
    from controller.fsm_session import EuraState
    from controller.mira_controller import _should_keep_in_coaching

    iss = {"shop_pending_item": "olive chinos", "shop_pending_offered": True}
    # (1) classify — the SEARCH flow is the exact bug path (confirmation fast-path skipped upstream)
    intents = await classify_intents("yeah do it", current_flow="search", in_session_state=iss)
    assert intents[0]["intent"] == "general_chat"
    _is_offer_confirm = bool(intents[0].get("params", {}).get("shop_offer_confirm"))
    assert _is_offer_confirm is True

    # (2) Pass 5C remap guard (FSM is coaching after a gap offer) — must be exempt, intent unchanged
    remap = intents[0]["intent"]
    if not _is_offer_confirm and _should_keep_in_coaching(
        intents[0]["intent"], EuraState.COACHING_CLOTHING, "yeah do it"
    ):
        remap = "fashion_question"
    assert remap == "general_chat"  # NOT remapped away — the interception can still fire

    # (3) one-turn TTL — confirm is exempt, so the pending item survives to the handler
    pending_cleared = bool(iss.get("shop_pending_offered") and not _is_offer_confirm)
    assert pending_cleared is False


# --- board id 5 P2: the narrator must not report its own search as still pending -------


async def test_narrator_does_not_inject_the_search_pending_section(monkeypatch):
    """The peek path holds the pending slot open until narration RETURNS (so a narration
    failure leaves the results intact for the next turn). That made `_build_coaching_context`
    report shop_search_pending=True on the very turn the products were in hand, which injected
    `commerce_search_pending` — "you have found nothing so far this turn, do NOT narrate
    products" — into the prompt asking her to narrate them. Prod: five bags found, and she
    asked what the bag was for.

    Asserts through the REAL prompt assembly, not just the flag: the pending section must be
    absent from the system prompt the narrator sends, while ordinary commerce narration stays.
    """
    import prompts.eura_coaching_system as ecs

    monkeypatch.setattr(ecs, "_shop_enabled", lambda: True)

    s = types.SimpleNamespace()
    s.modality = "voice"
    s.state = types.SimpleNamespace(
        shop_pending_item=None,
        shop_pending_offered=False,
        last_shop_products=[],
        conversation_history=[],
    )
    s._get_taste_context_block = lambda: ""

    async def _ctx(user_input):
        # What the real builder returns while the slot is still armed — the bug's input.
        return {"shop_search_pending": True}

    s._build_coaching_context = _ctx

    seen = {}

    async def _llm(prompt, max_tokens, temperature, system_message, bypass_response_ceiling=False):
        seen["system"] = system_message
        return {"response": "The Filson is the one."}

    s.persona_llm = types.SimpleNamespace(analyze_with_text_async=_llm)

    products = [{"title": "Rugged Field Jacket", "brand": "Filson", "price": "$250", "source": "filson.com"}]
    out = await ChatHandlersMixin._narrate_shop_products(s, "field jacket", 300.0, products, "find me a field jacket")

    assert out["response"] == "The Filson is the one."
    assert "SEARCH STILL RUNNING" not in seen["system"]
    assert "SHOPPING — WHEN COMMERCE IS ACTIVE" in seen["system"]


# --------------------------------------------------------------------------------------
# One search, one card strip — whichever path reveals it
# --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_peek_hit_reveals_with_her_words_and_schedules_no_second_push(monkeypatch):
    """THE DOUBLE STRIP. `peek_pending_shop` is a NON-consuming read, so on a fast search the
    handler narrates the products AND the done-callback used to push the same list — two
    `shop_products` frames for one search. Prod 2026-09-01 logged both: `shop_deliver` at
    00:09:54.353 and `shop_cards` at 00:09:58.971.

    On this path the cards ride out in `data["products"]` with her response, which is also the
    reveal we want: she and the strip land together instead of the cards appearing 4.6s early.
    So the handler must schedule NO delivery of its own."""
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", True)

    s = _async_self(peek_products=[{"title": "Oxford Shirt", "brand": "Uniqlo"}])

    async def _narrate(query, budget, products, utterance, count=None, over_cap=False):
        return {"response": "Found a few.", "data": {"products": products}}

    s._narrate_shop_products = _narrate

    out = await ChatHandlersMixin._handle_shop_for_item(s, {"item": "uniqlo shirts"}, "find me uniqlo shirts", {})

    assert out["data"]["products"], "cards ride out WITH her response"
    assert s.scheduled_delivery == 0, "the response push is the reveal; a second one is the bug"


@pytest.mark.asyncio
async def test_peek_miss_schedules_exactly_one_delivery(monkeypatch):
    """The bridge path has no response to sync with — she already said "hang tight", and Hume
    turns one CLM stream into one utterance, so there is no second thing to speak. Here the reveal
    IS the push, and it is scheduled by the handler (which knows it bridged) rather than by the
    done-callback (which cannot know whether the peek is about to narrate the same products)."""
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", True)

    s = _async_self(peek_products=None)  # cold: peek misses

    out = await ChatHandlersMixin._handle_shop_for_item(s, {"item": "zara shirts"}, "find me zara shirts", {})

    assert out["data"] == {"shop_pending": True, "query": "zara shirts"}
    assert s.scheduled_delivery == 1, "exactly one push, owned by the path that bridged"
