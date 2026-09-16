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

        def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None):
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

    # SHAPE, NOT COUNT. The invariant is "the retriever broadens internally, so the engine never
    # requeries" — gated attempts first, then exactly one ungated broaden. The number of gated
    # attempts is not the claim: a zero under a LEAF taxonomy filter is now retried at the parent
    # before broadening (EURA_CATALOG_TAXONOMY_PARENT_RETRY), because Champion's own shop returns
    # 0 for ['aa-1-13-14'] and 10 for ['aa-1-13'] and was being lost to the ungated merch lane.
    assert calls[-1] == "ungated", f"retriever should broaden internally: {calls}"
    assert set(calls[:-1]) <= {"gated"}, f"only gated attempts precede the broaden: {calls}"
    assert calls.count("ungated") == 1, f"broadening happens once: {calls}"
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

        def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None):
            calls.append({"shops": "gated" if shops else "ungated", "taxonomy_ids": taxonomy_ids})
            # KEYED ON THE LANE, NOT THE CALL INDEX. Every gated attempt is empty (so the need
            # genuinely exhausts) and the FIRST ungated call — the retriever's own Branch B tier 2
            # — is empty too; the second ungated call is the engine's widening pull, which is the
            # one this test is about. Indexing on len(calls) coupled the fake to how many gated
            # attempts the retriever makes, and the taxonomy parent retry added one.
            if shops:
                return []
            ungated = sum(1 for c in calls if c["shops"] == "ungated")
            return _tier2_rows(4) if ungated >= 2 else []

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
    lanes = [c["shops"] for c in calls]
    assert lanes.count("ungated") == 2, f"tier 2 then the widening pull: {calls}"
    assert set(lanes[: lanes.index("ungated")]) <= {"gated"}, f"gated attempts come first: {calls}"
    widening = [c for c in calls if c["shops"] == "ungated"][-1]
    assert widening["taxonomy_ids"], "THE BUG: the widening call reached Catalog with no taxonomy filter"
    assert serp.n == 1, "SerpAPI is reached once, on the need's own exhausted Branch B — not by the widening pull"
    assert out and all(p.catalog_tier == 2 for p in out)

    # The counter hygiene, on the composed path rather than against a fake retriever.
    assert retriever.stats["widening_calls"] == 1
    assert retriever.stats["widening_served_tier2"] == 1
    assert retriever.stats["needs"] == 1, "the widening pull must not be counted as a second need"
    assert retriever.stats_summary()["fallback_rate_pct"] == 100.0, "one need, tier-3-exhausted: unchanged by widening"


# --- board 26/27: the account gender reaches the Catalog wire ------------------------------


class _NoSerp:
    """SerpAPI stub for the gender tests: it must never be the thing that served, and a bare
    counter here is enough to say so."""

    def __init__(self):
        self.n = 0

    def search(self, *a, **kw):
        self.n += 1
        return []


def _gendered_spec(gender, query="pleated wool trousers"):
    from services.mart.harness.specs import ProductSpec

    return ProductSpec(
        spec_id="v_trousers",
        query=query,
        category="trousers",
        intent="vouched",
        constraints={"budget_max": 300, "currency": "USD"},
        user_context={"taste_identity": "minimalist, refined", "gender": gender},
    )


