"""Contract: both engines emit an IDENTICAL normalized product dict — names, types, units.

This is the guard against the cv_gate.py drift class. That bug left code querying columns
that did not exist, because two paths drifted apart with nothing asserting they agreed. Here
the risk is a field that quietly exists on SerpAPI rows and not on Catalog rows: the pipeline
would read None, the feed would degrade, and no test would fail.

Runs against a RECORDED Catalog response (tests/fixtures/catalog_products.json) so it needs
no network and no credentials.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.retrieval import ENGINE_CATALOG, ENGINE_SERPAPI, PRODUCT_FIELDS
from services.mart.retrieval.catalog_mapper import map_products, to_feed_dict
from services.mart.retrieval.serpapi_retriever import SerpApiRetriever

FIXTURE = Path(__file__).parent / "fixtures" / "catalog_products.json"


@pytest.fixture
def catalog_rows():
    products = json.loads(FIXTURE.read_text())
    return map_products(products, need_category="shirts")


@pytest.fixture
def serpapi_row(monkeypatch):
    """A SerpAPI row through the real adapter, with the transport faked."""

    def _fake_default_search_fn(timeout=None, max_retries=None):
        def _search(query, brands, max_results, start, max_price=None):
            return [
                {
                    "product_id": "1234",
                    "title": "Linen Shirt",
                    "brand": "Sunspel",
                    "price": "$255.00",
                    "currency": "USD",
                    "image_url": "https://img/x.jpg",
                    "product_url": "https://www.google.com/shopping/product/1",
                    "source": "Sunspel",
                    "rating": 4.8,
                    "reviews": 12,
                    "extensions": ["White"],
                    "immersive_token": "tok",
                }
            ]

        return _search

    import services.mart.harness.engine as eng

    monkeypatch.setattr(eng, "default_search_fn", _fake_default_search_fn)
    return SerpApiRetriever().search("linen shirt", None, 10, 0, need_category="shirts")[0]


# --- the contract itself -------------------------------------------------------------------


def test_both_engines_emit_every_contract_field(catalog_rows, serpapi_row):
    for field in PRODUCT_FIELDS:
        assert field in serpapi_row, f"serpapi missing {field}"
        assert field in catalog_rows[0], f"catalog missing {field}"


def test_catalog_emits_no_extra_fields(catalog_rows):
    """A field on one engine only is exactly the drift this test exists to stop."""
    assert set(catalog_rows[0]) == set(PRODUCT_FIELDS)


def test_engine_provenance_is_correct_on_each(catalog_rows, serpapi_row):
    """Branch B mixes both engines into one need's pool. Without provenance a graded-bad
    product cannot be attributed, and max_per_brand spans two different brand-attribution
    mechanisms (structural GID vs title substring)."""
    assert serpapi_row["engine"] == ENGINE_SERPAPI
    assert all(r["engine"] == ENGINE_CATALOG for r in catalog_rows)


def test_price_is_a_currency_string_on_both_not_minor_units(catalog_rows, serpapi_row):
    """THE unit bug. Catalog gives 25500; the pipeline's parse_price expects "$255.00".
    Emitting the integer would silently make every Catalog product ~100x over budget and
    every budget filter would drop it."""
    assert serpapi_row["price"].startswith("$")
    for row in catalog_rows:
        assert row["price"].startswith("$"), row["price"]
        assert "." in row["price"]
        assert float(row["price"].lstrip("$")) < 10000  # not minor units


def test_catalog_price_converts_exactly():
    product = {
        "title": "Linen Shirt",
        "variants": [
            {"price": {"amount": 25500, "currency": "USD"}, "checkout_url": "https://x/c", "url": "https://x/p"}
        ],
    }
    assert to_feed_dict(product)["price"] == "$255.00"


def test_types_match_across_engines(catalog_rows, serpapi_row):
    for field in ("title", "brand", "price", "currency", "image_url", "product_url", "source", "seller_domain"):
        assert isinstance(serpapi_row[field], str), field
        assert isinstance(catalog_rows[0][field], str), field
    assert isinstance(serpapi_row["extensions"], list)
    assert isinstance(catalog_rows[0]["extensions"], list)


# --- the seller.domain trap ----------------------------------------------------------------


def test_seller_domain_is_the_public_host_not_the_myshopify_host(catalog_rows):
    """seller.domain is sunspel-us.myshopify.com; seller.url is us.sunspel.com. Classifying on
    the former marks every genuine first-party store as an unknown third party — the bug that
    understated first-party coverage in the investigation probe."""
    for row in catalog_rows:
        assert "myshopify.com" not in row["seller_domain"], row["seller_domain"]
    assert catalog_rows[0]["seller_domain"] == "us.sunspel.com"


# --- the enrichment saving -----------------------------------------------------------------


def test_catalog_rows_carry_no_immersive_token(catalog_rows):
    """No token means the retailer-link pass no-ops — which IS the SerpAPI call saving, since
    that pass costs one call per surfaced item."""
    assert all(row["immersive_token"] == "" for row in catalog_rows)


def test_catalog_retailer_url_is_final_at_emit(catalog_rows):
    """SerpAPI leaves retailer_url None until enrichment resolves it; Catalog's checkout_url IS
    the destination, so the card never renders a dead link."""
    assert all(row["retailer_url"] for row in catalog_rows)


# --- stamping and dedup --------------------------------------------------------------------


def test_need_category_is_stamped_not_derived(catalog_rows):
    """24% of first-party titles carry no parseable garment noun (Schott "370", 3sixteen
    "RS-203x"). Deriving from the title would silently drop a quarter of every vouched brand."""
    assert all(row["need_category"] == "shirts" for row in catalog_rows)


def test_unparseable_title_still_maps():
    """Schott's real title format. Title parsing yields nothing; stamping must still produce
    a usable row."""
    product = {
        "title": "370",
        "variants": [
            {
                "price": {"amount": 89900, "currency": "USD"},
                "checkout_url": "https://schottnyc.com/c",
                "seller": {"name": "Schott NYC", "url": "https://www.schottnyc.com"},
            }
        ],
    }
    row = to_feed_dict(product, need_category="outerwear")
    assert row is not None
    assert row["need_category"] == "outerwear"
    assert row["seller_domain"] == "schottnyc.com"


def test_dedup_is_on_title_not_product_id():
    """Catalog gives colourway siblings DISTINCT ids with IDENTICAL titles, so id-dedup is a
    measured no-op (0 of 96 rows) while title-dedup catches them."""
    base = {"price": {"amount": 14500, "currency": "USD"}, "checkout_url": "https://x/c"}
    products = [
        {"id": "gid://p/1", "title": "Jo Shirt In Cotton Poplin", "variants": [base]},
        {"id": "gid://p/2", "title": "Jo Shirt In Cotton Poplin", "variants": [base]},
        {"id": "gid://p/3", "title": "Franklin Shirt In Cotton Poplin", "variants": [base]},
    ]
    assert len(map_products(products, need_category="shirts")) == 2


def test_unrepresentable_rows_are_dropped_not_emitted_broken():
    assert to_feed_dict({"title": "No Variants"}) is None
    assert to_feed_dict({"variants": [{"price": {"amount": 100}}]}) is None  # no title


# --- provenance must survive the Product boundary, not just the retriever -------------------


def test_provenance_survives_product_from_raw(catalog_rows, serpapi_row):
    """The tests above assert both engines EMIT provenance. They all passed while every feed
    row still showed engine=None — because `Product.from_raw` reads a FIXED field list and
    silently discards anything not named on the dataclass. The contract boundary was drawn one
    layer too early. This closes it."""
    from services.mart.harness.engine import Product

    for row in (catalog_rows[0], serpapi_row):
        out = Product.from_raw(row).to_dict()
        assert out["engine"] == row["engine"]
        assert out["seller_domain"] == row["seller_domain"]
        assert out["need_category"] == row["need_category"]


def test_legacy_rows_without_provenance_still_construct():
    """Local-index rows and every recorded fixture predate these fields. They must default,
    never raise — a half-migrated pipeline is a valid state."""
    from services.mart.harness.engine import Product

    out = Product.from_raw({"title": "Legacy", "price": "$10.00"}).to_dict()
    assert out["engine"] == ""
    assert out["need_category"] is None
