"""Catalog rows keep their seller-derived brand; resolve_brand does not re-derive it.

Marcus ruling from the validation run. The defect fixture is real: an Alex Mill sweater whose
STYLE NAME is "Jordan" came back branded Jordan Brand, because detect_brands_in_text matched
the style name in the title. On SerpAPI that title heuristic is correct — `source` is a
retailer and the brand genuinely has to be recovered. On Catalog the router only gates to
vouched shop GIDs, so the seller IS the brand and is already on the row.

A wrong brand is not cosmetic: dedup, max_per_brand and every brand-share metric read it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.brands import resolve_brand
from services.mart.harness.engine import Product


def _row(**kw):
    base = {
        "title": "Jordan Sweater in Washed Cashmere",
        "brand": "Alex Mill",
        "source": "Alex Mill",
        "product_url": "https://alexmill.com/products/jordan-sweater",
        "seller_domain": "alexmill.com",
        "engine": "catalog",
    }
    base.update(kw)
    return base


def test_the_defect_fixture_keeps_its_seller_brand():
    """The exact row from the validation run."""
    assert resolve_brand(Product.from_raw(_row())) == "Alex Mill"


def test_it_works_on_the_dict_path_too():
    """resolve_brand is called on both Product objects and feed product dicts."""
    assert resolve_brand(_row()) == "Alex Mill"


def test_serpapi_rows_still_get_the_title_heuristic():
    """The heuristic is CORRECT on SerpAPI, where source is a retailer. This exemption must not
    degrade that path — it is the reason the function exists."""
    serp = Product.from_raw(
        {
            "title": "Taylor Stitch The Democratic Jean",
            "brand": "Huckberry",
            "source": "Huckberry",
            "engine": "serpapi",
        }
    )
    assert resolve_brand(serp) == "Taylor Stitch"


def test_rows_with_no_engine_field_still_get_the_heuristic():
    """Local-index rows and every recorded fixture predate the engine field."""
    legacy = Product.from_raw({"title": "Taylor Stitch The Democratic Jean", "source": "Huckberry"})
    assert resolve_brand(legacy) == "Taylor Stitch"


def test_catalog_row_without_a_brand_falls_back_to_source_not_the_title():
    """Should be impossible — the mapper sets brand from the seller — but the seller name is
    still a better answer than a title-token guess."""
    row = _row(brand="")
    assert resolve_brand(row) == "Alex Mill"


@pytest.mark.parametrize(
    "title,brand",
    [
        ("Jordan Sweater in Washed Cashmere", "Alex Mill"),
        ("The Democratic Jean in Rigid Organic Selvedge", "Taylor Stitch"),
        ("2535 Filson X Blundstone Sienna Chelsea Boot", "Filson"),  # collab: two real brands in one title
        ("Essentials Classic Crewneck Sweatshirt", "Essentials"),
    ],
)
def test_real_validation_rows_keep_their_seller_brand(title, brand):
    """The Filson x Blundstone row is the sharper case — a genuine collaboration where the title
    names two real graph brands. The seller is the one who sells it."""
    assert resolve_brand(_row(title=title, brand=brand, source=brand)) == brand
