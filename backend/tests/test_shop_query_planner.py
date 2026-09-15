"""The shop search planner's deterministic contract — fully offline, fake completer, no LLM.

What is tested is everything that is NOT the model: the literal-constraint guard, the brand
prepend, price stripping, the multi-item cap, and every failure path returning None so the caller
keeps its rules-based query.

Run:  cd backend && pytest tests/test_shop_query_planner.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.query_planner import parse_plan, plan_shop_search, stated_literals


def _raw(queries, **kw):
    return json.dumps({"action": "search", "queries": queries, **kw})


def _q(query, category=""):
    return {"query": query, "category": category}


# --- the literal-constraint guard -------------------------------------------------------------


def test_red_pants_with_a_rugged_taste_anchor_cannot_lose_red():
    """recommend.py's own record: "Find me red pants" once came back as rugged workwear because an
    inference outranked a fact. A plan that drops the stated colour is refused whole."""
    plan, reason = parse_plan(_raw([_q("rugged canvas work pants", "trousers")]), "find me red pants")
    assert plan is None and reason == "literal_dropped:colour:red"

    plan, reason = parse_plan(_raw([_q("red canvas work pants", "trousers")]), "find me red pants")
    assert plan is not None and plan.queries[0].query == "red canvas work pants"


def test_material_and_fit_words_are_literals_too():
    plan, reason = parse_plan(_raw([_q("chinos", "trousers")]), "find me relaxed linen chinos")
    assert plan is None and reason.startswith("literal_dropped:")
    plan, _ = parse_plan(_raw([_q("relaxed linen chinos", "trousers")]), "find me relaxed linen chinos")
    assert plan is not None


def test_a_named_brand_the_plan_left_out_is_prepended_not_refused():
    plan, reason = parse_plan(_raw([_q("straight leg trousers", "trousers")]), "find me zara pants")
    assert reason == "none"
    assert plan.queries[0].query.lower().startswith("zara")


def test_budget_talk_is_never_a_brand_literal():
    """Live holdout run: "Budget's 300" was detected as a brand and the query became
    "Budget insulated ski jacket"."""
    lit = stated_literals("Heading to Aspen for a ski trip, what jacket should I get? Budget's 300")
    assert not any("budget" in b.lower() for b in lit["brand"])
    plan, _ = parse_plan(
        _raw([_q("insulated ski jacket", "jacket")]),
        "Heading to Aspen for a ski trip, what jacket should I get? Budget's 300",
    )
    assert plan.queries[0].query == "insulated ski jacket"


def test_a_negated_fit_word_is_not_a_literal():
    lit = stated_literals("Look for slim black jeans that aren't skinny")
    assert "slim" in lit["fit"] and "skinny" not in lit["fit"]
    plan, reason = parse_plan(_raw([_q("slim black jeans", "jeans")]), "Look for slim black jeans that aren't skinny")
    assert reason == "none" and plan.queries[0].query == "slim black jeans"


def test_the_rules_query_is_not_shown_to_the_planner():
    from services.mart.query_planner import build_prompt

    assert "nice sweater" not in build_prompt("first date in NYC, find me a nice top", current_query="nice sweater")


def test_stated_literals_reads_what_the_user_said():
    lit = stated_literals("find me slim black wool trousers from zara")
    assert "black" in lit["colour"] and "wool" in lit["material"] and "slim" in lit["fit"]
    assert any("zara" in b.lower() for b in lit["brand"])


# --- query hygiene ------------------------------------------------------------------------------


def test_price_and_gender_tokens_never_reach_the_query():
    plan, _ = parse_plan(_raw([_q("mens insulated ski jacket under $300", "jacket")]), "aspen ski trip, budget's 300")
    assert plan.queries[0].query == "insulated ski jacket"


def test_a_single_item_ask_gets_one_query_even_if_the_model_writes_three():
    raw = _raw([_q("navy blazer", "blazer"), _q("navy sport coat", "blazer"), _q("unstructured blazer", "blazer")])
    plan, _ = parse_plan(raw, "find me a navy blazer")
    assert [q.query for q in plan.queries] == ["navy blazer"]


def test_a_two_item_ask_keeps_both_queries():
    raw = _raw([_q("linen camp collar shirt", "shirt"), _q("linen shorts", "shorts")])
    plan, _ = parse_plan(raw, "find me a shirt and shorts for cancun, 100 total")
    assert [q.query for q in plan.queries] == ["linen camp collar shirt", "linen shorts"]


def test_a_broad_ask_with_distinct_categories_keeps_up_to_three():
    raw = _raw([_q("hiking pants", "trousers"), _q("trail running shoes", "shoes"), _q("fleece jacket", "jacket")])
    plan, _ = parse_plan(raw, "can you find me some hiking stuff")
    assert len(plan.queries) == 3


def test_kids_audience_and_interpretation_ride_along():
    raw = _raw(
        [_q("boys rain jacket", "jacket")], audience="kids", interpretation="kid's jacket", category_changed=False
    )
    plan, _ = parse_plan(raw, "find me a jacket for my 6 year old son")
    assert plan.audience == "kids" and plan.interpretation == "kid's jacket"


def test_clarify_needs_a_question():
    plan, reason = parse_plan(json.dumps({"action": "clarify"}), "find me something")
    assert plan is None and reason == "clarify_without_question"
    plan, _ = parse_plan(json.dumps({"action": "clarify", "clarify_question": "For what?"}), "find me something")
    assert plan.action == "clarify" and plan.clarify_question == "For what?"


# --- failure paths: always None, caller keeps its query -----------------------------------------


@pytest.mark.asyncio
async def test_bad_json_returns_none():
    async def _bad(system, user, timeout):
        return "not json"

    assert await plan_shop_search("find me a jacket", timeout=1.0, completer=_bad) is None


@pytest.mark.asyncio
async def test_timeout_returns_none():
    async def _slow(system, user, timeout):
        await asyncio.sleep(1.0)
        return _raw([_q("jacket")])

    assert await plan_shop_search("find me a jacket", timeout=0.05, completer=_slow) is None


@pytest.mark.asyncio
async def test_empty_queries_return_none():
    async def _empty(system, user, timeout):
        return _raw([])

    assert await plan_shop_search("find me a jacket", timeout=1.0, completer=_empty) is None


@pytest.mark.asyncio
async def test_prompt_carries_context_and_never_a_budget_field():
    seen = {}

    async def _capture(system, user, timeout):
        seen["user"] = user
        return _raw([_q("insulated ski jacket", "jacket")])

    plan = await plan_shop_search(
        "heading to aspen for a ski trip, what jacket should I get",
        timeout=1.0,
        completer=_capture,
        current_query="jacket",
        location="denver",
        season="winter",
        taste_anchor="clean, tailored",
    )
    assert plan.queries[0].query == "insulated ski jacket"
    assert "Lives in: denver" in seen["user"] and "Season: winter" in seen["user"]
    assert "budget" not in seen["user"].lower()


# --- when the planner runs, and what it may not add ---------------------------------------------


@pytest.mark.parametrize(
    "utterance,rules_query,has_prior,plans",
    [
        # Plain asks: the rules query already says it (first live holdout run: unchanged queries,
        # +0.9s voice time to first word).
        ("Look for a navy blazer under 200", "navy blazer", False, False),
        ("Find me a Patagonia fleece", "patagonia fleece", False, False),
        ("find me a watch under 200", "watch", False, False),
        ("Can you find me Nike running shorts", "nike running shorts", False, False),
        # Context the rules drop.
        ("Heading to Aspen for a ski trip, what jacket should I get? Budget's 300", "jacket", False, True),
        ("I have a wedding in Napa in October, find me something to wear under $250", "", False, True),
        ("find me something i can wear from the gym to brunch", "something to wear", False, True),
        ("Starting a tech job in SF next week, find me a few work shirts", "work shirts", False, True),
        ("find me a jacket for my 6 year old son", "jacket", False, True),
        ("find me a shirt and some slim chinos", "shirt", False, True),
        # A follow-up plans only when there is a live prior search to refine.
        ("show me more", "white sneakers", True, True),
        ("show me more", "white sneakers", False, False),
    ],
)
def test_the_planner_runs_only_where_the_ask_carries_context(utterance, rules_query, has_prior, plans):
    from services.mart.query_planner import planning_reason

    assert bool(planning_reason(utterance, rules_query, has_prior=has_prior)) is plans


def test_a_model_copied_off_the_cards_is_refused():
    """Live holdout run: "show me more" after white sneakers searched "Air Force 1 Triple White"."""
    seen = ['Men\'s Air Jordan 1 Mid "Triple White"', "Air Force 1 07 Triple White"]
    raw = _raw([_q("Air Force 1 Triple White sneakers", "sneakers"), _q("minimal white leather sneakers", "sneakers")])
    plan, reason = parse_plan(raw, "show me more", allowed_brand_text="white sneakers", seen_titles=seen)
    assert [q.query for q in plan.queries] == ["minimal white leather sneakers"]


def test_a_brand_the_user_never_named_is_refused():
    plan, reason = parse_plan(_raw([_q("nike running shorts", "shorts")]), "find me running shorts for the gym")
    assert plan is None and reason.startswith("literal_dropped:invented_brand")


def test_a_capitalised_first_word_is_not_a_brand():
    plan, reason = parse_plan(_raw([_q("Insulated ski jacket", "jacket")]), "heading to aspen for a ski trip")
    assert reason == "none"


@pytest.mark.asyncio
async def test_one_planner_client_is_reused_per_event_loop(monkeypatch):
    """A fresh client per call paid a TLS handshake each turn: p90 2.44s vs 1.25s reused, on the box."""
    from services.llm import model_router
    from services.mart import query_planner as qp

    built = []
    monkeypatch.setattr(model_router, "get_client", lambda task, timeout=None: built.append(task) or object())
    monkeypatch.setattr(qp, "_CLIENTS", {})
    first, second = qp._client(), qp._client()
    assert first is second and built == ["shop_query_planning"]


def test_two_named_brands_each_stay_with_their_own_item():
    """Pre-PR review: the Taylor Stitch brand was prepended onto the Patagonia shorts query."""
    raw = _raw([_q("taylor stitch oxford shirt", "shirt"), _q("patagonia baggies shorts", "shorts")])
    plan, reason = parse_plan(raw, "find me a Taylor Stitch shirt and Patagonia shorts")
    assert reason == "none"
    assert [q.query for q in plan.queries] == ["taylor stitch oxford shirt", "patagonia baggies shorts"]


def test_brand_literals_are_deduped_case_insensitively():
    lit = stated_literals("find me a Taylor Stitch shirt and Patagonia shorts")
    assert len(lit["brand"]) == 2 and len({b.lower() for b in lit["brand"]}) == 2
