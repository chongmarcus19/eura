"""Board Problem 7 — shop-path taste reorder.

The conversational shop path (recommend_products) applied taste only to BRAND
selection, never to the returned products, so an off-taste in-budget product from an
on-graph brand (a dressy Bonobos trouser for a streetwear "pants" ask) could lead.
The fix ports the mart feed's `_apply_taste_sourcing` into recommend.py's post-fetch
step with toward=[taste_identity], behind the EURA_SHOP_TASTE_REORDER flag. On-taste
graph brands score +1, off-taste 0 -> on-taste sorts above (a soft demotion, never a
drop, so the return never empties). Mirrors the harness in test_mart_harness.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.mart.recommend as rec
import utils.config as cfg
from services.mart.harness.engine import ENGINE_CONFIGS, Product, _apply_taste_sourcing
from services.mart.harness.specs import ProductSpec


def _raw(title, brand, price="$120.00", source="shop.com"):
    return {
        "product_id": title,
        "title": title,
        "brand": brand,
        "price": price,
        "currency": "USD",
        "image_url": "https://img/x.jpg",
        "product_url": f"https://{source}/{title.replace(' ', '-')}",
        "source": source,
        "rating": 4.5,
        "reviews": 100,
    }


def _prod(title, brand, **kw):
    return Product.from_raw(_raw(title, brand, **kw))


class _FakeGraph:
    def __init__(self, brands):
        self.brands = brands


# A streetwear/workwear brand vs a classic/prep brand — the P7 pairing.
_GRAPH = _FakeGraph(
    {
        "carhartt_wip": {
            "brand": "carhartt_wip",
            "full_name": "Carhartt WIP",
            "taste_directions": ["streetwear", "workwear", "casual-default"],
        },
        "bonobos": {
            "brand": "bonobos",
            "full_name": "Bonobos",
            "taste_directions": ["classic", "casual-default", "prep"],
        },
    }
)


def _spec(toward=None):
    uc = {"mart_signals": {"toward": toward}} if toward else {}
    return ProductSpec(spec_id="s", query="pants", category="trousers", user_context=uc)


# --- Unit: the reorder itself (mirrors test_sourcing_boosts_toward_taste) ---------


def test_off_taste_demoted_below_on_taste_but_present():
    # Bonobos (prep) listed FIRST; a streetwear signal must reorder Carhartt above it
    # WITHOUT dropping Bonobos — the exact P7 failure, now fixed.
    products = [
        _prod("Bonobos Italian Flyweight Trouser", "Bonobos"),
        _prod("Carhartt WIP Regular Cargo Pant", "Carhartt WIP"),
    ]
    out = _apply_taste_sourcing(products, _spec(toward=["streetwear"]), _GRAPH)
    assert [p.brand for p in out] == ["Carhartt WIP", "Bonobos"]  # on-taste leads
    assert any("Bonobos" in p.brand for p in out)  # off-taste demoted, NOT removed


# --- Integration through recommend_products (patch the engine, keep post-fetch) ---


async def test_recommend_products_taste_orders_shop_path(monkeypatch):
    # Engine returns Bonobos first; the post-fetch taste reorder must lift Carhartt.
    products = [
        _prod("Bonobos Italian Flyweight Trouser", "Bonobos"),
        _prod("Carhartt WIP Regular Cargo Pant", "Carhartt"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", True)

    cards = await rec.recommend_products("pants", taste_identity="streetwear", resolve_links=False)

    brands = [c["brand"] for c in cards]
    assert brands, "expected a non-empty result"
    assert "Carhartt" in brands[0]  # on-taste leads
    assert any("Bonobos" in b for b in brands)  # off-taste demoted but present


async def test_off_taste_only_returns_non_empty(monkeypatch):
    # Every in-budget result is off-taste for a streetwear user -> demoted but PRESENT,
    # never emptied (toward-only means no away/drop -> no removals).
    products = [
        _prod("Bonobos Italian Flyweight Trouser", "Bonobos"),
        _prod("Bonobos Stretch Washed Chino", "Bonobos"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", True)

    cards = await rec.recommend_products("pants", taste_identity="streetwear", resolve_links=False)
    assert len(cards) >= 1  # off-taste, but returned demoted-but-present


async def test_flag_on_but_empty_identity_skips_reorder_no_mutation(monkeypatch):
    # The `and taste_identity` guard is load-bearing: a user with no taste identity must
    # keep the old partition behavior even with the flag ON, and the spec must not gain a
    # mart_signals key. Pins the guard against accidental removal.
    products = [
        _prod("Bonobos Italian Flyweight Trouser", "Bonobos"),
        _prod("Carhartt WIP Regular Cargo Pant", "Carhartt"),
    ]
    captured: dict = {}

    def _fake_engine(spec, *a, **k):
        captured["spec"] = spec
        return list(products)

    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _fake_engine)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", True)

    cards = await rec.recommend_products("pants", taste_identity="", resolve_links=False)

    assert "mart_signals" not in captured["spec"].user_context  # guard fell through, no mutation
    assert "Bonobos" in cards[0]["brand"]  # partition order preserved, no taste effect


async def test_flag_off_keeps_partition_order_and_does_not_mutate_spec(monkeypatch):
    # Flag OFF -> byte-identical to the old graph-first partition (Bonobos stays first,
    # since both are graph brands and the input order is preserved) AND the spec gains no
    # mart_signals key (guards the mutation invariant against a future branch reorder).
    products = [
        _prod("Bonobos Italian Flyweight Trouser", "Bonobos"),
        _prod("Carhartt WIP Regular Cargo Pant", "Carhartt"),
    ]
    captured: dict = {}

    def _fake_engine(spec, *a, **k):
        captured["spec"] = spec
        return list(products)

    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _fake_engine)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)

    cards = await rec.recommend_products("pants", taste_identity="streetwear", resolve_links=False)

    assert "mart_signals" not in captured["spec"].user_context  # no mutation when off
    assert "Bonobos" in cards[0]["brand"]  # no taste effect: partition order preserved


# --- Config independence (constraint 3): shop flag != feed's graph_prefer -----------


def test_shop_flag_and_feed_graph_prefer_are_independent():
    # The shop path (brand_gate_filtered) must NOT enable the engine's taste sourcing;
    # only the feed (brand_gate_filtered_sourced) does, via graph_prefer. The shop reorder
    # rides on EURA_SHOP_TASTE_REORDER instead, so the two are separate switches.
    assert ENGINE_CONFIGS["brand_gate_filtered"].graph_prefer is False
    assert ENGINE_CONFIGS["brand_gate_filtered_sourced"].graph_prefer is True


# ---------------------------------------------------------------------------
# `away` — the rejection axis, wired 2026-09-01
# ---------------------------------------------------------------------------
# This path fabricated `{"toward": [taste_identity]}` and nothing else, so the engine's whole
# rejection apparatus (`_names_a_brand`, `_drop_trace`) was unreachable from the conversational
# door: however plainly the user said "this isn't streetwear", nothing was ever demoted for it.
# These pin the wire, because a signal that silently does not arrive looks exactly like a signal
# that arrived and did not help.


async def test_away_terms_reach_the_engine_as_a_mart_signal(monkeypatch):
    products = [_prod("Unbound Merino Travel Hoodie", "Unbound Merino")]
    captured: dict = {}

    def _fake_engine(spec, *a, **k):
        captured["spec"] = spec
        return list(products)

    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _fake_engine)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", True)

    await rec.recommend_products("hoodies", taste_identity="streetwear", away_terms=["outdoor"], resolve_links=False)

    signals = captured["spec"].user_context["mart_signals"]
    assert signals["away"] == ["outdoor"]
    assert signals["toward"] == ["streetwear"]


async def test_a_rejection_alone_is_enough_to_run_the_reorder(monkeypatch):
    """The guard used to be `and taste_identity`. A user who has corrected the results but has no
    synthesized taste identity yet still deserves the correction to apply."""
    products = [_prod("Unbound Merino Travel Hoodie", "Unbound Merino")]
    captured: dict = {}

    def _fake_engine(spec, *a, **k):
        captured["spec"] = spec
        return list(products)

    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _fake_engine)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", True)

    await rec.recommend_products("hoodies", taste_identity="", away_terms=["outdoor"], resolve_links=False)

    signals = captured["spec"].user_context["mart_signals"]
    assert signals["away"] == ["outdoor"]
    assert "toward" not in signals, "an absent taste identity must not become an empty toward"


async def test_no_identity_and_no_rejection_still_mutates_nothing(monkeypatch):
    """Widening the guard to `(taste_identity or away_terms)` must not weaken the no-mutation
    case the test above this block pins."""
    products = [_prod("Bonobos Italian Flyweight Trouser", "Bonobos")]
    captured: dict = {}

    def _fake_engine(spec, *a, **k):
        captured["spec"] = spec
        return list(products)

    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", _fake_engine)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", True)

    await rec.recommend_products("pants", taste_identity="", away_terms=[], resolve_links=False)
    assert "mart_signals" not in captured["spec"].user_context
