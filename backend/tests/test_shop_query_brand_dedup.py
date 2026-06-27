"""Offline tests for conversational-shop Problems 2+3 (board #17).

Part A — query construction: `_clean_shop_query` reduces a chatty utterance to a clean
garment phrase, never returns empty / bare-gender garbage.
Part B — brand extraction + dedup: `_resolve_brand` replaces retailer-as-brand with the
real brand; `_dedup` collapses the same product across retailers while keeping distinct
colorways and models. No network, no engine, no LLM.
"""

import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.chat_handlers import _clean_shop_query
from services.mart import recommend as rc


# --- Part A: query construction ------------------------------------------------------


def test_strips_trailing_conversational_filler():
    q = _clean_shop_query(
        "find me a heavyweight overshirt, something I can wear as a light layer over a tee. Shop for one"
    )
    assert q == "heavyweight overshirt"


def test_keeps_garment_phrase_and_strips_budget():
    assert _clean_shop_query("find me a navy field jacket under $300") == "navy field jacket"


def test_keeps_stacked_modifiers_within_cap():
    # 6 content words after the lead-in strip — under the cap, nothing clipped.
    q = _clean_shop_query("recommend a dark olive heavyweight cotton twill chore jacket")
    assert q == "dark olive heavyweight cotton twill chore jacket"


def test_noun_less_request_never_empty_or_bare_gender():
    # A vague request must NOT collapse to "" (which becomes q="mens" downstream).
    q = _clean_shop_query("find me something nice")
    assert q != ""
    assert q != "mens"


# --- Part B: brand extraction --------------------------------------------------------


@dataclass
class FakeProduct:
    title: str
    brand: str = ""
    source: str = ""
    domain: str = ""
    price_amount: float | None = field(default=None)


def test_resolve_brand_from_graph():
    # Uniqlo is in the brand graph -> canonical full_name, not the retailer.
    p = FakeProduct(title="Uniqlo Men's Supima Cotton Crew Neck T-Shirt", source="Walmart")
    assert rc._resolve_brand(p) == "Uniqlo"


def test_resolve_brand_prefix_when_graph_misses():
    # Unknown brand -> leading-token prefix, not the retailer.
    p = FakeProduct(title="Flint and Tinder Men's Waxed Trucker Jacket", source="Huckberry")
    assert rc._resolve_brand(p).lower().startswith("flint")


def test_resolve_brand_falls_back_to_source():
    p = FakeProduct(title="", source="Journeys")
    assert rc._resolve_brand(p) == "Journeys"


# --- Part B: dedup -------------------------------------------------------------------


def _p(title, source, price, domain=""):
    return FakeProduct(title=title, source=source, domain=domain, price_amount=price)


def test_dedup_collapses_same_category_across_retailers():
    # Same brand + (no color) + same garment noun -> one group, tolerant of title-format
    # differences across retailers. The major retailer (Nordstrom) wins over Walmart.
    # By the accepted v1 tradeoff, distinct colorless models of one brand merge too.
    prods = [
        _p("Timberland Men's 6\" Premium Waterproof Boots", "Walmart", 230),
        _p("Timberland Men's Premium 6 Boot", "Nordstrom", 210),
    ]
    for p in prods:
        p.brand = rc._resolve_brand(p)
    out = rc._dedup(prods)
    assert len(out) == 1
    assert out[0].source == "Nordstrom"


def test_dedup_color_distinguishes_models():
    # A colored variant has a different key, so it is NOT collapsed into the colorless one.
    prods = [
        _p("Timberland Men's Premium 6 Boot", "Nordstrom", 210),
        _p("Timberland Men's Olive Premium Boot", "Zappos", 200),
    ]
    for p in prods:
        p.brand = rc._resolve_brand(p)
    out = rc._dedup(prods)
    assert len(out) == 2


def test_dedup_keeps_colorways_separate():
    prods = [
        _p("Astorflex Brown Suede Chelsea Boot", "SSENSE", 220),
        _p("Astorflex Black Suede Chelsea Boot", "SSENSE", 220),
    ]
    for p in prods:
        p.brand = rc._resolve_brand(p)
    out = rc._dedup(prods)
    assert len(out) == 2  # brown and black are different products


def test_dedup_lowest_price_when_no_major_retailer():
    prods = [
        _p("Acme Wool Overcoat", "SomeShop", 400),
        _p("Acme Wool Overcoat", "OtherShop", 350),
    ]
    for p in prods:
        p.brand = rc._resolve_brand(p)
    out = rc._dedup(prods)
    assert len(out) == 1
    assert out[0].price_amount == 350
