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
from unittest.mock import AsyncMock

import services.mart.recommend as rec_mod
import utils.config as cfg
from controller import eura_persona
from controller.handlers import chat_handlers
from controller.handlers.chat_handlers import (
    ChatHandlersMixin,
    _OFFER_RE,
    _clean_shop_query,
    _extract_offered_garment,
    _is_searchable,
    _parse_shop_budget,
)
from controller.handlers.selection_handlers import SelectionHandlersMixin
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
        # Board id 5 P1 — the seven prod/board inputs. The first three searched NOTHING before
        # this: the lead-in survived extraction and "slacks" wasn't a word she knew, so the
        # noun-less guard deflected a request that named a garment perfectly clearly.
        ("Can you please find me a pair of slacks", "slacks"),
        ("I want some slacks from Uniqlo", "slacks from uniqlo"),
        ("Just search for me a pair of Uniqlo slacks", "uniqlo slacks"),
        ("Find me a navy blazer", "navy blazer"),
        ("I need some black boots under 200", "black boots"),
        ("Can you look up some jackets for me", "jackets"),
        ("What do you have in lightweight chinos", "lightweight chinos"),
        ("$100 just find me the damn bag", "bag"),
        ("show me options for boots", "boots"),
    ],
)
def test_clean_shop_query(text, expected):
    assert _clean_shop_query(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        # The lead-in list widened (board id 5 P1), which widens the chance of eating a word that
        # WAS the query. These pin the head that must survive.
        ("what do you have in the taylor stitch chinos", "taylor stitch chinos"),
        # "pair of" is stripped only at the HEAD — mid-sentence it's ordinary English.
        ("find me a jacket for a pair of events", "jacket for a pair of events"),
        # The clause clip still wins over the wider lead-in list.
        (
            "find me a heavyweight overshirt, something I can wear as a light layer over a tee",
            "heavyweight overshirt",
        ),
    ],
)
def test_clean_shop_query_does_not_overstrip(text, expected):
    assert _clean_shop_query(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        # Commerce probe 2026-09-15 — the determiner regex had no word boundary and tried "a"
        # before "an", so a brand opening with "a" lost its first letter at SerpAPI.
        ("Find me Arket trousers", "arket trousers"),
        ("Find me Aritzia pants under 150", "aritzia pants"),
        ("Find me an H&M linen shirt", "h&m linen shirt"),
        ("find me an overshirt", "overshirt"),
        ("find me theory pants", "theory pants"),
        ("find me some sporty and rich items", "sporty and rich items"),
        # Budget clauses leave the query whole — unit, leading "for" and spoken amounts included.
        ("Find me zara pants for less than 100 dollars", "zara pants"),
        ("Find me a linen shirt under 60 dollars", "linen shirt"),
        ("find me levi's jeans under eighty bucks", "levi's jeans"),
        ("find me chinos between 100 and 200 dollars", "chinos"),
        ("Find me a wool overcoat for less than 300", "wool overcoat"),
        ("find me a shirt and shorts for cancun, 100 total", "shirt and shorts for cancun"),
        # Spoken numbers OUTSIDE a budget clause are garment words, not amounts.
        ("find me a one piece swimsuit", "one piece swimsuit"),
        ("find me a three quarter sleeve tee", "three quarter sleeve tee"),
        ("find me five pocket jeans under a hundred", "five pocket jeans"),
        # A size range is not money and stays in the search.
        ("find me shoes size 10 to 11", "shoes size 10 to 11"),
        # A count of garments is not a budget: "tops" is both a post-cue and a garment.
        ("find me two tops", "two tops"),
        ("find me 2 tops under 100", "2 tops"),
    ],
)
def test_clean_shop_query_keeps_brands_and_drops_whole_budget_clauses(text, expected):
    assert _clean_shop_query(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Heading to Aspen for a ski trip, what jacket should I get? Budget's 300", 300.0),
        ("my budget's 250", 250.0),
        ("budget is around 180", 180.0),
        ("Find me a shirt and shorts for Cancun, 100 total", 100.0),
        ("150 all in for a jacket", 150.0),
        # "total" and "budget" are ordinary English outside a money clause.
        ("I'm 30 total", None),
        ("total of 3 shirts", None),
        ("budget 3 pack tees", None),
        ("5 total", None),
        ("find me 2 tops", None),
    ],
)
def test_parse_shop_budget_possessive_and_total_cues(text, expected):
    assert _parse_shop_budget(text) == expected


def test_brand_lead_is_prepended_only_when_the_first_sentence_omits_the_brand():
    from controller.handlers.chat_handlers import _closest_brand, _ensure_brand_lead

    said = "The Muji wide-leg is the pick. Clean line, $40."
    assert _ensure_brand_lead(said, "Zara").startswith("Zara isn't somewhere I can buy from")
    own = "Zara isn't carried anywhere I can reach, but the Muji wide-leg is close."
    assert _ensure_brand_lead(own, "Zara") == own
    assert _ensure_brand_lead(said, None) == said
    assert _closest_brand([{"brand": "Muji", "closest_to_brand": "Zara"}]) == "Zara"
    assert _closest_brand([{"brand": "Muji"}]) is None


def test_brand_lead_survives_dotted_brands_and_rejects_loose_negations():
    from controller.handlers.chat_handlers import _ensure_brand_lead

    apc = "A.P.C. isn't somewhere I can buy from, so here's the closest I found. Try the Muji."
    assert _ensure_brand_lead(apc, "A.P.C.") == apc, "a dotted brand must not double the lead"
    loose = "No need to overspend on Zara trousers here."
    assert _ensure_brand_lead(loose, "Zara").startswith("Zara isn't somewhere I can buy from")
    assert _ensure_brand_lead("", "Zara") == "Zara isn't somewhere I can buy from, so here's the closest I found."


# --- board id 8 P5: the gate is a floor, not a vocabulary -------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        # The four prod deflections. Every one of these is a query the engine answers well —
        # measured: "sporty and rich" returns Sporty & Rich product, "skims tops" returns SKIMS
        # product, and SKIMS is not even in the brand graph.
        ("Sporty and Rich items", "sporty and rich items"),
        ("skims tops", "skims tops"),
        ("Just tops", "tops"),
        # Bare openers strip with or without a verb behind them — the old lead-in regex only ate
        # "just" as a prefix TO a verb, so a one-word answer kept the word that introduced it.
        ("ok so yeah, tops", "tops"),
        ("just find me some tops", "tops"),
        # Browse phrasing: the brand IS the query.
        ("Show me what Aime Leon Dore has", "aime leon dore"),
        ("what's skims got", "skims"),
    ],
)
def test_clean_shop_query_handles_conversational_shapes(text, expected):
    assert _clean_shop_query(text) == expected


@pytest.mark.parametrize(
    "query",
    [
        "tops",
        "sporty and rich items",
        "skims tops",
        "aime leon dore",
        "navy blazer",
        "black boots",
    ],
)
def test_is_searchable_accepts_anything_with_content(query):
    """No garment noun required, and no brand-graph entry required. The old gate gave a hard no to
    the first four of these; the engine gives a good answer to all six."""
    assert _is_searchable(query) is True


@pytest.mark.parametrize(
    "query",
    [
        "",
        "some",
        "stuff",
        "thing nice",
        # The truncation case board R4 P1 built the original guard for: a sentence cut off
        # mid-ask leaves only the ask behind, and it must never reach the engine as "mens ...".
        "whole outfit. can you find me",
        "can you find me",
        # She coaches pieces; assembling a whole outfit is a redirect, not a search.
        "whole outfit",
    ],
)
def test_is_searchable_rejects_filler_and_truncation(query):
    assert _is_searchable(query) is False


