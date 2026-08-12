"""Wiring: the need's category has to survive the whole path or the taxonomy filter is dead.

The engine calls search_fn with five positional args and no category. If that call site does
not forward `need_category`, everything upstream still works — the Catalog engine just sends
no taxonomy filter, silently reverting to the substitution behaviour the filter exists to
prevent. Nothing would fail. These tests are the only thing that would notice.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.engine import _call_search
from services.mart.harness.specs import ProductSpec


def _spec(category="boots"):
    return ProductSpec(spec_id="gen_boots_0", query="suede chelsea boots", intent="vouched", category=category)


def test_legacy_five_arg_search_fn_is_called_without_need_category():
    """default_search_fn, every frozen fixture and every test double has this signature. An
    extra kwarg would TypeError — so the capability must be opt-in, not assumed."""
    seen = {}

    def legacy(query, brands, max_results, start, max_price=None):
        seen.update(query=query, max_price=max_price)
        return [{"title": "row"}]

    assert _call_search(legacy, "q", None, 10, 0, 100.0, _spec()) == [{"title": "row"}]
    assert seen == {"query": "q", "max_price": 100.0}


def test_capable_search_fn_receives_the_spec_category():
    seen = {}

    def capable(query, brands, max_results, start, max_price=None, *, need_category=None):
        seen["need_category"] = need_category
        return []

    capable.accepts_need_category = True
    _call_search(capable, "q", None, 10, 0, None, _spec("boots"))
    assert seen["need_category"] == "boots"


def test_empty_spec_category_becomes_none_not_empty_string():
    """taxonomy_ids_for('') and taxonomy_ids_for(None) both return [], but None is the honest
    signal for 'this spec has no category' — an empty string reads as a lookup miss."""
    seen = {}

    def capable(query, brands, max_results, start, max_price=None, *, need_category=None):
        seen["need_category"] = need_category
        return []

    capable.accepts_need_category = True
    _call_search(capable, "q", None, 10, 0, None, _spec(""))
    assert seen["need_category"] is None


def test_factory_search_fn_advertises_the_capability(monkeypatch):
    """The marker is what makes the engine forward the category. Losing it silently disables
    the taxonomy filter — no error, no failing test, just the old substitution behaviour."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "serpapi")
    from services.mart.retrieval import get_search_fn

    assert getattr(get_search_fn(), "accepts_need_category", False) is True


def test_local_index_wrapper_inherits_the_capability():
    """augment_search_fn forwards **kwargs, but engine._call_search only SENDS the kwarg to a
    fn that advertises it. Without inheritance the capability vanishes whenever the local
    index is on — which is the configuration prod actually runs."""
    from services.shopify.feed_hook import augment_search_fn

    def capable(query, brands, max_results, start, max_price=None, *, need_category=None):
        return []

    capable.accepts_need_category = True
    wrapped = augment_search_fn(capable, _spec(), policy="alternate")
    assert getattr(wrapped, "accepts_need_category", False) is True


def test_local_index_wrapper_does_not_invent_the_capability():
    """Wrapping a legacy fn must NOT advertise a capability the inner fn lacks — that would
    TypeError on the inner call."""
    from services.shopify.feed_hook import augment_search_fn

    def legacy(query, brands, max_results, start, max_price=None):
        return []

    wrapped = augment_search_fn(legacy, _spec(), policy="alternate")
    assert getattr(wrapped, "accepts_need_category", False) is False


# --- BGX: the widening flag, COMPOSED end to end ----------------------------------------------
#
# The two halves are covered separately — test_mart_harness pins engine -> search_fn, and
# test_retrieval_factory pins factory -> retriever. Neither pins them TOGETHER, and that is the
# exact drift class `router._graph_row`'s note warns about: two fakes agreeing with each other
# while the composed real path resolves nothing. These run the genuine engine, the genuine factory
# closure and the genuine CatalogRetriever, faking only the network at the client.


def _tier2_rows(n: int) -> list[dict]:
    return [
        {
            "title": f"Pleated Wool Trouser {i}",
            "variants": [
                {
                    "price": {"amount": "120.00", "currencyCode": "USD"},
                    "url": f"https://shop{i}.myshopify.com/p",
                    "seller": {"url": f"https://shop{i}.myshopify.com"},
                }
            ],
        }
        for i in range(n)
    ]


