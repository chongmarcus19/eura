"""A need's price ceiling reaches the SEARCH, not just the post-fetch filter.

Measured 2026-09-16 on a real account: 4 of 8 needs fetched 9-12 products each and the constraint
filter dropped every one for being over the ceiling, so the drop shipped 4/8. The ceilings were
sound and the products existed — we just never asked either engine for in-budget rows. Live probe
of the same knitwear need ($150): unfiltered returned $188-$295 crewnecks; with `price.max` it
returned six merino crewnecks between $46 and $138.

What is pinned here:
  1. the mart feed and the conversational shop path both cap the search at the ceiling
  2. the frozen A/B configs do NOT (their recorded baselines must not move)
  3. the ceiling reaches the Catalog call and the SerpAPI call
  4. a ceiling that came from a price STEP is not treated as a number the user stated

Run:  cd backend && pytest tests/test_budget_at_source.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.mart.recommend as rec
from services.mart.harness.engine import resolve_config, run_spec_through_engine
from services.mart.harness.specs import ProductSpec
from services.mart.mart_factory import MART_CONFIG
from services.mart.retrieval.catalog_retriever import CatalogRetriever


def _spec(budget_max=150.0, **constraints):
    return ProductSpec(
        spec_id="n1",
        query="merino wool crewneck sweater",
        intent="vouched",
        category="knitwear",
        constraints={"budget_max": budget_max, **constraints},
        user_context={"gender": "men", "taste_identity": "classic, minimalist"},
    )


def test_the_shipping_configs_cap_the_search_and_the_frozen_arms_do_not():
    assert resolve_config(MART_CONFIG).budget_cap is True, "the mart feed"
    assert rec._ship_config().budget_cap is True, "the conversational shop path"
    assert rec._openweb_config(15).budget_cap is True, "the shop's open-web primary call"
    for frozen in ("brand_gate_filtered", "brand_gate_filtered_sourced", "raw_serpapi"):
        assert resolve_config(frozen).budget_cap is False, f"{frozen} is a frozen A/B arm"


def test_the_ceiling_reaches_the_search_function():
    sent = {}

    def _search(query, brands, max_results, start, max_price=None):
        sent["max_price"] = max_price
        return []

    run_spec_through_engine(_spec(), MART_CONFIG, _search)
    assert sent["max_price"] == 150.0


def test_an_uncapped_config_still_searches_without_a_ceiling():
    sent = {}

    def _search(query, brands, max_results, start, max_price=None):
        sent["max_price"] = max_price
        return []

    run_spec_through_engine(_spec(), "brand_gate_filtered_sourced", _search)
    assert sent["max_price"] is None


def test_the_retriever_hands_the_ceiling_to_catalog_and_to_serpapi(monkeypatch):
    """Both legs, because a need that Catalog cannot serve falls through to the open web and the
    ceiling has to survive the hop.

    The tier-2 flag is forced ON rather than inherited: it is set in prod and in `backend/.env` but
    defaults OFF, so a test that relies on the ambient value passes locally and fails in CI — which
    is exactly what this test did on its first run."""
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_CATALOG_TIER2_UNGATED", True, raising=False)
    calls = {"catalog": [], "serp": []}

    class _Client:
        def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None):
            calls["catalog"].append(max_price)
            return []

    class _Serp:
        def search(self, query, brands, max_results, start, max_price=None, *, need_category=None):
            calls["serp"].append(max_price)
            return []

    r = CatalogRetriever(client=_Client(), serpapi=_Serp())
    r.search("merino wool crewneck sweater", None, 10, 0, max_price=150.0, need_category="knitwear")
    assert calls["catalog"] and all(c == 150.0 for c in calls["catalog"]), calls["catalog"]
    assert calls["serp"] and all(s == 150.0 for s in calls["serp"]), calls["serp"]


def test_a_stepped_ceiling_is_not_a_number_the_user_stated():
    """`user_stated` switches off the constraint backfill's aspirational stretch. A "too expensive"
    nudge moves the ceiling but is not a figure the user gave, and labelling it that way left needs
    EMPTY rather than one notch over budget."""
    from services.mart.harness.need_generator import _price_steps

    assert _price_steps({"price_steps": {"": 1}}, "knitwear") == 1, "a global step reaches every category"

    from services.mart.harness.engine import _backfill_price_cap

    assert _backfill_price_cap(150.0, source="stepped") == 300.0, "a stepped ceiling may stretch"
    assert _backfill_price_cap(150.0, source="user_stated") == 150.0, "a stated number stays a hard line"


def test_a_step_alone_labels_the_ceiling_stepped_and_a_stated_cap_still_wins():
    """End to end through the generator: "too expensive" (a price step) must not masquerade as a
    figure the user gave. The account that shipped 4/8 had `price_steps: {"": 1}` and no stated
    ceiling at all, and every one of its needs came out labelled `user_stated`."""
    import asyncio

    from services.mart.harness.need_generator import generate_needs

    class _G:
        brands: dict = {}

    async def _c(_p):
        return '[{"category":"boots","query":"leather boots","origin":"affinity","rationale":"r"}]'

    stepped = asyncio.run(
        generate_needs(
            {"gender": "men", "taste_identity": "rugged", "price_steps": {"": 1}}, completer=_c, graph=_G(), n=1
        )
    )
    assert stepped[0].constraints.get("budget_ceiling_source") == "stepped"

    both = asyncio.run(
        generate_needs(
            {"gender": "men", "taste_identity": "rugged", "price_steps": {"": 1}, "budget_ceilings": {"": 100.0}},
            completer=_c,
            graph=_G(),
            n=1,
        )
    )
    assert both[0].constraints["budget_ceiling_source"] == "user_stated", "a stated number still governs"
