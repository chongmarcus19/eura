"""BGX — per-need Catalog tier attribution, end to end.

THE GAP. `CatalogRetriever.stats` is a flat process-level Counter and `_catalog_delta` reduces it
to drop-level scalars, so a report could say "t2 2 of 7 needs" and nothing on the page could say
WHICH two. Three board posts asked for the per-category read; each was answered by inferring the
category from a shipped product's brand, which only works when that product survived the caps.

The stamp itself was never missing. `catalog_tier` has ridden `Product` since R5 Pass E and
survives `to_dict`, so it has been inside `res["products"]` on every drop ever run. It was dropped
one layer later, by `_display`'s fixed field list — the same boundary that made `engine` read None
on every row while the retrieval contract test passed. So these tests pin BOTH layers: the field
crossing the display boundary, and the per-need summary the report reads.

Fully offline — the search_fn is injected, no network and no keys.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from mart_mcp.server import _catalog_tier_line
from services.mart.harness.feed import _tier_label, build_feed
from services.mart.harness.specs import ProductSpec


def _row(pid: str, title: str, brand: str, tier: int | None, source: str = "shop.com") -> dict:
    """A retrieval row in the shape both engines emit (base.PRODUCT_FIELDS). `catalog_tier` is
    None on SerpAPI rows and 1/2 on Catalog rows — explicitly present on both, which is what makes
    an unstamped row diagnosable rather than ambiguous."""
    return {
        "product_id": pid,
        "title": title,
        "brand": brand,
        "price": "$120.00",
        "currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/{pid}",
        "source": source,
        "rating": None,
        "reviews": None,
        "extensions": [],
        "immersive_token": "",
        "engine": "catalog" if tier else "serpapi",
        "seller_domain": source,
        "need_category": "outerwear",
        "catalog_tier": tier,
    }


def _spec(spec_id: str = "gen_0", category: str = "outerwear") -> ProductSpec:
    # `intent="vouched"` matches the need generator's default and is what makes the brand gate
    # actually run — see test_pass_e_signal_effect's note on the false green an open intent buys.
    return ProductSpec(
        spec_id=spec_id,
        query="waxed canvas work jacket",
        category=category,
        intent="vouched",
        constraints={"budget_max": 400, "currency": "USD"},
        user_context={"taste_identity": "rugged-casual, earthy"},
    )


def _feed(rows: list[dict], specs: list[ProductSpec] | None = None) -> dict:
    return asyncio.run(
        build_feed(
            specs or [_spec()],
            "raw_serpapi",  # no gate: these tests are about the tier stamp, not brand selection
            search_fn=lambda *a, **k: list(rows),
            with_taste=False,
            resolve_links=False,
        )
    )


# --- the label ---------------------------------------------------------------------------------


def test_tier_label_separates_unserved_from_open_web():
    """None (no row at all) and "serpapi" are DIFFERENT states. A need that shipped nothing did not
    ship an open-web product, and collapsing them would make an empty need read as a fallback."""
    assert _tier_label(None) is None
    assert _tier_label({"catalog_tier": None}) == "serpapi"
    assert _tier_label({}) == "serpapi"  # unstamped IS serpapi: both engines emit the key
    assert _tier_label({"catalog_tier": 1}) == "1"
    assert _tier_label({"catalog_tier": 2}) == "2"


# --- the display boundary ----------------------------------------------------------------------


def test_catalog_tier_survives_into_the_feed_items():
    """The fix. `_display` names a fixed field list and silently drops everything else, which is
    where the stamp died — present on every row in memory, absent from every report on disk."""
    res = _feed([_row("p1", "Waxed Canvas Work Jacket", "Filson", 1)])
    assert res["feed"], "fixture must produce a feed or this asserts nothing"
    assert res["feed"][0]["catalog_tier"] == 1


def test_a_serpapi_item_carries_an_explicit_none_not_a_missing_key():
    """Presence is the signal. A missing key cannot be told apart from a run predating the field."""
    res = _feed([_row("p1", "Waxed Canvas Work Jacket", "Filson", None)])
    assert "catalog_tier" in res["feed"][0]
    assert res["feed"][0]["catalog_tier"] is None


# --- the per-need summary ----------------------------------------------------------------------


def test_served_tier_names_the_tier_that_actually_shipped():
    res = _feed([_row("p1", "Waxed Canvas Work Jacket", "Filson", 2)])
    assert res["per_need"][0]["served_tier"] == "2"
    assert res["per_need"][0]["category"] == "outerwear"


def test_pool_tiers_shows_a_mixed_branch_b_pool_the_winner_alone_would_hide():
    """THE REASON BOTH NUMBERS EXIST. Under Branch B one need's pool is Catalog survivors PLUS a
    tier-2 extension. Reporting only the winner's tier would render a broadened need as a clean
    tier-1 one — the exact distinction the authoring ruling turns on."""
    res = _feed(
        [
            _row("p1", "Waxed Canvas Work Jacket", "Filson", 1),
            _row("p2", "Field Coat In Olive", "Alex Mill", 2),
            _row("p3", "Chore Jacket In Ecru", "Corridor", 2),
        ]
    )
    pn = res["per_need"][0]
    assert pn["served_tier"] == "1", "the gated survivor still leads"
    assert pn["pool_tiers"] == {"1": 1, "2": 2, "serpapi": 0}


def test_a_need_that_shipped_nothing_has_no_served_tier_key():
    """Absent, not "serpapi". Key presence is what separates "did not serve" from "served off the
    open web" — the same present-versus-zero rule the coverage block is built on."""
    res = _feed([])
    pn = res["per_need"][0]
    assert "served_tier" not in pn
    assert pn["pool_tiers"] == {"1": 0, "2": 0, "serpapi": 0}