def test_a_womens_account_reaches_the_catalog_client_as_female(monkeypatch):
    """THE COMPOSED PROOF for the gender slice, through the real engine -> factory -> retriever
    chain rather than against the client alone.

    Account gender already reached `engine._gender(spec)` before piece one and stopped there:
    `Target gender` was hardcoded to `male`, so every Catalog call on a women's feed — gated tier 1
    AND ungated tier 2 — came back male-filtered. Not thin, WRONG, and silently so.

    THIS ASSERTION HAS NOW HELD THREE DIFFERENT MEANINGS, which is worth recording because it ends
    at the value it started from:

      1. `["gated", "ungated"]` — a women's account took a tier-1 call steered by MEN'S brands with
         a female filter on top. It could only ever return nothing.
      2. `["ungated"]` (board 73) — the gender filter existed and no women's rows did, so the gate
         correctly selected NOTHING and she went straight to ungated Catalog. The UNSTEERED state,
         predicted at board 64 before the drop rather than discovered on it.
      3. `["gated", "ungated"]` again (board 92) — steps 3 and 4 authored women's rows, so the gate
         steers her into WOMEN'S brands and tier 1 is reachable for the first time.

    Same call sequence as (1), opposite meaning: the difference is WHOSE brands are in the gate, so
    that is what this asserts rather than the shape of the sequence. The men's contrast stays,
    because a gated call only means something next to a spec whose gate is populated differently."""
    from services.mart.harness.engine import run_spec_through_engine

    def _run(gender):
        calls: list = []

        class _Client:
            throttled = 0

            def search(
                self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None
            ):
                calls.append({"shops": "gated" if shops else "ungated", "gender": gender, "query": query})
                return [] if shops else _tier2_rows(4)

        _, search_fn = _wire(monkeypatch, _Client(), _NoSerp())
        counters: dict = {}
        run_spec_through_engine(_gendered_spec(gender), "brand_gate_filtered", search_fn, counters=counters)
        return calls, counters

    womens, w_counters = _run("women")
    assert womens, "the chain must reach the client at all"
    assert {c["gender"] for c in womens} == {"women"}, f"every call must carry the account gender: {womens}"
    assert "gated" in [c["shops"] for c in womens], f"a women's account must now reach tier 1: {womens}"

    from services.fashion.brand_graph import get_brand_graph

    graph = get_brand_graph()
    steered = [b["brand"] for b in (w_counters.get("brand_gate", {}).get("ranked") or [])]
    assert steered, "the gate must actually steer her somewhere"
    assert all("women" in (graph.brands[b].get("genders") or []) for b in steered), (
        f"a women's account was steered into brands that do not sell to women: {steered}"
    )

    mens, _ = _run("men")
    mens_lanes = [c["shops"] for c in mens]
    assert "gated" in mens_lanes, f"a men's account still gets tier 1: {mens}"
    assert mens_lanes[-1] == "ungated", f"and still broadens after it: {mens}"
    assert {c["gender"] for c in mens} == {"men"}


def test_a_mens_account_now_carries_unisex_and_is_no_longer_byte_identical(monkeypatch):
    """SUPERSEDES `test_a_mens_account_is_byte_identical_to_the_hardcoded_era` (board 69, Marcus).

    That test pinned the no-op claim: `men` mapped to `male`, the literal the hardcode sent, so the
    gender slice was invisible to the shipped product. That claim is now DELIBERATELY false. Marcus
    ruled unisex into both lanes on the grounds that most brands are genuinely unisex, so excluding
    it encoded an assumption that was already mostly wrong.

    It is not a coverage fix and must not be read as one. MEASURED at a fixed limit: 22 of 40 slots
    changed hands across four queries, and a tote query replaced the entire men's set. Zero net rows
    gained — the pool is limit-bound, not gender-bound. The displacement IS the change under review.

    The no-caller default stays men's-only: adjacency and the GID resolver never asked for a gender,
    and widening brand DISCOVERY is a different question from widening a user's feed."""
    from services.mart.harness.engine import run_spec_through_engine
    from services.mart.retrieval.catalog_client import _gender_attribute

    calls: list = []

    class _Client:
        throttled = 0

        def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None):
            calls.append(gender)
            return [] if shops else _tier2_rows(4)

    _, search_fn = _wire(monkeypatch, _Client(), _NoSerp())
    run_spec_through_engine(_gendered_spec("men"), "brand_gate_filtered", search_fn, counters={})

    assert calls and set(calls) == {"men"}, "the engine still speaks men/women; only the wire widened"
    assert _gender_attribute("men") == {"name": "Target gender", "values": ["male", "unisex"]}
    assert _gender_attribute("women") == {"name": "Target gender", "values": ["female", "unisex"]}
    # The no-caller path is NOT widened — that would change brand discovery as a side effect.
    assert _gender_attribute(None) == {"name": "Target gender", "values": ["male"]}


def test_an_explicit_cross_gender_request_wins_over_the_account(monkeypatch):
    """`resolve_query_gender` owns this decision and nothing re-derives it downstream. A woman
    asking for a "men's crewneck" must reach Catalog as MEN — otherwise the filter would contradict
    the query text the same request already carries, and the feed would come back empty rather than
    wrong, which is harder to see."""
    from services.mart.harness.engine import run_spec_through_engine

    calls: list = []

    class _Client:
        throttled = 0

        def search(self, query, *, shops=None, taxonomy_ids=None, limit=10, country="US", gender=None, max_price=None):
            calls.append(gender)
            return [] if shops else _tier2_rows(4)

    _, search_fn = _wire(monkeypatch, _Client(), _NoSerp())
    run_spec_through_engine(
        _gendered_spec("women", query="men's pleated wool trousers"), "brand_gate_filtered", search_fn, counters={}
    )
    assert calls and set(calls) == {"men"}, f"the per-query override must reach the filter: {calls}"
