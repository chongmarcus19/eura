"""Telling the brand's own storefront from everyone reselling it.

Prod, 2026-08-19: "Can you find me some Uniqlo pants" returned Uniqlo pants from seven unrelated
Shopify storefronts. Shopify Catalog is a catalog of Shopify MERCHANTS — Uniqlo is not one, so an
ungated search can only return resellers, and it returns plenty of them, so the thinness check
that would have triggered a fallback never fires.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.first_party import (
    first_party_rows,
    named_brands,
    needs_open_web,
    rank_first_party_first,
)


def _row(seller: str, title: str = "Pant"):
    return {"seller_domain": seller, "title": title, "brand": "Uniqlo"}


# ---------------------------------------------------------------------------
# 1. Was a brand named? The graph answers, because a word list cannot.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query,expected",
    [
        ("uniqlo pants", ["uniqlo"]),
        ("Can you find me some Uniqlo pants", ["uniqlo"]),
        ("nike sneakers", ["nike"]),
        ("mens pleated wool trousers", []),
        ("dark trousers", []),
        ("find me some nice black jeans", []),
    ],
)
def test_only_real_brand_names_are_detected(query, expected):
    """`pleated` is the case that killed the word-list version: no stopword list reliably excludes
    every construction adjective, and treating one as a brand buys a paid SerpAPI call for an
    ordinary need."""
    assert named_brands(query) == expected


def test_the_slug_and_the_display_name_both_come_back():
    """A seller domain may echo either — `taylor-stitch.myshopify.com` against slug
    `taylor_stitch`."""
    assert "taylorstitch" in named_brands("taylor stitch shirt")


# ---------------------------------------------------------------------------
# 2. Did Shopify reach it? The live seller domain answers, never the graph.
# ---------------------------------------------------------------------------


def test_the_sellers_own_store_is_first_party():
    rows = [_row("taylor-stitch.myshopify.com"), _row("shop-lindas-stuff.myshopify.com")]
    assert len(first_party_rows(rows, ["taylorstitch"])) == 1


def test_a_reseller_is_not_first_party_even_though_its_listing_says_the_brand():
    """The whole difficulty: a reseller's row carries "Uniqlo" in its title AND its brand field.
    Only the seller distinguishes them."""
    rows = [{"seller_domain": "shop-lindas-stuff.myshopify.com", "title": "Uniqlo Pant", "brand": "Uniqlo"}]
    assert first_party_rows(rows, ["uniqlo"]) == []


def test_a_named_brand_with_no_first_party_row_widens_to_the_open_web():
    rows = [_row(f"reseller-{i}.myshopify.com") for i in range(7)]
    assert needs_open_web("uniqlo pants", rows) is True


def test_a_named_brand_shopify_actually_carries_does_not():
    rows = [_row("taylor-stitch.myshopify.com") for _ in range(12)]
    assert needs_open_web("taylor stitch shirt", rows) is False


def test_one_first_party_row_is_enough_to_hold_the_floor_at_zero():
    """The floor is zero, not a share. Firing on a LOW share would also catch a brand Shopify
    carries thinly (Patagonia: 2 of 12) — and every widening is another paid SerpAPI call, which
    is the cost the move to Shopify existed to cut."""
    rows = [_row("patagonia.myshopify.com")] + [_row(f"reseller-{i}.myshopify.com") for i in range(11)]
    assert needs_open_web("patagonia fleece", rows) is False


def test_an_unnamed_need_never_widens():
    """Most needs. These must behave exactly as they did before this module existed."""
    rows = [_row(f"reseller-{i}.myshopify.com") for i in range(7)]
    assert needs_open_web("mens pleated wool trousers", rows) is False


def test_no_rows_is_not_a_first_party_finding():
    """An empty Catalog result is the thinness path's business, not this one's."""
    assert needs_open_web("uniqlo pants", []) is False


# ---------------------------------------------------------------------------
# 3. Supplement, never replace.
# ---------------------------------------------------------------------------


def test_the_brands_own_store_ranks_above_the_resellers():
    rows = [
        _row("shop-lindas-stuff.myshopify.com"),
        _row("uniqlo.myshopify.com"),
        _row("kickscrewshop.myshopify.com"),
    ]
    assert rank_first_party_first(rows, "uniqlo pants")[0]["seller_domain"] == "uniqlo.myshopify.com"


def test_ranking_keeps_every_reseller():
    """Uniqlo pants from a third party beat no Uniqlo pants. This ranks; it must not filter."""
    rows = [_row(f"reseller-{i}.myshopify.com") for i in range(5)]
    assert len(rank_first_party_first(rows, "uniqlo pants")) == 5


def test_ranking_is_a_no_op_when_no_brand_was_named():
    rows = [_row("a.myshopify.com"), _row("b.myshopify.com")]
    assert rank_first_party_first(rows, "wool trousers") == rows


def test_a_graph_failure_degrades_to_todays_behaviour(monkeypatch):
    """Best-effort by construction: if brand detection is unavailable, nothing widens and nothing
    reorders."""

    def _boom():
        raise RuntimeError("graph unavailable")

    monkeypatch.setattr("services.fashion.brand_graph.get_brand_graph", _boom)
    assert named_brands("uniqlo pants") == []
    assert needs_open_web("uniqlo pants", [_row("x.myshopify.com")]) is False