def test_pool_tiers_is_bounded():
    """`per_need` rides `standalone_diag` into `Mart.state["ledger"]["feed"]` and prod persists that
    to `users.mart_state`. Three int keys regardless of pool size is what makes it safe to emit
    unconditionally rather than behind `diagnostics`."""
    res = _feed([_row(f"p{i}", f"Waxed Jacket {i}", "Filson", 1) for i in range(40)])
    assert set(res["per_need"][0]["pool_tiers"]) == {"1", "2", "serpapi"}


# --- the report line ---------------------------------------------------------------------------


def test_report_line_names_the_category_and_its_tier():
    line = _catalog_tier_line(
        {"per_need": [{"category": "boots", "served_tier": "2", "pool_tiers": {"1": 0, "2": 4, "serpapi": 0}}]}
    )
    # `(standalone)` is part of the contract, not decoration: `_catalog_tier_line` reports the
    # STANDALONE mix only, and the qualifier exists because a belt served as a look accent and a
    # belt eaten by the standalone caps are two different objects that this line used to call by
    # one word. Pinned WITH the label so dropping it is a test failure rather than a silent
    # regression back to the ambiguous wording.
    assert "tiers (standalone): boots t2" in line
    assert "pool" not in line, "a single-tier pool adds nothing over served_tier"


def test_report_line_shows_the_pool_split_only_when_it_is_mixed():
    line = _catalog_tier_line(
        {"per_need": [{"category": "boots", "served_tier": "1", "pool_tiers": {"1": 1, "2": 4, "serpapi": 0}}]}
    )
    assert "boots t1 (pool 1:1 2:4)" in line


def test_report_line_renders_the_open_web_and_the_unserved_distinctly():
    line = _catalog_tier_line(
        {
            "per_need": [
                {"category": "watches", "served_tier": "serpapi", "pool_tiers": {"1": 0, "2": 0, "serpapi": 3}},
                {"category": "sweatpants", "pool_tiers": {"1": 0, "2": 0, "serpapi": 0}},
            ]
        }
    )
    assert "watches serpapi" in line and "sweatpants unserved" in line