def _trouser_spec():
    from services.mart.harness.specs import ProductSpec

    return ProductSpec(
        spec_id="v_trousers",
        query="pleated wool trousers",
        category="trousers",
        intent="vouched",
        constraints={"budget_max": 300, "currency": "USD"},
        user_context={"taste_identity": "minimalist, refined"},
    )


def _wire(monkeypatch, client, serp):
    """The real factory closure over a real CatalogRetriever with a faked client + SerpAPI."""
    import utils.config as cfg
    from services.mart.retrieval import factory
    from services.mart.retrieval.catalog_retriever import CatalogRetriever

    monkeypatch.setattr(cfg, "EURA_CATALOG_TIER2_UNGATED", True, raising=False)
    retriever = CatalogRetriever(client=client, serpapi=serp)
    monkeypatch.setattr(factory, "get_retriever", lambda **_kw: retriever)
    return retriever, factory.get_search_fn()


def test_the_retrievers_own_branch_b_pre_empts_the_engine_requery(monkeypatch):
    """WHY THE ENGINE REQUERY IS RARE, pinned so the next reader does not mistake `requeried 0 of 7`
    on the BGX drops for a broken mechanism. The retriever broadens to tier 2 on its OWN Branch B
    before returning, so the engine sees a full pool and `_serp_count < requery_below` is never
    true. The requery is the floor UNDER the retriever's waterfall, not a parallel path."""
    from services.mart.harness.engine import run_spec_through_engine

    calls: list = []

    class _Client:
        throttled = 0

        def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US"):
            calls.append("gated" if shops else "ungated")
            return [] if shops else _tier2_rows(4)

    class _Serp:
        def __init__(self):
            self.n = 0

        def search(self, *a, **kw):
            self.n += 1
            return []

    serp = _Serp()
    retriever, search_fn = _wire(monkeypatch, _Client(), serp)
    counters: dict = {}
    out = run_spec_through_engine(_trouser_spec(), "brand_gate_filtered", search_fn, counters=counters)

    assert calls == ["gated", "ungated"], f"retriever should broaden internally: {calls}"
    assert "gate_open_fallback" not in counters, "a full pool must not trigger the engine requery"
    assert retriever.stats["widening_calls"] == 0
    assert out and all(p.catalog_tier == 2 for p in out)


def test_widening_reaches_ungated_shopify_through_the_real_engine_factory_retriever_chain(monkeypatch):
    """The composed proof of ee8ab399. With the retriever's whole waterfall exhausted (gated empty,
    its own tier 2 empty, SerpAPI empty) the engine fires the open requery — and that requery must
    arrive at the Catalog client as an UNGATED call CARRYING THE NEED'S TAXONOMY. Before the fix it
    arrived with `need_category=None`, `_tier2` returned before calling, and the pull went to the
    open web instead."""
    from services.mart.harness.engine import run_spec_through_engine

    calls: list = []

    class _Client:
        throttled = 0

        def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US"):
            calls.append({"shops": "gated" if shops else "ungated", "taxonomy_ids": taxonomy_ids})
            # Calls 1 (gated) and 2 (the retriever's own Branch B tier 2) come back empty, so the
            # need genuinely exhausts. Call 3 is the engine's widening pull.
            return _tier2_rows(4) if len(calls) >= 3 else []

    class _Serp:
        def __init__(self):
            self.n = 0

        def search(self, *a, **kw):
            self.n += 1
            return []

    serp = _Serp()
    retriever, search_fn = _wire(monkeypatch, _Client(), serp)
    counters: dict = {}
    out = run_spec_through_engine(_trouser_spec(), "brand_gate_filtered", search_fn, counters=counters)

    assert counters.get("brand_gate", {}).get("selected"), "the gate must steer or no requery can fire"
    assert counters["gate_open_fallback"]["requeried"] is True
    assert [c["shops"] for c in calls] == ["gated", "ungated", "ungated"], f"{calls}"
    assert calls[2]["taxonomy_ids"], "THE BUG: the widening call reached Catalog with no taxonomy filter"
    assert serp.n == 1, "SerpAPI is reached once, on the need's own exhausted Branch B — not by the widening pull"
    assert out and all(p.catalog_tier == 2 for p in out)

    # The counter hygiene, on the composed path rather than against a fake retriever.
    assert retriever.stats["widening_calls"] == 1
    assert retriever.stats["widening_served_tier2"] == 1
    assert retriever.stats["needs"] == 1, "the widening pull must not be counted as a second need"
    assert retriever.stats_summary()["fallback_rate_pct"] == 100.0, "one need, tier-3-exhausted: unchanged by widening"