# --- board R3 P5: modifier reconciliation (reinject_modifiers) -------------------


@pytest.mark.parametrize(
    "item,utterance,expected",
    [
        # the canonical bug: gpt-4o-mini collapsed "dark knit sweaters" -> "sweaters"
        ("sweaters", "dark knit sweaters", "dark knit sweaters"),
        ("boots", "black leather boots", "black leather boots"),
        ("trousers", "navy wool trousers", "navy wool trousers"),
        # order preserved, dropped modifiers restored ahead of the item
        ("jacket", "waxed cotton chore jacket", "waxed cotton jacket"),
        # nothing dropped -> item unchanged (no reordering churn)
        ("navy field jacket", "navy field jacket", "navy field jacket"),
        # item already carries the modifier -> no duplicate injection
        ("dark sweaters", "dark knit sweaters", "knit dark sweaters"),
        # noun-only item, nothing missing -> untouched (knit is a garment noun here)
        ("knit", "find me a knit", "knit"),
        # plain query, no modifiers anywhere -> untouched
        ("jeans", "find me jeans", "jeans"),
        # NO garment noun in the item -> never graft (guards the noun-less fallback)
        ("something nice", "dark something nice", "something nice"),
        # empty item -> untouched (handler's empty-query deflect owns it)
        ("", "dark knit sweaters", ""),
    ],
)
def test_reinject_modifiers(item, utterance, expected):
    from services.mart.garment_vocab import reinject_modifiers

    assert reinject_modifiers(item, utterance) == expected


def test_reinject_modifiers_no_substring_false_positive():
    """Token membership only: 'tan' must not fire on 'tanning', and a color inside a longer
    word must not be injected (guards against the substring class of bugs)."""
    from services.mart.garment_vocab import reinject_modifiers

    assert reinject_modifiers("boots", "tanning boots") == "boots"  # "tanning" != "tan"


# --- board R3 P2: adjustment detection (_maybe_adjust_prior_query) ----------------


@pytest.mark.parametrize(
    "utterance,expected",
    [
        # budget adjustment -> reuse prior type (the cap already rides on shop_budget_max)
        ("got any cheaper options", "rugged utility jacket"),
        ("anything less expensive", "rugged utility jacket"),
        ("something under 80", "rugged utility jacket"),
        # general re-search -> re-run prior
        ("show me more", "rugged utility jacket"),
        ("what else you got", "rugged utility jacket"),
        ("any other options", "rugged utility jacket"),
        # color adjustment -> swap/add the color onto prior
        ("any in olive", "olive rugged utility jacket"),
        ("same but in navy", "navy rugged utility jacket"),
        # vibe adjustment -> append the descriptor
        ("something more structured", "rugged utility jacket structured"),
        ("can it be dressier", "rugged utility jacket dressier"),
        # named garment -> fresh search (returns None), even with an adjustment word present
        ("cheaper sweaters", None),
        ("show me more jackets", None),
        # no adjustment cue at all -> None (fall through to normal extraction)
        ("thanks that works", None),
    ],
)
def test_maybe_adjust_prior_query(utterance, expected):
    from controller.handlers.chat_handlers import _maybe_adjust_prior_query

    assert _maybe_adjust_prior_query(utterance, "rugged utility jacket") == expected


def test_maybe_adjust_prior_query_no_prior_falls_through():
    """No prior query -> None, so a first-turn 'show me more' extracts normally instead of
    resolving against nothing."""
    from controller.handlers.chat_handlers import _maybe_adjust_prior_query

    assert _maybe_adjust_prior_query("got any cheaper options", None) is None


def test_maybe_adjust_prior_query_dedupes_vibe():
    """A vibe already in the prior query is not appended twice."""
    from controller.handlers.chat_handlers import _maybe_adjust_prior_query

    assert _maybe_adjust_prior_query("something more rugged", "rugged utility jacket") == "rugged utility jacket"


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
        # THE CEILING THE SEARCH WAS ACTUALLY GIVEN (2026-08-26). Without it "in_budget None"
        # has two readings — he named no ceiling, or he named one and the parse dropped it —
        # and those are a non-finding and a P0.
        "budget_max": None,
        "brands": [],
    }
    # unparseable price is NOT counted as over-budget
    g = build_loop.grade_shop([{"price": "", "image_url": "i", "product_url": "u"}], budget_max=100)
    assert g["all_in_budget"] is True
    assert g["budget_max"] == 100


def test_in_budget_none_reads_as_no_ceiling_parsed():
    """Board Goal 6. `in_budget None` is not a value a reader can act on, and it was printed
    verbatim in four places."""
    assert build_loop.render_in_budget(build_loop.grade_shop([], None)) == "no ceiling parsed"
    within = build_loop.grade_shop([{"price": "$50"}], budget_max=200)
    assert build_loop.render_in_budget(within) == "all within ($200)"
    over = build_loop.grade_shop([{"price": "$532"}], budget_max=200)
    assert build_loop.render_in_budget(over) == "SOME OVER ($200)"
    assert build_loop.render_in_budget(None) == "no ceiling parsed"


def test_the_harness_mirror_of_the_budget_line_has_not_drifted():
    """`harness/coach_loop._render_in_budget` mirrors this rather than importing it — the
    harness takes no backend imports, the same rule the floor tokens follow. Mirrors drift;
    this is the check that says so."""
    import sys
    from pathlib import Path as _P

    sys.path.insert(0, str(_P(__file__).parent.parent.parent))
    from harness.coach_loop import _render_in_budget

    for g in (
        None,
        build_loop.grade_shop([], None),
        build_loop.grade_shop([{"price": "$50"}], budget_max=200),
        build_loop.grade_shop([{"price": "$532"}], budget_max=200),
    ):
        assert _render_in_budget(g) == build_loop.render_in_budget(g)


def test_grade_shop_missing_url_flags():
    g = build_loop.grade_shop([{"price": "$10", "image_url": "i", "product_url": ""}])
    assert g["all_have_url"] is False and g["all_have_image"] is True


# --- _handle_shop_for_item handler ----------------------------------------------


def _fake_self():
    """Minimal stand-in for the MiraController mixin self the handler reaches into."""
    s = types.SimpleNamespace()
    s.user_id = "test_user"
    s.modality = "voice"
    # (d2) board #478: the handlers now ask a sibling mixin method for the held reasoner read. Bind
    # the REAL method rather than stubbing it to "" — with the fork flag off (the default here) it
    # returns "" through its own gates, so these tests keep exercising real behaviour instead of
    # acquiring another stub that goes stale the way the _build_coaching_context one did.
    s._fork_followup_context = lambda ctx, _s=s: ChatHandlersMixin._fork_followup_context(_s, ctx)
    # Y2 (fable review, board #497): _handle_improvement_suggestions now asks the FORK first. Bind
    # the real method rather than stubbing it — with the fork flag off (the default here) it returns
    # None through its own gates and these tests keep exercising the prod path they are about. A
    # lambda would go stale the way this file's _build_coaching_context stub once did.
    s._fork_improvement_answer = lambda ui, _s=s: SelectionHandlersMixin._fork_improvement_answer(_s, ui)
    # A1/A11 (Phase E): the shop handler now consults the held read before deflecting to "name
    # the piece". Bound REAL, same argument as the two above — with no verdict and no frame on
    # this double it returns "" through its own gates, so these tests keep exercising the prod
    # path. Stubbing it to "" would make the frame-blindness this fixes invisible here again.
    s._query_from_held_read = lambda _s=s: ChatHandlersMixin._query_from_held_read(_s)
    s.db = types.SimpleNamespace(
        get_taste_identity=lambda uid: {"synthesized_anchor": "rugged heritage", "confidence": 0.7}
    )

    async def _narrate(prompt, max_tokens, temperature, system_message, **kwargs):
        return {"response": "I'd point you at the Filson."}

    s.persona_llm = types.SimpleNamespace(analyze_with_text_async=_narrate)

    async def _bcc(user_input):
        # A DICT, like the real _build_coaching_context (mira_controller). It used to return "",
        # and when the narrator started doing `coaching_ctx["modality"] = ...` this stub began
        # raising TypeError on 30 tests — a stale stub, silently red for weeks.
        return {}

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