def test_report_line_is_absent_on_a_run_recorded_before_the_field_existed():
    """A pre-BGX report has no key at all. Rendering those needs as "serpapi" would state a
    measurement that was never taken — the render-nowhere class in reverse."""
    assert _catalog_tier_line({"per_need": [{"category": "boots", "n_results": 4}]}) == ""
    assert _catalog_tier_line({}) == ""


def test_report_line_reads_the_blend_path_too():
    """Production writes per_need under `standalone_diag`; the eval path writes it at the top
    level. The helper reads both, following the same fallback every other per_need reader uses —
    a rollup wired to one and not the other is how `signal_effect` rendered absent for a round."""
    r = {"standalone_diag": {"per_need": [{"category": "denim", "served_tier": "1", "pool_tiers": {"1": 5}}]}}
    assert "denim t1" in _catalog_tier_line(r)


# --- the widening counters, from the retriever's Counter to the rendered line -----------------
#
# THE FAILURE MODE THIS COVERS HAS ALREADY HAPPENED HERE ONCE. test_pass_e_signal_effect's
# docstring records it: a rollup was wired into `build_feed`'s meta and `feed_blend` dropped it
# silently, because `standalone_meta` is an explicit key list — so every drop rendered the counter
# as ABSENT, a clean zero that reads as "the mechanism never fired" when the truth was "the number
# never arrived". Widening is exactly that shape: it fired 0 of 7 on both BGX validation drops, so
# a real zero and a lost key are indistinguishable on the page. Pin the chain instead.

from collections import Counter  # noqa: E402

from services.mart.harness.feed import _catalog_delta, _catalog_snapshot  # noqa: E402


class _FakeRetriever:
    """Stands in for the memoised CatalogRetriever. Same shape as test_mart_r5_pass_a's."""

    def __init__(self, **stats):
        self.stats = Counter(stats)


def _use_catalog(monkeypatch, retriever, engine="hybrid"):
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_RETRIEVAL_ENGINE", engine, raising=False)
    monkeypatch.setattr("services.mart.retrieval.factory.get_retriever", lambda **_kw: retriever)


def test_widening_counters_reach_the_rendered_line(monkeypatch):
    from mart_mcp.server import _short_line

    r = _FakeRetriever()
    _use_catalog(monkeypatch, r)
    before = _catalog_snapshot()

    r.stats.update({"needs": 4, "served_by_catalog": 4, "widening_calls": 2, "widening_served_tier2": 1})
    d = _catalog_delta(before)

    assert d["widening"] == {"calls": 2, "served_tier2": 1}, "prefix stripped, zeros omitted"
    assert "widening {calls 2, served_tier2 1}" in _short_line({"standalone_meta": {"catalog": d}})


def test_widening_is_absent_not_zero_when_it_never_fired(monkeypatch):
    """Same present-versus-zero rule the `why` block is built on. A permanent zero row would make a
    drop where widening was never triggered look like one where it ran and found nothing."""
    from mart_mcp.server import _short_line

    r = _FakeRetriever()
    _use_catalog(monkeypatch, r)
    before = _catalog_snapshot()

    r.stats.update({"needs": 4, "served_by_catalog": 4})
    d = _catalog_delta(before)

    assert "widening" not in d
    assert "widening {" not in _short_line({"standalone_meta": {"catalog": d}})


def test_widening_never_leaks_into_the_fallback_numbers(monkeypatch):
    """THE HYGIENE, asserted at the REPORTING layer rather than only at the retriever. `needs` is
    the denominator of `fallback_rate_pct` and `why` is read as per-need fallback attribution — a
    widening pull must move neither, or the widening mechanism improves its own reported rate."""
    r = _FakeRetriever()
    _use_catalog(monkeypatch, r)
    before = _catalog_snapshot()

    r.stats.update(
        {
            "needs": 4,
            "served_by_catalog": 4,
            "widening_calls": 3,
            "widening_served_serpapi": 2,
            "widening_tier2_skipped_unmapped": 3,
        }
    )
    d = _catalog_delta(before)

    assert d["needs"] == 4, "three widening pulls must not inflate the need count"
    assert d["fallback_rate_pct"] == 0.0, "all four needs were Catalog-served"
    assert d["why"] == {}, "a widening pull's unmapped skip is not a per-need fallback reason"
    assert d["widening"]["tier2_skipped_unmapped"] == 3, "...but it is still reported, over here"


