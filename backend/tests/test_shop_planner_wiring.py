"""The search planner inside the shop handler and the search it fires — fully offline.

Covers: the plan replaces the rules query, extra queries fan out and interleave, a None plan leaves
the rules query untouched, the held-read path never plans, a noun-less ask is planned instead of
deflected, a clarify plan supplies the deflect question, and voice/text planner timeouts.

Run:  cd backend && pytest tests/test_shop_planner_wiring.py -q
"""

from __future__ import annotations

import asyncio
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.mart.recommend as rec_mod
import utils.config as cfg
from controller.handlers.chat_handlers import ChatHandlersMixin
from controller.mira_controller import MiraController
from services.mart.query_planner import PlannedQuery, ShopPlan


def _self(plan, modality="voice"):
    s = types.SimpleNamespace()
    s.user_id = "u"
    s.modality = modality
    s.db = types.SimpleNamespace(get_taste_identity=lambda uid: {"synthesized_anchor": "clean"})
    s.state = types.SimpleNamespace(conversation_history=[], shop_budget_max=300.0)
    s._tier1_memory = {}
    s.fired = {}

    def _fire(q, b, t, d=None, narrate_count=None, over_cap=False, gender="men", **kw):
        s.fired.update(query=q, budget=b, **kw)

    s._fire_shop_search = _fire
    s.plan_calls = []

    async def _plan(user_input, current_query, started):
        s.plan_calls.append((user_input, current_query))
        return plan

    s._plan_shop_search = _plan

    async def _noop():
        return None

    s._ensure_tier1_loaded = _noop

    async def _peek(timeout):
        return None

    s.peek_pending_shop = _peek
    s._drop_pending_shop = lambda: None
    s._query_from_held_read = lambda: ""
    s._schedule_shop_delivery = lambda: None
    s._schedule_shop_link_patch = lambda q: None

    async def _resolved(pending, deadline):
        return True

    s.await_shop_resolution = _resolved
    return s


@pytest.fixture
def async_on(monkeypatch):
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", True)


def _plan(*queries, **kw):
    return ShopPlan(action="search", queries=tuple(PlannedQuery(q, c) for q, c in queries), **kw)


@pytest.mark.asyncio
async def test_the_plan_replaces_the_rules_query(async_on):
    s = _self(_plan(("insulated ski jacket", "jacket"), category_changed=True, interpretation="Aspen ski trip"))
    await ChatHandlersMixin._handle_shop_for_item(
        s, {}, "Heading to Aspen for a ski trip, what jacket should I get? Budget's 300", {}
    )
    assert s.fired["query"] == "insulated ski jacket"
    assert "extra_queries" not in s.fired
    assert s.state.shop_plan_interpretation == "Aspen ski trip"
    assert s.state.last_shop_queries == ["insulated ski jacket"]


@pytest.mark.asyncio
async def test_a_multi_item_plan_fires_extra_queries(async_on):
    s = _self(_plan(("linen camp collar shirt", "shirt"), ("linen shorts", "shorts")))
    await ChatHandlersMixin._handle_shop_for_item(s, {}, "Find me a shirt and shorts for Cancun, 100 total", {})
    assert s.fired["query"] == "linen camp collar shirt"
    assert s.fired["extra_queries"] == ["linen shorts"]
    assert s.state.shop_pending_item is None, "the planner covered the second item"


@pytest.mark.asyncio
async def test_no_plan_keeps_the_rules_query(async_on):
    s = _self(None)
    await ChatHandlersMixin._handle_shop_for_item(s, {"item": "field jacket"}, "find me a field jacket", {})
    assert s.fired["query"] == "field jacket"


@pytest.mark.asyncio
async def test_a_noun_less_ask_is_planned_instead_of_deflected(async_on):
    s = _self(_plan(("linen blend sport coat", "blazer")))
    out = await ChatHandlersMixin._handle_shop_for_item(
        s, {}, "I have a wedding in Napa in October, find me something to wear under $250", {}
    )
    assert s.fired["query"] == "linen blend sport coat"
    assert "Name the piece" not in (out.get("response") or "")


@pytest.mark.asyncio
async def test_a_clarify_plan_supplies_the_deflect_question(async_on):
    s = _self(ShopPlan(action="clarify", clarify_question="Is this for work or the weekend?"))
    out = await ChatHandlersMixin._handle_shop_for_item(s, {}, "find me something", {})
    assert out["response"] == "Is this for work or the weekend?"
    assert not s.fired


@pytest.mark.asyncio
async def test_the_held_read_path_never_plans(async_on):
    s = _self(_plan(("something else entirely", "")))
    s._query_from_held_read = lambda: "olive chore coat"
    await ChatHandlersMixin._handle_shop_for_item(s, {}, "find me something like this", {})
    assert s.plan_calls == []
    assert s.fired["query"] == "olive chore coat"