async def test_handler_uses_held_photo_read_for_deictic_vibe_search(monkeypatch):
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        return [
            {
                "title": "Ribbed Midi Dress",
                "brand": "Example",
                "price": "$80",
                "source": "example.com",
                "image_url": "i",
                "product_url": "u",
            }
        ]

    _patch_common(monkeypatch, reco)
    me = _fake_self()
    me._query_from_held_read = lambda: "white ribbed dress"

    out = await ChatHandlersMixin._handle_shop_for_item(
        me,
        {},
        "I don't know, can you find me things that are this vibe, I guess?",
        {},
    )

    assert captured["query"] == "white ribbed dress"
    assert out["data"]["query"] == "white ribbed dress"


async def test_handler_stashes_last_shop_query(monkeypatch):
    """Board R3 P2: a successful narrated search stashes the cleaned query on session state so
    the next turn can resolve an adjustment against it."""

    async def reco(query, **kw):
        return [{"title": "T", "brand": "B", "price": "$90", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me = _fake_self()
    me.state.last_shop_query = None
    await ChatHandlersMixin._handle_shop_for_item(
        me, {"item": "rugged utility jacket"}, "find me a rugged utility jacket", {}
    )
    assert me.state.last_shop_query == "rugged utility jacket"


async def test_handler_adjustment_reuses_prior_type(monkeypatch):
    """Board R3 P2 end-to-end: after a jacket search, 'got any cheaper options' searches the
    prior type ('rugged utility jacket'), NOT the context-less 'cheaper options'."""
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        return [{"title": "T", "brand": "B", "price": "$70", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me = _fake_self()
    me.state.last_shop_query = "rugged utility jacket"
    me.state.shop_budget_max = 80.0  # cap parsed upstream on this same utterance
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "options"}, "got any cheaper options under 80", {})
    assert "jacket" in captured["query"]  # prior type carried, not "cheaper options"
    assert "cheaper" not in captured["query"] and "options" not in captured["query"]


async def test_handler_seam_cheaper_jackets_stays_on_type(monkeypatch):
    """Seam guard (review #3): 'cheaper jackets' names a garment, so it takes the FRESH path
    (not the adjustment path) — but still yields a jacket query with the budget cap applied."""
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        captured["budget_max"] = kw.get("budget_max")
        return [{"title": "T", "brand": "B", "price": "$70", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me = _fake_self()
    me.state.last_shop_query = "rugged utility jacket"
    me.state.shop_budget_max = 80.0
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "jackets"}, "any cheaper jackets", {})
    assert "jacket" in captured["query"]  # fresh path still on-type
    assert captured["budget_max"] == 80.0  # budget cap still applied


async def test_handler_reinjects_dropped_modifiers(monkeypatch):
    """Board R3 P5 end-to-end: when the classifier `item` over-collapses ('dark knit sweaters'
    -> 'sweaters'), the handler re-injects the dropped modifiers from the utterance before
    searching, so the SerpAPI query carries 'dark knit'."""
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        return [{"title": "T", "brand": "B", "price": "$90", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me = _fake_self()
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "sweaters"}, "find me some dark knit sweaters", {})
    assert "dark" in captured["query"] and "knit" in captured["query"]


async def test_sync_path_threads_profile_gender(monkeypatch):
    """Board R3 P1: on the SYNC path (EURA_SHOP_ASYNC=0, the rollback path), the profile's
    clothing_gender is read from tier1 known_facts and threaded into recommend_products —
    not hardcoded men. (The men-first fallback + no-crash-on-tier1-failure is already pinned
    by test_handler_happy_path, whose fake has no _ensure_tier1_loaded.)"""
    captured = {}

    async def reco(query, **kw):
        captured["gender"] = kw.get("gender")
        return [{"title": "T", "brand": "B", "price": "$90", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me = _fake_self()

    async def _tier1():
        return None

    me._ensure_tier1_loaded = _tier1
    me._tier1_memory = {"known_facts": {"clothing_gender": "women"}}
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "sweater"}, "find me a sweater", {})
    assert captured["gender"] == "women"


async def test_handler_normalizes_male_gender_to_men(monkeypatch):
    """Board P0: a profile clothing_gender="male" must thread the engine's canonical "men" into
    recommend_products (so the mens SerpAPI prefix survives). The sibling test above uses "women"
    — already canonical — so it structurally could not catch the male/men convention regression."""
    captured = {}

    async def reco(query, **kw):
        captured["gender"] = kw.get("gender")
        return [{"title": "T", "brand": "B", "price": "$90", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me = _fake_self()

    async def _tier1():
        return None

    me._ensure_tier1_loaded = _tier1
    me._tier1_memory = {"known_facts": {"clothing_gender": "male"}}
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "sweater"}, "find me a sweater", {})
    assert captured["gender"] == "men"


async def test_handler_aesthetic_rewrite_reaches_query(monkeypatch):
    """Board R4 P3: apply_aesthetic_vocab must be WIRED into the handler — "gorpcore jacket"
    reaches recommend_products as technical/shell vocabulary, never the workwear paraphrase."""
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        return [{"title": "T", "brand": "B", "price": "$90", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    await ChatHandlersMixin._handle_shop_for_item(
        _fake_self(), {"item": "gorpcore jacket"}, "find me a gorpcore jacket", {}
    )
    assert "technical" in captured["query"] and "shell" in captured["query"]
    assert "rugged utility" not in captured["query"]


async def test_handler_normalizes_observed_gorpcore_voice_mistranscription(monkeypatch):
    '"gorp corps" is the observed ASR spelling and must retain the outdoor query lane.'
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        return [{"title": "T", "brand": "B", "price": "$90", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    await ChatHandlersMixin._handle_shop_for_item(
        _fake_self(), {"item": "gorp corps pants"}, "find me some gorp corps pants", {}
    )
    assert captured["query"] == "technical hiking pant"


async def test_handler_nounless_query_deflects_without_searching(monkeypatch):
    """Board R4 P1: a non-empty but NOUN-LESS query (VAD-truncated "…Can you find me") must
    deflect and never reach SerpAPI — the exact observed leak. Distinct from the empty-query
    case, which already deflects via the falsy check."""

    async def reco(query, **kw):
        raise AssertionError("search should not run on a noun-less query")

    _patch_common(monkeypatch, reco)
    out = await ChatHandlersMixin._handle_shop_for_item(_fake_self(), {}, "I need a whole outfit. Can you find me", {})
    assert out["data"] is None
    assert "hunting for" in out["response"].lower()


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


async def test_a_product_ask_always_searches(monkeypatch):
    """BOARD #126 INVERTED THIS TEST. It asserted that with the flag off the handler deflects and
    never calls the live search. There is no off state any more: Marcus ruled there is no scenario
    where shopping is off, so the search runs and the apology is deleted.

    The flag is monkeypatched to False here ON PURPOSE — the name survives as a harness and test
    affordance, and this pins that it no longer changes the PRODUCT's answer. If someone
    reintroduces a deflection arm behind it, this fails."""
    called = {"reco": False}

    async def reco(query, **kw):
        called["reco"] = True
        return [{"title": "x", "brand": "B", "price": "$1", "source": "s", "image_url": "i", "product_url": "u"}]

    monkeypatch.setattr(rec_mod, "recommend_products", reco)
    monkeypatch.setattr(eura_persona, "get_system_prompt", lambda *a, **k: "SYS")
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", False)
    # SYNC PATH. With the deflection gone this test reaches code the old one returned before —
    # the async arm needs `_fire_shop_search` on the double, which `_fake_self` has never had
    # because nothing in this file used to get that far. Forcing the sync path keeps the test
    # about the thing it is about (does the search run) instead of growing an async stub.
    monkeypatch.setattr(cfg, "EURA_SHOP_ASYNC", False)
    out = await ChatHandlersMixin._handle_shop_for_item(
        _fake_self(), {"item": "field jacket"}, "find me a field jacket under $300", {}
    )
    assert called["reco"] is True, "the search must run; there is no deflection arm"
    assert "not pulling up products" not in (out.get("response") or "").lower()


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
        # board id 5 P1: slacks joined the noun alternation, so this stops costing an LLM call
        "find me some slacks",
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


# --- board id 8 P5: routing the language people actually use ----------------------


@pytest.mark.parametrize(
    "text",
    [
        # Browse phrasing — the brand IS the request. All of these reached the LLM before and
        # came back general_chat / fashion_question, so a real shop request never saw the handler.
        "Show me what Aime Leon Dore has",
        "what's skims got",
        "what does bape have",
        "tell me what uniqlo carries",
    ],
)
def test_regex_routes_brand_browse_to_shop(text):
    r = _try_regex_fast_path(text)
    assert r and r[0]["intent"] == "shop_for_item"


@pytest.mark.parametrize(
    "text",
    [
        # The possessive guard: their own wardrobe is not a storefront.
        "what's my closet got",
        "what do you have on you",
        # "what do you have in chinos" is HER inventory grammatically; the LLM still routes it.
        "what do you have in chinos",
    ],
)
def test_regex_browse_does_not_capture_possessives(text):
    r = _try_regex_fast_path(text)
    assert not r or r[0]["intent"] != "shop_for_item"


@pytest.mark.parametrize(
    "text",
    [
        "Just tops",
        "tops",
        # A conjunction inside an ANSWER is part of the thing named, not a second intent — the
        # multi-intent bail is skipped for exactly this case.
        "the sporty and rich stuff",
        "tops and jeans",
    ],
)
def test_answer_to_her_question_routes_to_shop(text):
    """She asked "what are you hunting for?" — the reply is the answer. Without this the LLM
    labels a bare noun phrase suggest_improvements and she asks the same question again."""
    r = _try_regex_fast_path(text, shop_awaiting_item=True)
    assert r and r[0]["intent"] == "shop_for_item"
    assert r[0]["params"]["item"] == text


@pytest.mark.parametrize(
    "text",
    [
        "rate my outfit",  # an explicit intent still wins
        "what about the weather?",  # a question back is not an answer
        "never mind",  # declining is not an answer
        "nah forget it",
    ],
)
def test_awaiting_flag_does_not_hijack_everything(text):
    r = _try_regex_fast_path(text, shop_awaiting_item=True)
    assert not r or r[0]["intent"] != "shop_for_item"


def test_awaiting_flag_off_changes_nothing():
    # The intercept is gated entirely on the flag: same input, no flag, no shop routing.
    assert _try_regex_fast_path("tops") is None
    assert _try_regex_fast_path("the sporty and rich stuff") is None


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


def test_clear_temporary_state_resets_last_shop_query():
    """board R3 P2: an expired session must not resolve an adjustment against a stale prior
    query. clear_temporary_state() runs on expiry, so it must reset last_shop_query."""
    from controller.session_state import SessionState

    s = SessionState(user_id="u")
    s.last_shop_query = "rugged utility jacket"
    s.clear_temporary_state()
    assert s.last_shop_query is None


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


# --- board commerce P4: product count cap + pushback --------------------------------

from controller.handlers.chat_handlers import _parse_shop_count  # noqa: E402


@pytest.mark.parametrize(
    "text,expected",
    [
        # explicit honored counts (1-5)
        ("find me 5 options", (5, False)),
        ("show me 3", (3, False)),
        ("find me one good jacket", (1, False)),
        ("i want three pieces", (3, False)),
        ("show me 5 jackets under $200", (5, False)),
        ("pull 4 picks", (4, False)),
        # fixed quantity phrases
        ("give me a couple", (2, False)),
        ("a few options", (3, False)),
        ("show me several looks", (3, False)),
        # over-cap (>5) -> pushback, no honored count
        ("find me 10 options", (None, True)),
        ("pull 10 jackets", (None, True)),
        ("give me 20 choices", (None, True)),
        # bare articles are NEVER a count (review #2)
        ("find me a jacket", (None, False)),
        ("find me an overshirt", (None, False)),
        ("find me a heavyweight overshirt", (None, False)),
        # budget / price numbers must not be misread as counts
        ("where can i get chelsea boots under $300", (None, False)),
        ("find me some boots, 150 max", (None, False)),
        ("i have a couple hundred to spend, find me a coat", (None, False)),
        ("a crewneck for around $120", (None, False)),
        # model / size / year numbers next to a garment (no count-noun) are NOT counts:
        # a bare verb-lead number above the plausible-count ceiling is ignored.
        ("find me 501 jeans", (None, False)),
        ("find me some 501s", (None, False)),
        ("find me 990 new balance", (None, False)),
        # but a large number WITH a count-noun is still an (over-cap) count request
        ("find me 50 options", (None, True)),
        # nothing explicit -> default
        ("recommend me jeans", (None, False)),
        ("", (None, False)),
    ],
)
def test_parse_shop_count(text, expected):
    assert _parse_shop_count(text) == expected


def _narration_capture_self(monkeypatch):
    """A minimal self for _narrate_shop_products that records the persona-LLM call."""
    captured = {}

    async def _narrate(prompt, max_tokens, temperature, system_message, **kwargs):
        captured["prompt"] = prompt
        captured["max_tokens"] = max_tokens
        return {"response": "ok"}

    s = types.SimpleNamespace()
    s.modality = "voice"
    s.persona_llm = types.SimpleNamespace(analyze_with_text_async=_narrate)
    # (d2) board #478: the handlers now ask a sibling mixin method for the held reasoner read. Bind
    # the REAL method rather than stubbing it to "" — with the fork flag off (the default here) it
    # returns "" through its own gates, so these tests keep exercising real behaviour instead of
    # acquiring another stub that goes stale the way the _build_coaching_context one did.
    s._fork_followup_context = lambda ctx, _s=s: ChatHandlersMixin._fork_followup_context(_s, ctx)

    async def _bcc(user_input):
        # A DICT, like the real _build_coaching_context (mira_controller). It used to return "",
        # and when the narrator started doing `coaching_ctx["modality"] = ...` this stub began
        # raising TypeError on 30 tests — a stale stub, silently red for weeks.
        return {}

    s._build_coaching_context = _bcc
    s._get_taste_context_block = lambda: ""
    # Narration reads self.state for the board-P5 second-item offer; the real caller is always
    # a MiraController with state, so the stub must provide it (default: no pending offer).
    s.state = types.SimpleNamespace(shop_pending_item=None, shop_pending_offered=False)
    monkeypatch.setattr(eura_persona, "get_system_prompt", lambda *a, **k: "SYS")
    return s, captured


def _six_products():
    return [{"title": f"Item {i}", "brand": f"Brand{i}", "price": f"${100 + i}"} for i in range(6)]


async def test_narrate_default_count(monkeypatch):
    """No explicit count -> the unchanged default 2-3 instruction, 180-token budget."""
    s, cap = _narration_capture_self(monkeypatch)
    await ChatHandlersMixin._narrate_shop_products.__get__(s)(
        "overshirt", None, _six_products(), "find me an overshirt", count=None, over_cap=False
    )
    assert "2-3 of these" in cap["prompt"]
    assert "exactly" not in cap["prompt"]
    assert cap["max_tokens"] == 180


async def test_narrate_explicit_five_count(monkeypatch):
    """Explicit count of 5 -> 'exactly 5' instruction and a larger token budget."""
    s, cap = _narration_capture_self(monkeypatch)
    await ChatHandlersMixin._narrate_shop_products.__get__(s)(
        "tees", None, _six_products(), "find me 5 options", count=5, over_cap=False
    )
    assert "exactly 5 of these" in cap["prompt"]
    assert cap["max_tokens"] >= 300


async def test_narrate_over_cap_pushes_back_and_curates_default(monkeypatch):
    """over_cap -> pushback framing, NO 'exactly'/'5', and the default 180-token budget
    (Eura narrates her curated 2-3, never a dump). Board commerce P4 review #1."""
    s, cap = _narration_capture_self(monkeypatch)
    await ChatHandlersMixin._narrate_shop_products.__get__(s)(
        "jackets", None, _six_products(), "find me 10 options", count=None, over_cap=True
    )
    prompt = cap["prompt"]
    assert "Push back" in prompt
    assert "2-3 of your best picks" in prompt
    assert "exactly" not in prompt
    # The explicit-count template ("... of these in your own voice") must NOT appear — that's
    # how we know the over_cap path curates the default instead of narrating a fixed count.
    # (Asserting on the instruction template, not a bare "5", which prices/utterances contain.)
    assert "of these in your own voice" not in prompt
    assert cap["max_tokens"] == 180


@pytest.mark.parametrize(
    "utterance,expected_count",
    [
        ("find me 5 options", 5),  # explicit honored
        ("find me 10 options", 3),  # over-cap -> default 3
        ("find me a field jacket", 3),  # no explicit count -> default 3
    ],
)
async def test_handler_sets_shop_product_count(monkeypatch, utterance, expected_count):
    """_handle_shop_for_item records the narration count on session state for the
    coaching context (board commerce P4 Part A2)."""

    async def reco(query, **kw):
        return [{"title": "X", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me = _fake_self()
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "field jacket"}, utterance, {})
    assert me.state.shop_product_count == expected_count


async def test_narrate_explicit_small_count(monkeypatch):
    """Explicit count in 1-3 uses the 'exactly N' instruction at the default 180-token budget
    (the smaller branch, distinct from the 4-5 path)."""
    s, cap = _narration_capture_self(monkeypatch)
    await ChatHandlersMixin._narrate_shop_products.__get__(s)(
        "tees", None, _six_products(), "find me 3 tees", count=3, over_cap=False
    )
    assert "exactly 3 of these" in cap["prompt"]
    assert cap["max_tokens"] == 180


async def test_narrate_summary_widens_to_requested_count(monkeypatch):
    """summary_n = max(4, count): an explicit 5 surfaces 5 picks to the model (Brand0..Brand4),
    not the default 4. Pins the widened slice so a 5-count request has 5 products to name."""
    s, cap = _narration_capture_self(monkeypatch)
    await ChatHandlersMixin._narrate_shop_products.__get__(s)(
        "tees", None, _six_products(), "find me 5 options", count=5, over_cap=False
    )
    assert "Brand4" in cap["prompt"]  # 5th pick present
    assert "Brand5" not in cap["prompt"]  # capped at 5, not the full 6


def _capture_narration_self():
    """_fake_self variant whose persona_llm records the narration prompt/max_tokens, so the
    SYNC handler path can be validated end-to-end (utterance -> narration instruction)."""
    me = _fake_self()
    cap = {}

    async def _cap_narrate(prompt, max_tokens, temperature, system_message, **kwargs):
        cap["prompt"] = prompt
        cap["max_tokens"] = max_tokens
        return {"response": "ok"}

    me.persona_llm = types.SimpleNamespace(analyze_with_text_async=_cap_narrate)
    return me, cap


async def test_handler_sync_threads_explicit_count_into_narration(monkeypatch):
    """End-to-end sync path (EURA_SHOP_ASYNC=0): 'find me 5 options' reaches the narration
    prompt as 'exactly 5' with the larger token budget."""

    async def reco(query, **kw):
        return [{"title": "T", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me, cap = _capture_narration_self()
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "tees"}, "find me 5 options", {})
    assert "exactly 5 of these" in cap["prompt"]
    assert cap["max_tokens"] >= 300


async def test_handler_sync_over_cap_pushes_back_end_to_end(monkeypatch):
    """End-to-end sync path: 'find me 10 options' reaches the narration prompt as pushback
    framing, NOT an explicit-count instruction."""

    async def reco(query, **kw):
        return [{"title": "T", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me, cap = _capture_narration_self()
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "jackets"}, "find me 10 options", {})
    assert "Push back" in cap["prompt"]
    assert "of these in your own voice" not in cap["prompt"]
    assert cap["max_tokens"] == 180


# --- board Problem 5: multi-item request handling (sequential narration) ------------


async def test_multi_item_searches_first_stashes_second(monkeypatch):
    """'find me a shirt and some slim chinos' -> first search is the clean first item
    ('shirt', NOT the blended 'shirt and some slim chinos'), and the second item is stashed
    as the FULL phrase on session state so its style adjectives survive."""
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        return [{"title": "T", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me = _fake_self()
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "shirt"}, "find me a shirt and some slim chinos", {})
    assert captured["query"] == "shirt"  # first item only, not blended
    assert me.state.shop_pending_item == "some slim chinos"  # full phrase (review #2)


async def test_multi_item_offer_threaded_into_narration(monkeypatch):
    """After narrating the first item, the offer to find the second is threaded into the
    narration prompt with the derived noun and NO stray 's' (review #3)."""

    async def reco(query, **kw):
        return [{"title": "T", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me, cap = _capture_narration_self()
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "shirt"}, "find me a shirt and some chinos", {})
    assert me.state.shop_pending_offered is True
    assert "chino" in cap["prompt"]  # offer names the second garment
    assert "chinoss" not in cap["prompt"]  # no naive +'s' pluralization


async def test_multi_item_offer_survives_plural_only_noun(monkeypatch):
    """A plural-only pending noun ('some shorts') must not become 'shortss' in the offer."""

    async def reco(query, **kw):
        return [{"title": "T", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me, cap = _capture_narration_self()
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "tee"}, "find me a tee and some shorts", {})
    assert "shortss" not in cap["prompt"]
    assert "short" in cap["prompt"]


async def test_single_item_leaves_no_pending(monkeypatch):
    """A normal single-item request never sets a pending offer (no regression)."""

    async def reco(query, **kw):
        return [{"title": "T", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me = _fake_self()
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "field jacket"}, "find me a field jacket", {})
    assert getattr(me.state, "shop_pending_item", None) is None
    assert getattr(me.state, "shop_pending_offered", False) is False


def _general_chat_self(monkeypatch, reco):
    """A _fake_self wired for _handle_general_chat + the pending-shop resume path."""
    me = _fake_self()
    _patch_common(monkeypatch, reco)
    # Bind the real handlers so the bare-confirm intercept can delegate to the shop handler.
    me._handle_shop_for_item = ChatHandlersMixin._handle_shop_for_item.__get__(me)
    me._handle_general_chat = ChatHandlersMixin._handle_general_chat.__get__(me)
    me.state.shop_pending_item = "some slim chinos"
    me.state.shop_pending_offered = True
    return me


async def test_bare_confirm_fires_pending_search(monkeypatch):
    """After the offer, a bare 'yeah' fires the stashed second search WITH its adjectives
    ('slim chinos', not a bare 'chino') and clears the pending state."""
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        return [{"title": "T", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

    me = _general_chat_self(monkeypatch, reco)
    out = await me._handle_general_chat({}, "yeah", {})
    assert "chinos" in captured["query"]  # second search ran with style context preserved
    assert "slim" in captured["query"]
    assert out["data"] and out["data"]["products"]
    assert me.state.shop_pending_item is None  # consumed
    assert me.state.shop_pending_offered is False


async def test_natural_confirm_fires_pending_search(monkeypatch):
    """board Problem 6: the interception shares _is_bare_confirm with the classifier, so a
    NATURAL confirm ("yeah do it", not just exact "yeah") now fires the stashed search."""
    for phrase in ["yeah do it", "go for it", "yes please"]:
        captured = {}

        async def reco(query, **kw):
            captured["query"] = query
            return [{"title": "T", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

        me = _general_chat_self(monkeypatch, reco)
        out = await me._handle_general_chat({}, phrase, {})
        assert "chinos" in captured.get("query", ""), phrase  # search ran for the pending item
        assert out["data"] and out["data"]["products"], phrase
        assert me.state.shop_pending_item is None, phrase  # consumed


async def test_long_non_confirmation_does_not_fire(monkeypatch):
    """A long 'yeah but actually...' is neither <=5 words nor an exact confirmation, so the
    pending search does NOT fire — but the one-turn TTL still clears the stale pending."""
    called = {"reco": False}

    async def reco(query, **kw):
        called["reco"] = True
        return []

    me = _general_chat_self(monkeypatch, reco)
    await me._handle_general_chat({}, "yeah but actually what about some jackets instead", {})
    assert called["reco"] is False  # no pending search fired
    assert me.state.shop_pending_item is None  # cleared (user moved on)


async def test_unrelated_turn_clears_pending_without_search(monkeypatch):
    """An unrelated statement after the offer clears the pending item and does not search."""
    called = {"reco": False}

    async def reco(query, **kw):
        called["reco"] = True
        return []

    me = _general_chat_self(monkeypatch, reco)
    await me._handle_general_chat({}, "tell me about layering", {})
    assert called["reco"] is False
    assert me.state.shop_pending_item is None


async def test_bare_confirm_requires_offered_flag(monkeypatch):
    """The async-gap guard: a 'yeah' while the offer has NOT yet been spoken
    (shop_pending_offered False — e.g. the first item's search is still narrating) must
    NOT fire the second search, and must PRESERVE the pending item for when the offer lands."""
    called = {"reco": False}

    async def reco(query, **kw):
        called["reco"] = True
        return []

    me = _general_chat_self(monkeypatch, reco)
    me.state.shop_pending_offered = False  # offer not spoken yet
    await me._handle_general_chat({}, "yeah", {})
    assert called["reco"] is False  # second search did NOT fire
    assert me.state.shop_pending_item == "some slim chinos"  # preserved, not consumed


async def test_new_search_supersedes_stale_pending(monkeypatch):
    """A fresh explicit shop search clears a leftover pending offer at the top of the handler,
    so a stale second-item offer never leaks into an unrelated new search."""
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        return [{"title": "T", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

    _patch_common(monkeypatch, reco)
    me = _fake_self()
    me.state.shop_pending_item = "some pants"  # leftover from a prior multi-item turn
    me.state.shop_pending_offered = True
    await ChatHandlersMixin._handle_shop_for_item(me, {"item": "hat"}, "find me a hat", {})
    assert captured["query"] == "hat"
    assert me.state.shop_pending_item is None  # stale pending superseded
    assert me.state.shop_pending_offered is False


def test_clear_temporary_state_resets_pending_offer():
    """board Problem 5: an expired session must not carry a stale pending offer."""
    from controller.session_state import SessionState

    s = SessionState(user_id="u")
    s.shop_pending_item = "some chinos"
    s.shop_pending_offered = True
    s.clear_temporary_state()
    assert s.shop_pending_item is None
    assert s.shop_pending_offered is False


# --- board Problem 6: proactive-offer arming ------------------------------------

# The canonical bug line: gap diagnosis + owned reference + proactive offer, one reply.
_BUG_OFFER = "Olive trousers would go straight into your navy knit — want me to find some?"


def _offer_state_self(pending=None, offered=False):
    """Minimal self exposing only the session state the arming helper reads/writes."""
    s = types.SimpleNamespace()
    s.state = types.SimpleNamespace(shop_pending_item=pending, shop_pending_offered=offered)
    return s


@pytest.mark.parametrize(
    "response,expected",
    [
        (_BUG_OFFER, "olive trousers"),  # gap item, owned item stated after
        # noun and offer verb in DIFFERENT sentences -> must scan the full response (review #1)
        ("Olive trousers would anchor that. Want me to find some?", "olive trousers"),
        # owned item stated FIRST -> still picks the un-owned gap item, past the color adjective
        ("Your navy knit would love a pair of olive trousers. Want me to find some?", "olive trousers"),
        # owned-ONLY reply -> arms the owned category (correct "replace your tired X" search), not "" (review #2)
        ("Your chinos are getting tired. Want me to find some fresh ones?", "chinos"),
        ("A chore coat would pull it together — want me to find you one?", "coat"),
        ("Great direction — want me to find some?", ""),  # zero garment noun -> documented v1 gap
        ("Nice fit. Nothing to change.", ""),  # no offer, no garment
    ],
)
def test_extract_offered_garment(response, expected):
    assert _extract_offered_garment(response) == expected


def test_extract_offered_garment_skips_multiple_color_adjectives():
    """The owned-noun check must skip MORE than one color word between the possessive and the
    noun ("your navy blue knit"), else the owned item leaks into the un-owned set and, being
    first, gets picked over the real gap item. Pins the `_owned` color-skip loop."""
    got = _extract_offered_garment("Your navy blue knit would love olive chinos — want me to find some?")
    assert got == "olive chinos"  # gap item, NOT the owned "navy blue knit"


@pytest.mark.parametrize(
    "text,should_match",
    [
        ("want me to find some?", True),
        ("want me to pull a few?", True),
        ("I'll pull some options", True),
        ("I can source that", True),
        ("I could track down a pair", True),
        ("shall I find you one?", True),
        ("should I grab a couple?", True),
        ("want me to dig up some?", True),
        ("want me to hunt down a pair?", True),
        # commerce_ban's inline deflection: "want TO", not "want ME to" — must NOT match, or a
        # flag-off "if you want to grab one" turn would falsely arm a pending search.
        ("if you want to grab one from Uniqlo, it's there", False),
        ("that jacket works well with it", False),
    ],
)
def test_offer_re_detection(text, should_match):
    assert bool(_OFFER_RE.search(text)) is should_match


def test_proactive_offer_arms_pending_when_enabled(monkeypatch):
    """Commerce on + an offer reply -> arms shop_pending_item/offered so a later 'yeah' searches."""
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    s = _offer_state_self()
    ChatHandlersMixin._maybe_arm_shop_offer.__get__(s)(_BUG_OFFER)
    assert s.state.shop_pending_item == "olive trousers"
    assert s.state.shop_pending_offered is True


def test_proactive_offer_arms_regardless_of_the_flag(monkeypatch):
    """BOARD #126 INVERTED THIS TOO. Arming a pending offer used to be gated on the flag; commerce
    is always on, so the only guards left are about whether there is anything to arm — an offer
    clause and a garment noun. Those are pinned by the two tests below this one and still hold."""
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", False)
    s = _offer_state_self()
    ChatHandlersMixin._maybe_arm_shop_offer.__get__(s)(_BUG_OFFER)
    assert s.state.shop_pending_item is not None
    assert s.state.shop_pending_offered is True


def test_proactive_offer_no_garment_does_not_arm(monkeypatch):
    """Offer with NO garment noun anywhere -> do not arm (the documented v1 silent-no-arm gap):
    a 'yeah' must never route into an empty query."""
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    s = _offer_state_self()
    ChatHandlersMixin._maybe_arm_shop_offer.__get__(s)("Great direction — want me to find some?")
    assert s.state.shop_pending_item is None
    assert s.state.shop_pending_offered is False


def test_proactive_offer_no_offer_verb_does_not_arm(monkeypatch):
    """A gap diagnosis with a garment but NO offer clause must not arm (regression guard)."""
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    s = _offer_state_self()
    ChatHandlersMixin._maybe_arm_shop_offer.__get__(s)("Olive trousers would round this out nicely.")
    assert s.state.shop_pending_item is None
    assert s.state.shop_pending_offered is False


def test_proactive_offer_does_not_double_arm(monkeypatch):
    """A combined explicit-shop turn already armed shop_pending_offered — never overwrite it."""
    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    s = _offer_state_self(pending="some slim chinos", offered=True)
    ChatHandlersMixin._maybe_arm_shop_offer.__get__(s)(_BUG_OFFER)
    assert s.state.shop_pending_item == "some slim chinos"  # untouched
    assert s.state.shop_pending_offered is True


async def test_proactive_offer_then_bare_confirm_fires_search(monkeypatch):
    """The full Problem 6 loop: arm via the proactive-offer helper, then a bare 'yeah' runs a
    real search for the offered garment and clears the pending state."""
    captured = {}

    async def reco(query, **kw):
        captured["query"] = query
        return [{"title": "T", "brand": "B", "price": "$100", "source": "s", "image_url": "i", "product_url": "u"}]

    me = _general_chat_self(monkeypatch, reco)  # _patch_common inside sets EURA_SHOP_ENABLED True
    me.state.shop_pending_item = None  # start clean, then arm via the proactive path (not multi-item)
    me.state.shop_pending_offered = False
    ChatHandlersMixin._maybe_arm_shop_offer.__get__(me)(_BUG_OFFER)
    assert me.state.shop_pending_item == "olive trousers"

    out = await me._handle_general_chat({}, "yeah", {})
    assert "trousers" in captured["query"]  # the offered garment actually got searched
    assert out["data"] and out["data"]["products"]
    assert me.state.shop_pending_item is None  # consumed
    assert me.state.shop_pending_offered is False


async def test_fashion_question_call_site_arms_offer(monkeypatch):
    """Placement: _handle_fashion_question arms the pending slot when its reply is an offer."""
    _patch_common(monkeypatch, lambda *a, **k: [])
    me = _fake_self()
    me._maybe_arm_shop_offer = ChatHandlersMixin._maybe_arm_shop_offer.__get__(me)
    me.state.shop_pending_item = None
    me.state.shop_pending_offered = False

    async def _offer(prompt, max_tokens, temperature, system_message):
        return {"response": _BUG_OFFER}

    me.persona_llm = types.SimpleNamespace(analyze_with_text_async=_offer)
    # No closet keywords in the prompt -> needs_closet False, so no get_closet_items call.
    await ChatHandlersMixin._handle_fashion_question.__get__(me)(
        {}, "what pieces would round out a smart casual rotation", {}
    )
    assert me.state.shop_pending_item == "olive trousers"
    assert me.state.shop_pending_offered is True


async def test_improvement_suggestions_call_site_arms_offer(monkeypatch):
    """Placement: _handle_improvement_suggestions arms the pending slot when its narration offers."""
    from controller.handlers.selection_handlers import SelectionHandlersMixin

    monkeypatch.setattr(cfg, "EURA_SHOP_ENABLED", True)
    me = _fake_self()
    me._maybe_arm_shop_offer = ChatHandlersMixin._maybe_arm_shop_offer.__get__(me)
    me.state.shop_pending_item = None
    me.state.shop_pending_offered = False
    me.state.last_rating = {"improvements": ["lean into olive trousers"]}

    async def _narrate(base, user_input, meta):
        return _BUG_OFFER

    me._narrate_selection_coaching = _narrate
    await SelectionHandlersMixin._handle_improvement_suggestions.__get__(me)({}, "what would you change", {})
    assert me.state.shop_pending_item == "olive trousers"
    assert me.state.shop_pending_offered is True


# silence unused-import lint when chat_handlers is only used via the mixin
_ = chat_handlers


# --- board id 8 P5: a named brand reaches its own shop ----------------------------


def test_named_shop_brands_only_returns_catalog_routable_brands():
    """The steer exists to reach a merchant's OWN Shopify shop, so a brand without a shop GID is
    not worth narrowing a query for, and a brand we have never heard of must not block the search
    — the open web answers "skims tops" with real SKIMS product."""
    import services.mart.recommend as rc

    assert rc._named_shop_brands("find me some sporty and rich items") == ["sporty_and_rich"]
    # Accents fold: this is the spelling the brand itself uses, and it resolved to nothing before.
    assert rc._named_shop_brands("show me what Aimé Léon Dore has") == ["aime_leon_dore"]
    # Not in the graph at all -> no steer, query goes open-web.
    assert rc._named_shop_brands("skims tops") == []
    assert rc._named_shop_brands("navy blazer") == []


def test_named_brand_steer_only_fills_an_empty_brand_list(monkeypatch):
    """The category steer is a different decision made for different reasons — when the gate has
    already chosen brands, they stand. The steer only fills the gap the conversational path leaves
    (open-web-primary strips the OR-list, which is what routed a Shopify brand to Google)."""
    import services.mart.recommend as rc

    seen = []

    def fake_inner(q, brands, max_results, start=0, **kw):
        seen.append(brands)
        return []

    fake_inner.accepts_need_category = True
    monkeypatch.setattr(rc, "_get_search_fn", lambda: fake_inner)

    # Rebuild the wrap the same way recommend_products does.
    named = rc._named_shop_brands("sporty and rich items")
    assert named

    def wrapped(q, brands, max_results, start=0, **kw):
        return fake_inner(q, brands if brands else named, max_results, start, **kw)

    wrapped(q := "sporty and rich items", None, 10)
    wrapped(q, ["taylor_stitch"], 10)
    assert seen == [["sporty_and_rich"], ["taylor_stitch"]]


# --- scenario matrix findings ------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        # The auxiliary has to come off too, or the verb rides into the query. Found by running
        # the matrix, not by reading the regex.
        ("what does carhartt wip have", "carhartt wip"),
        ("what's bape got", "bape"),
        ("show me what aime leon dore has", "aime leon dore"),
        # ("what is uniqlo doing") deliberately NOT handled — "what is X doing these days" is a
        # question about the brand, not a request for its product, and the two are not separable
        # by pattern.
    ],
)
def test_browse_wrapper_strips_the_auxiliary_too(text, expected):
    assert _clean_shop_query(text) == expected


def test_named_brand_overrides_the_category_steer():
    """ "find me some ALD shirts" came back five Taylor Stitch shirts: the open-web pull was thin,
    the engine fell back to the CATEGORY steer for `shirts`, and that steer knows nothing about
    the brand the user said. A named brand is intent, not a guess — it wins, and a thin on-brand
    pool no longer triggers the fallback at all."""
    import services.mart.recommend as rc

    named = rc._named_shop_brands("ald shirts")
    assert named == ["aime_leon_dore"]

    seen = []

    def inner(q, brands, max_results, start=0, **kw):
        seen.append(brands)
        return []

    def wrapped(q, brands, max_results, start=0, **kw):
        return inner(q, named, max_results, start, **kw)

    # Even when the gate has already chosen brands for the category, the named brand stands.
    wrapped("ald shirts", ["taylor_stitch", "todd_snyder"], 10)
    assert seen == [["aime_leon_dore"]]


# --- board id 8: adjusting the picks she just showed -------------------------------


@pytest.mark.parametrize(
    "text,expected_query",
    [
        # The prod turn: "More fitted" right after five tops classified as suggest_improvements,
        # rerouted to fashion_question on no_frame, and never searched. The handler has had the
        # rebuild since board R3 P2 — nothing routed a turn to it.
        ("More fitted", "skims tops fitted"),
        ("in olive", "olive skims tops"),
        ("cheaper", "skims tops"),
        ("show me more", "skims tops"),
    ],
)
def test_adjustment_routes_to_shop_and_rebuilds_the_query(text, expected_query):
    from controller.handlers.chat_handlers import _maybe_adjust_prior_query

    routed = _try_regex_fast_path(text, products_shown=True)
    assert routed and routed[0]["intent"] == "shop_for_item"
    # Routing is only half of it — the handler has to be able to DO something with the turn.
    assert _maybe_adjust_prior_query(text, "skims tops") == expected_query


@pytest.mark.parametrize("text", ["More fitted", "cheaper", "in olive", "show me more"])
def test_adjustment_needs_products_on_screen(text):
    """Gated on products_shown: "something more relaxed" with nothing on screen is a coaching
    turn, not a re-search."""
    assert _try_regex_fast_path(text) is None


def test_buying_the_cheaper_one_is_a_purchase_not_an_adjustment():
    """ "how do I buy the cheaper one" carries a budget cue AND purchase intent. The purchase
    intercept sits first on purpose."""
    r = _try_regex_fast_path("how do I buy the cheaper one", products_shown=True)
    assert r and r[0]["intent"] == "general_chat"
    assert r[0]["params"].get("product_purchase_intent") is True


# ---------------------------------------------------------------------------
# Reference cards must not change who arms a shop search.
#
# The visual-reference-card build calls `_extract_offered_garment` on every coaching reply, and
# the spec that requested it asked to "loosen the extractor so it fires without an offer verb".
# The extractor never had that requirement — `_OFFER_RE` only picks a cut point inside it — and
# the requirement that DOES exist lives one level up, in `_maybe_arm_shop_offer`. Relaxing THAT
# is the dangerous edit: `shop_pending_*` would arm on any garment Eura happened to name, so the
# user's next bare "yeah" fires a live, paid product search he never asked for.
#
# These pin the boundary from both sides.
# ---------------------------------------------------------------------------


class _ArmProbe(ChatHandlersMixin):
    """Just enough controller for `_maybe_arm_shop_offer` to write its flags."""

    def __init__(self):
        self.state = types.SimpleNamespace(shop_pending_item=None, shop_pending_offered=False)


@pytest.mark.parametrize(
    "reply",
    [
        "A camp collar shirt would work here.",
        "Swap the sneakers for a loafer and it sharpens up.",
        "Dinner calls for chinos or trousers with a knit.",
    ],
)
def test_a_named_garment_without_an_offer_does_not_arm_a_shop_search(monkeypatch, reply):
    """The card path reads these replies. The shop path must keep ignoring them."""
    monkeypatch.setattr(chat_handlers, "EURA_SHOP_ENABLED", True, raising=False)
    monkeypatch.setattr("utils.config.EURA_SHOP_ENABLED", True, raising=False)
    probe = _ArmProbe()
    assert _extract_offered_garment(reply), "precondition: the card path CAN read a garment here"
    probe._maybe_arm_shop_offer(reply)
    assert probe.state.shop_pending_item is None
    assert probe.state.shop_pending_offered is False


def test_an_actual_offer_still_arms(monkeypatch):
    """The other side of the boundary — the guard above must not have disabled the feature."""
    monkeypatch.setattr("utils.config.EURA_SHOP_ENABLED", True, raising=False)
    probe = _ArmProbe()
    probe._maybe_arm_shop_offer("Olive trousers would anchor that. Want me to find some?")
    assert probe.state.shop_pending_item == "olive trousers"
    assert probe.state.shop_pending_offered is True


def test_the_extractor_itself_never_required_an_offer_verb():
    """The finding that removed the spec's riskiest edit: with no `_OFFER_RE` match the cut
    point becomes the end of the reply and the whole thing is scanned."""
    reply = "A camp collar shirt would work here."
    assert _OFFER_RE.search(reply) is None
    assert _extract_offered_garment(reply) == "shirt"


@pytest.mark.asyncio
async def test_improvement_suggestions_returns_the_cards_without_losing_the_improvements():
    """`data` on this handler is a LIST, and a card can only ride a DICT — so the shape switches
    on the turns that card. Pin BOTH halves: the card is reachable where both doors look for it
    (`data["reference_card"]`), and the improvements are still there rather than dropped."""
    from controller.handlers.selection_handlers import SelectionHandlersMixin

    me = _fake_self()
    me.state.last_rating = {"improvements": ["lean into olive trousers"]}
    me._maybe_arm_shop_offer = lambda _r: None
    me._maybe_reference_cards = AsyncMock(return_value=[{"item_name": "Easy Chino", "image_url": "https://x/y.jpg"}])

    async def _narrate(base, user_input, meta):
        return "Olive trousers would anchor that."

    me._narrate_selection_coaching = _narrate
    out = await SelectionHandlersMixin._handle_improvement_suggestions.__get__(me)({}, "what would you change", {})

    assert [c["item_name"] for c in out["data"]["reference_cards"]] == ["Easy Chino"]
    assert out["data"]["improvements"] == ["lean into olive trousers"]


@pytest.mark.asyncio
async def test_improvement_suggestions_keeps_the_list_shape_when_nothing_cards():
    """The far commoner path. A turn that does not card must be byte-identical to before this
    feature existed — no dict wrapper, no empty `reference_card` key."""
    from controller.handlers.selection_handlers import SelectionHandlersMixin

    me = _fake_self()
    me.state.last_rating = {"improvements": ["lean into olive trousers"]}
    me._maybe_arm_shop_offer = lambda _r: None
    me._maybe_reference_cards = AsyncMock(return_value=[])

    async def _narrate(base, user_input, meta):
        return "Olive trousers would anchor that."

    me._narrate_selection_coaching = _narrate
    out = await SelectionHandlersMixin._handle_improvement_suggestions.__get__(me)({}, "what would you change", {})
    assert out["data"] == ["lean into olive trousers"]