# --- the blend seam, in the PRODUCTION shape --------------------------------------------------


def test_tier_attribution_survives_the_blend_with_diagnostics_off():
    """THE SEAM THAT HAS DROPPED A COUNTER BEFORE. `standalone_meta` is an explicit key list and
    `signal_effect` vanished through it for a whole round (see test_pass_e_signal_effect). This
    checks the other channel — `standalone_diag.per_need` — and it checks it with `diagnostics`
    OFF, which is the shape production actually runs and persists to `users.mart_state`.

    The commit's claim is that the tier read is available in PRODUCTION, not just in eval reports.
    That claim is only true if these two keys ride the un-gated channel, so assert it rather than
    reason about it: `diagnostics` gates the heavy per-candidate arrays INSIDE a per_need row, not
    the row itself."""
    import json

    from services.mart.harness.feed_blend import build_blended_feed

    needs = json.dumps(
        [
            {"category": "outerwear", "query": "waxed jacket", "intent": "open", "origin": "gap", "rationale": "r"},
            {"category": "knitwear", "query": "wool sweater", "intent": "open", "origin": "gap", "rationale": "r"},
        ]
    )

    def _search(query, brands, max_results, start, max_price=None, **kw):
        return [_row(f"p{i}", f"Waxed Canvas Work Jacket {i}", "Filson", 1 if i else 2) for i in range(3)]

    def _completer(*_a, **_k):
        async def _c(*_aa, **_kk):
            return needs

        return _c()

    blend = asyncio.run(
        build_blended_feed(
            {"gender": "men", "taste_identity": "rugged-casual, earthy", "budget_tier": "accessible"},
            [],
            looks_count=0,
            standalone_count=2,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            resolve_links=False,
            use_vision=False,
            search_fn=_search,
            need_completer=lambda *_a, **_k: _completer(),
            diagnostics=False,  # THE PRODUCTION SHAPE
        )
    )

    per_need = (blend.get("standalone_diag") or {}).get("per_need") or []
    assert per_need, "the blend must carry per_need up from build_feed at all"
    for pn in per_need:
        assert "pool_tiers" in pn, "pool_tiers was dropped at the blend seam"
        assert set(pn["pool_tiers"]) == {"1", "2", "serpapi"}
        assert "candidates" not in pn, "diagnostics=False must still suppress the heavy arrays"
    assert any(pn.get("served_tier") for pn in per_need), "no need reported a served tier"


# --- catalog-only mode ------------------------------------------------------------------------


def test_widening_does_not_claim_a_serpapi_save_when_fallback_is_off():
    """`catalog` mode (fallback_enabled=False) exists so `compare_engines` can measure ONE engine.
    `_serp` returns [] there, and a served counter that moved on an empty return would report an
    isolation run as SerpAPI-backfilled — the same class of lying counter the widening namespacing
    exists to prevent. Pins the claim the code comment makes."""
    import utils.config as cfg
    from services.mart.retrieval.catalog_retriever import CatalogRetriever

    class _Serp:
        def search(self, *a, **kw):  # pragma: no cover - must never be reached
            raise AssertionError("fallback is off; SerpAPI must not be called")

    r = CatalogRetriever(fallback_enabled=False, client=None, serpapi=_Serp(), graph=None)
    out = r.search("mens field watch", None, 8, 0, need_category="watches", widening=True)

    assert out == []
    assert r.stats["widening_calls"] == 1
    assert r.stats["widening_served_serpapi"] == 0, "an empty return is not a save"
    assert r.stats["widening_served_tier2"] == 0
    assert cfg is not None  # import kept meaningful: the flag read happens inside _tier2