@pytest.mark.asyncio
async def test_kids_audience_reaches_the_search(async_on):
    s = _self(_plan(("boys rain jacket", "jacket"), audience="kids"))
    await ChatHandlersMixin._handle_shop_for_item(s, {}, "find me a jacket for my 6 year old son", {})
    assert s.fired["audience"] == "kids"


@pytest.mark.asyncio
@pytest.mark.parametrize("modality,expected", [("voice", 1.3), ("text", 2.0)])
async def test_planner_timeout_by_modality(monkeypatch, modality, expected):
    from services.mart import query_planner

    seen = {}

    async def _capture(utterance, *, timeout, **ctx):
        seen["timeout"] = timeout
        seen["ctx"] = ctx
        return None

    monkeypatch.setattr(query_planner, "plan_shop_search", _capture)
    s = types.SimpleNamespace(
        modality=modality,
        user_id="u",
        db=types.SimpleNamespace(get_taste_identity=lambda uid: {"synthesized_anchor": "clean"}),
        state=types.SimpleNamespace(conversation_history=[], context={"weather": "cold", "calendar_season": "fall"}),
        _tier1_memory={"known_facts": {"clothing_gender": "men", "location": "denver", "age": 25}},
    )

    async def _noop():
        return None

    s._ensure_tier1_loaded = _noop
    import time as _t

    await ChatHandlersMixin._plan_shop_search(s, "find me hiking stuff", "hiking stuff", _t.monotonic())
    assert seen["timeout"] == pytest.approx(expected)
    assert seen["ctx"]["location"] == "denver" and seen["ctx"]["season"] == "fall"
    assert "brand" not in " ".join(seen["ctx"]).lower()


@pytest.mark.asyncio
async def test_extra_queries_run_together_and_interleave(monkeypatch):
    calls = []

    async def reco(query, **kw):
        calls.append((query, kw.get("audience")))
        await asyncio.sleep(0.01)
        return [{"brand": "B", "title": f"{query} {i}", "product_url": f"https://x/{query}/{i}"} for i in range(3)]

    monkeypatch.setattr(rec_mod, "recommend_products", reco)
    c = MiraController.__new__(MiraController)
    c._pending_shop = None
    c.user_id = "u"
    c.modality = "voice"
    c._pending_bg_tasks = []
    c.state = types.SimpleNamespace(shop_search_empty=False, conversation_history=[])
    c._fire_shop_search("linen shirt", 100.0, "", extra_queries=["linen shorts"])
    products = await c.await_pending_shop(timeout=5)
    assert {q for q, _ in calls} == {"linen shirt", "linen shorts"}
    titles = [p["title"] for p in products]
    assert titles[:2] == ["linen shirt 0", "linen shorts 0"], "round-robin, primary first"
    assert len(products) == 6


@pytest.mark.asyncio
async def test_a_plain_ask_never_calls_the_planner(monkeypatch):
    from services.mart import query_planner

    async def _boom(*a, **k):
        raise AssertionError("the planner must not run on a plain ask")

    monkeypatch.setattr(query_planner, "plan_shop_search", _boom)
    s = types.SimpleNamespace(modality="voice", user_id="u", state=types.SimpleNamespace(conversation_history=[]))
    import time as _t

    out = await ChatHandlersMixin._plan_shop_search(s, "Find me a Patagonia fleece", "patagonia fleece", _t.monotonic())
    assert out is None


@pytest.mark.asyncio
async def test_a_hung_extra_query_does_not_cancel_the_primary(monkeypatch):
    """Pre-PR review: wait_for wrapped the whole gather, so one hung extra lost the primary too."""

    async def reco(query, **kw):
        if query == "hangs":
            await asyncio.sleep(5)
        return [{"brand": "B", "title": query, "product_url": f"https://x/{query}"}]

    monkeypatch.setattr(rec_mod, "recommend_products", reco)
    monkeypatch.setattr(cfg, "EURA_SHOP_SEARCH_TIMEOUT", 0.2)
    c = MiraController.__new__(MiraController)
    c._pending_shop = None
    c.user_id = "u"
    c.modality = "voice"
    c._pending_bg_tasks = []
    c.state = types.SimpleNamespace(shop_search_empty=False, conversation_history=[])
    c._fire_shop_search("linen shirt", 100.0, "", extra_queries=["hangs"])
    products = await c.await_pending_shop(timeout=3)
    assert [p["title"] for p in products] == ["linen shirt"]


def test_the_stand_in_label_needs_every_card_stamped():
    from controller.handlers.chat_handlers import _closest_brand

    mixed = [{"brand": "Zara", "title": "Zara trouser"}, {"brand": "Muji", "closest_to_brand": "Zara"}]
    assert _closest_brand(mixed) is None
    assert _closest_brand([{"brand": "Muji", "closest_to_brand": "Zara"}]) == "Zara"
