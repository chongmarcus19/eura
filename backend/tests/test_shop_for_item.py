"""Unit tests for the conversational shop path (shop_for_item).

Covers, fully offline (no SerpAPI, no LLM, no DB):
  - the utterance parsers (_parse_shop_budget / _clean_shop_query)
  - recommend_products card mapping + engine filtering via an injected fake search
  - build_loop.grade_shop signals
  - the _handle_shop_for_item handler (stubbed self + monkeypatched search/prompt)
  - the regex fast-path routing for shop phrasings

Run:  cd backend && pytest tests/test_shop_for_item.py -q
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

import services.mart.recommend as rec_mod
import utils.config as cfg
from controller import eura_persona
from controller.handlers import chat_handlers
from controller.handlers.chat_handlers import (
    ChatHandlersMixin,
    _clean_shop_query,
    _parse_shop_budget,
)
from controller.intent_classifier import _try_regex_fast_path
from eura_mcp import build_loop

# --- utterance parsers ----------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        # pre-positioned cue + plain price (regression guards)
        ("find me a navy field jacket under $300", 300.0),
        ("chelsea boots below 250", 250.0),
        ("a crewneck for around $120", 120.0),
        ("i want a 200 dollar watch", 200.0),
        ("max 150", 150.0),
        ("recommend me jeans", None),
        ("where can i get loafers", None),
        # board #4 Fix A ranges — board #12 gates them on a money signal (so a bare range
        # with no money word no longer counts as a budget).
        ("100 to 150 max", 150.0),  # money: "max"
        ("$100-150", 150.0),  # money: "$"
        ("100 to 200 dollars", 200.0),  # money: "dollars"
        ("spend like 100 to 150", 150.0),  # money: "spend"
        ("I can do 100 to 150", 150.0),  # money: "can do" cue -> range upper bound, not pre-cue 100
        ("I spent 300 to 400 on my last jacket", 400.0),  # money: "spent"
        # board #12 — bare ranges WITHOUT a money signal are no longer a budget
        ("like 100 to 150", None),
        ("between 100 and 150", None),
        ("it's gonna be 90 to 100 degrees today", None),
        ("there will be like 100 to 150 people at the wedding", None),
        ("I can probably do 100 to 150", None),  # "probably" breaks "can do" adjacency (documented outlier)
        # board #4 Fix A — post-positioned cues (not gated — carry their own cue)
        ("150 max", 150.0),
        ("150 tops", 150.0),
        ("150 ceiling", 150.0),
        # board #4 Q1 — natural voice cues ("up to" already worked; "can do"/"spend" new)
        ("I can do 200", 200.0),
        ("I'd spend 200", 200.0),
        ("I'd go up to 200", 200.0),
        # board #4 — size-range floor: implausibly-low range is sizing, not budget
        ("I'm a 10 to 12 in most brands, find me a chore coat", None),
        ("yeah could you find me some options?", None),
    ],
)
def test_parse_shop_budget(text, expected):
    assert _parse_shop_budget(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("find me a navy field jacket under $300", "navy field jacket"),
        ("recommend me a crewneck", "crewneck"),
        ("where can i get chelsea boots", "chelsea boots"),
        ("i'm looking for a waxed cotton jacket around $250", "waxed cotton jacket"),
    ],
)
def test_clean_shop_query(text, expected):
    assert _clean_shop_query(text) == expected


# --- recommend_products: card mapping + engine filtering (fake search) -----------


def _raw(pid, title, brand, price, source, currency="USD"):
    return {
        "product_id": pid,
        "title": title,
        "brand": brand,
        "price": price,
        "currency": currency,
        "image_url": f"https://img/{pid}.jpg",
        "product_url": f"https://shop/{pid}",
        "source": source,
    }


async def test_recommend_products_maps_cards_and_filters(monkeypatch):
    """Vouched men's search drops the women's item and the over-budget item, and
    returns trimmed card dicts (title/brand/price/source/image_url/product_url)."""

    def fake_search(query, brands, max_results, start, max_price=None):
        # gender is constructed at the source — the men-first query is prepended.
        assert query.startswith("mens "), query
        return [
            _raw("1", "Mens Wax London Field Jacket Navy", "Wax London", "$295", "waxlondon.com"),
            _raw("2", "Womens Cropped Jacket", "Gen", "$80", "temu.com"),
            _raw("3", "Mens Cotton Field Jacket Olive", "Uniqlo", "$60", "uniqlo.com"),
            _raw("4", "Mens Barbour Field Jacket", "Barbour", "$450", "barbour.com"),
            _raw("5", "Mens Field Jacket Charcoal", "Taylor Stitch", "$240", "taylorstitch.com"),
        ]

    monkeypatch.setattr(rec_mod, "_search_fn", fake_search)
    out = await rec_mod.recommend_products(
        "field jacket", taste_identity="rugged heritage", gender="men", budget_max=300, top_n=5
    )
    titles = " ".join(c["title"] for c in out)
    assert "Womens" not in titles  # gender filter
    assert all(c["brand"] != "Barbour" for c in out)  # over-$300 dropped
    assert out and all({"title", "brand", "price", "source", "image_url", "product_url"} <= set(c) for c in out)


async def test_recommend_products_drops_disliked_attribute(monkeypatch):
    """Fix D integration: dislikes flow through recommend_products and a matching title
    is dropped (the async test only asserts threading; _matches_dislike is isolated)."""

    def fake_search(query, brands, max_results, start, max_price=None):
        return [
            _raw("1", "Mens Western Rancher Boot", "Generic", "$120", "shop.com"),
            _raw("2", "Mens Chelsea Boot Brown", "Thursday", "$140", "shop.com"),
        ]

    monkeypatch.setattr(rec_mod, "_search_fn", fake_search)
    out = await rec_mod.recommend_products("boots", gender="men", dislikes=["western"], top_n=5)
    titles = " ".join(c["title"].lower() for c in out)
    assert "western" not in titles  # disliked attribute dropped
    assert any("chelsea" in c["title"].lower() for c in out)  # non-matching kept


async def test_recommend_products_ranks_graph_brand_first(monkeypatch):
    """Fix B integration: an in-graph brand (Nike) sorts above an off-graph one through
    recommend_products. Uses 'boots' (a thin cell -> open-web, no brand-gate enforcement)
    so both survivors reach the partition."""

    def fake_search(query, brands, max_results, start, max_price=None):
        return [
            _raw("1", "Mens Generic Trail Boot", "Nobody", "$90", "shop.com"),  # off-graph (input first)
            _raw("2", "Mens Nike Manoa Boot", "Nike", "$80", "footlocker.com"),  # in-graph
        ]

    monkeypatch.setattr(rec_mod, "_search_fn", fake_search)
    out = await rec_mod.recommend_products("boots", gender="men", top_n=5)
    assert len(out) == 2  # nothing dropped (no budget, no dislikes)
    assert "nike" in (out[0]["brand"] or "").lower()  # graph brand promoted to #1


# --- build_loop.grade_shop ------------------------------------------------------


def test_grade_shop_signals():
    prods = [
        {"price": "$100", "image_url": "i", "product_url": "u", "brand": "A"},
        {"price": "$450", "image_url": "i", "product_url": "u", "brand": "B"},
    ]
    g = build_loop.grade_shop(prods, budget_max=300)
    assert g["count"] == 2
    assert g["all_have_image"] is True and g["all_have_url"] is True
    assert g["all_in_budget"] is False  # $450 over
    assert g["brands"] == ["A", "B"]


def test_grade_shop_no_budget_and_empty():
    assert build_loop.grade_shop([], None) == {
        "count": 0,
        "all_have_image": False,
        "all_have_url": False,
        "all_in_budget": None,
        "brands": [],
    }
    # unparseable price is NOT counted as over-budget
    g = build_loop.grade_shop([{"price": "", "image_url": "i", "product_url": "u"}], budget_max=100)
    assert g["all_in_budget"] is True


def test_grade_shop_missing_url_flags():
    g = build_loop.grade_shop([{"price": "$10", "image_url": "i", "product_url": ""}])
    assert g["all_have_url"] is False and g["all_have_image"] is True


# --- _handle_shop_for_item handler ----------------------------------------------


def _fake_self():
    """Minimal stand-in for the MiraController mixin self the handler reaches into."""
    s = types.SimpleNamespace()
    s.user_id = "test_user"
    s.modality = "voice"
    s.db = types.SimpleNamespace(
        get_taste_identity=lambda uid: {"synthesized_anchor": "rugged heritage", "confidence": 0.7}
    )

    async def _narrate(prompt, max_tokens, temperature, system_message):
        return {"response": "I'd point you at the Filson."}

    s.persona_llm = types.SimpleNamespace(analyze_with_text_async=_narrate)

    async def _bcc(user_input):
        return ""

    s._build_coaching_context = _bcc
    s._get_taste_context_block = lambda: ""
    # Bind the real shared narration helper (sync path delegates to it) onto the stub,
    # so it runs against the stubbed persona_llm / coaching-context above.
    s._narrate_shop_products = ChatHandlersMixin._narrate_shop_products.__get__(s)
    # Session-scoped state the handler reads/writes (board #4 Fix B carryover).
    s.state = types.SimpleNamespace(shop_budget_max=None, conversation_history=[])
    return s


def _patch_common(monkeypatch, reco):
    monkeypatch.setattr(rec_mod, "recommend_products", reco)
    monkeypatch.setattr(eura_persona, "get_system_prompt", lambda *a, **k: "SYS")
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)  # gate ON for the post-gate behavior tests
    # These tests exercise the SYNCHRONOUS narration path (products in data this turn).
    # Pin EURA_SHOP_ASYNC off; the async bridge/background path is covered in test_shop_async.py.
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", False)


async def test_handler_happy_path(monkeypatch):
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        captured["kw"] = kw
        return [
            {
                "title": "Filson Dry Wax Field Jacket",
                "brand": "Filson",
                "price": "$209",
                "source": "filson.com",
                "image_url": "i",
                "product_url": "u",
            }
        ]

    _patch_common(monkeypatch, reco)
    me = _fake_self()
    me.state.shop_budget_max = 300.0  # board #8: upstream owns the parse; seed the session budget
    out = await ChatHandlersMixin._handle_shop_for_item(
        me, {"item": "field jacket"}, "find me a field jacket under $300", {}
    )
    assert out["data"]["products"][0]["brand"] == "Filson"
    assert out["data"]["query"] == "field jacket"
    assert out["data"]["budget_max"] == 300.0
    assert out["response"]
    # taste_identity (synthesized_anchor) + men + budget threaded into the search
    assert captured["kw"]["taste_identity"] == "rugged heritage"
    assert captured["kw"]["gender"] == "men"
    assert captured["kw"]["budget_max"] == 300.0


async def test_handler_empty_query_asks(monkeypatch):
    async def reco(query, **kw):
        raise AssertionError("search should not run on an empty query")

    _patch_common(monkeypatch, reco)
    # No item param and an utterance that cleans to empty.
    out = await ChatHandlersMixin._handle_shop_for_item(_fake_self(), {}, "find me", {})
    assert out["data"] is None
    assert "hunting for" in out["response"].lower()


async def test_handler_no_products(monkeypatch):
    async def reco(query, **kw):
        return []

    _patch_common(monkeypatch, reco)
    out = await ChatHandlersMixin._handle_shop_for_item(
        _fake_self(), {"item": "field jacket"}, "find a field jacket", {}
    )
    assert out["data"] is None
    assert "nothing clean" in out["response"].lower()


async def test_handler_search_error_is_graceful(monkeypatch):
    async def reco(query, **kw):
        raise RuntimeError("serpapi down")

    _patch_common(monkeypatch, reco)
    out = await ChatHandlersMixin._handle_shop_for_item(
        _fake_self(), {"item": "field jacket"}, "find a field jacket", {}
    )
    assert out["data"] is None
    assert "couldn't pull" in out["response"].lower()


async def test_handler_taste_identity_load_failure_is_nonfatal(monkeypatch):
    """A DB blow-up on taste load must not crash the turn — it degrades to no taste."""
    captured = {}

    async def reco(query, **kw):
        captured["kw"] = kw
        return [{"title": "X", "brand": "B", "price": "$10", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    self = _fake_self()

    def _boom(uid):
        raise RuntimeError("db down")

    self.db = types.SimpleNamespace(get_taste_identity=_boom)
    out = await ChatHandlersMixin._handle_shop_for_item(self, {"item": "jacket"}, "find a jacket", {})
    assert out["data"]["products"]  # still returned
    assert captured["kw"]["taste_identity"] == ""  # degraded to empty taste


async def test_handler_gated_off_deflects_without_search(monkeypatch):
    """EURA_SHOP_ENABLED off → deflect, and NEVER call the live search (no SerpAPI)."""
    called = {"reco": False}

    async def reco(query, **kw):
        called["reco"] = True
        return [{"title": "x", "brand": "B", "price": "$1", "source": "s", "image_url": "i", "product_url": "u"}]

    monkeypatch.setattr(rec_mod, "recommend_products", reco)
    monkeypatch.setattr(eura_persona, "get_system_prompt", lambda *a, **k: "SYS")
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", False)  # gate OFF
    out = await ChatHandlersMixin._handle_shop_for_item(
        _fake_self(), {"item": "field jacket"}, "find me a field jacket under $300", {}
    )
    assert out["data"] is None
    assert called["reco"] is False  # search never ran
    assert "products" in out["response"].lower() or "shop" in out["response"].lower()


# --- intent routing (regex fast-path) -------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "find me a navy field jacket under $300",
        "where can i get good chelsea boots",
        "look for a waxed cotton jacket",
        "shop for some loafers",
        # board #31: explicit search verbs added to the keep-list
        "pull up some chelsea boots",
        "show me options for boots",
    ],
)
def test_regex_routes_shop(text):
    r = _try_regex_fast_path(text)
    assert r and r[0]["intent"] == "shop_for_item"


@pytest.mark.parametrize(
    "text,not_intent",
    [
        ("what goes with my black jeans", "shop_for_item"),  # 26.3: fashion_question, not shop
        ("what colors go with navy", "shop_for_item"),  # advice -> LLM
        ("get me hyped for tonight", "shop_for_item"),  # no garment -> LLM
        ("i need help", "shop_for_item"),  # no garment -> LLM
        # board #31 recommend-then-ask: desire/interest must NOT auto-search. These were
        # shop_for_item before #31; now they fall through to the LLM -> suggest_improvements.
        ("recommend me a crewneck", "shop_for_item"),
        ("i need new selvedge jeans", "shop_for_item"),
        ("i kinda want some different pants", "shop_for_item"),
        ("i need a good overshirt", "shop_for_item"),
        # board #31: "pull up" requires a product determiner — the possessive-action
        # reading is a physical act, not a search, and must not fire SerpAPI.
        ("pull up my pants", "shop_for_item"),
        ("pull up your jeans", "shop_for_item"),
    ],
)
def test_regex_does_not_overmatch_shop(text, not_intent):
    r = _try_regex_fast_path(text)
    got = r[0]["intent"] if r else None
    assert got != not_intent


# --- board #25 Fix A / #34: profile budget enforced on a budget-LESS query ----------


def test_coerce_budget():
    from controller.handlers.chat_handlers import _coerce_budget

    assert _coerce_budget(150) == 150.0
    assert _coerce_budget("$150") == 150.0
    assert _coerce_budget("$50-150") is None  # a range is not a clean ceiling -> open
    assert _coerce_budget(0) is None
    assert _coerce_budget(None) is None
    assert _coerce_budget(True) is None  # bool is not a budget


def _self_with_profile_budget(budget):
    s = _fake_self()
    # Profile budget lives INSIDE taste_identity (board #34): the handler reads it from
    # the same row it already loads for synthesized_anchor.
    s.db = types.SimpleNamespace(
        get_taste_identity=lambda uid: {"synthesized_anchor": "elevated workwear", "budget_max": budget}
    )
    return s


async def test_profile_budget_caps_a_budgetless_query(monkeypatch):
    """'shop for boots' states no price, but the profile carries budget_max=150 ->
    over-budget items are dropped. This is the gap: budget was utterance-only before."""
    from services.mart.harness.engine import parse_price

    def fake_search(query, brands, max_results, start, max_price=None):
        return [
            _raw("1", "Mens Steve Madden Troopa Boot", "Steve Madden", "$179.95", "zappos.com"),
            _raw("2", "Mens Ariat Groundbreaker Boot", "Ariat", "$164.95", "buckle.com"),
            _raw("3", "Mens Nike Manoa Leather Boot", "Nike", "$129.99", "footlocker.com"),
        ]

    monkeypatch.setattr(rec_mod, "_search_fn", fake_search)
    monkeypatch.setattr(eura_persona, "get_system_prompt", lambda *a, **k: "SYS")
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", False)

    out = await ChatHandlersMixin._handle_shop_for_item(
        _self_with_profile_budget(150), {"item": "boots"}, "shop for boots", {}
    )
    prices = [p["price"] for p in (out.get("data") or {}).get("products", [])]
    assert prices, "expected at least one product"
    assert all((parse_price(p)[0] or 0) <= 150 for p in prices), f"over-budget leaked: {prices}"


async def test_no_budget_anywhere_leaves_open(monkeypatch):
    """No utterance price AND no profile budget -> no cap (open budget), not an error."""

    def fake_search(query, brands, max_results, start, max_price=None):
        return [_raw("1", "Mens Some Boot", "X", "$300", "shop.com")]

    monkeypatch.setattr(rec_mod, "_search_fn", fake_search)
    monkeypatch.setattr(eura_persona, "get_system_prompt", lambda *a, **k: "SYS")
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", False)

    out = await ChatHandlersMixin._handle_shop_for_item(_fake_self(), {"item": "boots"}, "shop for boots", {})
    prices = [p["price"] for p in (out.get("data") or {}).get("products", [])]
    assert prices  # $300 survives — there's no budget to enforce


# --- board #8: handler resolves the upstream-persisted session budget ------------
# (Cross-turn carryover + utterance>session priority now live upstream of routing and are
# covered by the process_user_request integration test in test_multi_intent_priority.py.)


async def test_handler_resolves_session_over_profile(monkeypatch):
    """The handler no longer parses the utterance — it reads the upstream-persisted session
    budget, falling back to the profile budget only when the session value is unset."""
    captured = {}

    async def reco(query, **kw):
        captured["budget_max"] = kw.get("budget_max")
        return [{"title": "X", "brand": "B", "price": "$50", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    # Session budget (120) wins over the profile budget (300).
    me = _self_with_profile_budget(300)
    me.state.shop_budget_max = 120.0
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "boots"}, "find me some", {})
    assert captured["budget_max"] == 120.0
    # No session budget -> profile fallback (300).
    me2 = _self_with_profile_budget(300)
    await ChatHandlersMixin._handle_shop_for_item(me2, {"item": "boots"}, "find me some", {})
    assert captured["budget_max"] == 300.0


def test_clear_temporary_state_resets_shop_budget():
    """board #4: a 15-min-expired session must not carry a stale budget into the next one.
    clear_temporary_state() runs on expiry, so it must reset shop_budget_max."""
    from controller.session_state import SessionState

    s = SessionState(user_id="u")
    s.shop_budget_max = 150.0
    s.clear_temporary_state()
    assert s.shop_budget_max is None


def test_clear_temporary_state_resets_shop_search_empty():
    """board commerce P2/P3: an expired session must not carry a stale empty-search flag
    into the next one. clear_temporary_state() runs on expiry, so it must reset it."""
    from controller.session_state import SessionState

    s = SessionState(user_id="u")
    s.shop_search_empty = True
    s.clear_temporary_state()
    assert s.shop_search_empty is False


# --- board #8 integration: budget parsed upstream carries across an intent switch ---


async def test_budget_from_coaching_turn_carries_to_shop_turn(monkeypatch):
    """A budget stated on a fashion_question turn is parsed + persisted UPSTREAM of intent
    routing (process_user_request), so it is already on session state when a later
    shop_for_item turn dispatches — proving carryover across the intent switch (board #8)."""
    from unittest.mock import MagicMock, patch

    from controller.mira_controller import MiraController

    mock_db = MagicMock()
    mock_db.get_taste_identity.return_value = {"synthesized_anchor": "rugged heritage"}  # no profile budget
    with (
        patch("controller.mira_controller.ClosetDatabase", return_value=mock_db),
        patch("controller.mira_controller.OpenAIClient"),
        patch("controller.mira_controller.UserMemoryModel"),
    ):
        c = MiraController(user_id="board8_user", modality="voice")
    c.db = mock_db
    c._tier1_memory = None  # post-processing reads it; the (mocked) real handler would set it

    async def _noop_async(*a, **k):
        return None

    async def _empty_recall(*a, **k):
        return []

    # Strip first-session consultation + peripheral async work so routing runs cleanly.
    monkeypatch.setattr(c, "_maybe_offer_consultation", _noop_async)
    monkeypatch.setattr(c, "_capture_consultation_response_if_pending", lambda *a, **k: None)
    monkeypatch.setattr(c, "_retrieve_tier2_if_triggered", _empty_recall)
    monkeypatch.setattr(c, "_extract_signals_and_memories", _noop_async)
    monkeypatch.setattr("controller.mira_controller.fire_web_enrichment", _noop_async)

    # Route turn 1 -> fashion_question (coaching), turn 2 -> shop_for_item.
    turns = iter(
        [
            [{"intent": "fashion_question", "params": {}}],
            [{"intent": "shop_for_item", "params": {"item": "jacket"}}],
            [{"intent": "shop_for_item", "params": {"item": "jacket"}}],
        ]
    )

    async def _fake_classify(**kwargs):
        return next(turns)

    monkeypatch.setattr("controller.mira_controller.classify_intents", _fake_classify)

    # Record (intent, budget-on-state) each time routing dispatches to a handler.
    seen = []

    async def _fake_exec(intent, params, user_input, context):
        seen.append((intent, getattr(c.state, "shop_budget_max", None)))
        return {"response": "ok", "data": None}

    monkeypatch.setattr(c, "_execute_handler", _fake_exec)

    # Turn 1 — budget stated on a COACHING turn, no shop intent: parsed + persisted upstream.
    await c.process_user_request("I can probably spend like 100 to 150. What kind of jacket would work?")
    assert c.state.shop_budget_max == 150.0
    assert seen[-1] == ("fashion_question", 150.0)  # already on state when the coaching handler dispatched

    # Turn 2 — no budget in the utterance: the carried 150 is PRESERVED for the shop handler.
    await c.process_user_request("yeah can you find me some options?")
    assert seen[-1] == ("shop_for_item", 150.0)

    # Turn 3 — a fresh budget on a later turn OVERWRITES the carried one (freshest wins).
    await c.process_user_request("actually keep it under 80")
    assert c.state.shop_budget_max == 80.0
    assert seen[-1] == ("shop_for_item", 80.0)


# silence unused-import lint when chat_handlers is only used via the mixin
_ = chat_handlers
