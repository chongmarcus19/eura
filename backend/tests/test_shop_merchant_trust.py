"""How many shop cards come from a merchant anyone has heard of?

THIS FILE PINS AN INSTRUMENT, NOT A MECHANISM, AND THAT IS THE POINT.

The plan called for a rank tier that demotes unrecognised merchants, on the theory that ungated
Shopify tier-2 (~2M merchants) floods results with nobody-stores. `domains.py:594` already records
that an allowlist of this shape was tried and REJECTED — "not first-party and not a known retailer
and not on the graph" is the definition of every good off-graph brand-direct store — so the
instrument shipped first and the mechanism waited on its numbers.

MEASURED, eight real shop queries, live, 2026-08-31 (99 cards):

    shorts            known=15 unknown=0
    oxford shirts     known=12 unknown=0
    chinos            known=13 unknown=0
    wool overcoat     known=14 unknown=0
    leather boots     known=8  unknown=0
    crewneck sweater  known=9  unknown=3
    linen shirt       known=12 unknown=0
    running shorts    known=11 unknown=2
                      -------------------
                      94 known, 5 unknown (95%)

And the five:

    SkiEssentials              (Patagonia)    Atelier New York   (Fear of God)
    Get the Label              (Calvin Klein) Feature            (Essentials)
    Queen City Running Company (New Balance)

Every one is a real specialty retailer. Atelier New York and Feature are respected boutiques.
NOT ONE IS JUNK. The unknown bucket is not a quality signal, so a demote would have pushed five
good stores down in favour of nothing better — exactly what the earlier ruling predicted. The
rank tier is NOT built, and this file is the evidence for that decision rather than a placeholder
for it. Re-run the instrument before anyone revisits it.

Run:  cd backend && pytest tests/test_shop_merchant_trust.py -q
"""

from __future__ import annotations

import pytest

from services.mart import recommend as rec


def _p(source, brand="", seller_domain="", product_url="", engine="serpapi"):
    from services.mart.harness.engine import Product
    from services.mart.retrieval.base import blank_product

    row = blank_product(engine)
    row.update(source=source, brand=brand, seller_domain=seller_domain, product_url=product_url, title="A Shirt")
    return Product.from_raw(row)


def test_the_graph_host_index_is_populated():
    """150 of 156 brand rows carry a usable url. If this collapses, the instrument is lying."""
    hosts = rec._graph_seller_hosts()
    assert len(hosts) > 100
    assert "uniqlo.com" in hosts


@pytest.mark.parametrize(
    "source,brand",
    [
        ("Nordstrom", "Patagonia"),  # via classify_source
        ("Poshmark", "Uniqlo"),  # a tier we recognise, even a bad one — known != good
        ("Uniqlo", "Uniqlo"),  # brand-direct by name
        ("Original Penguin US", "Original Penguin US"),  # locale suffix must not break the match
        ("Dixxon Flannel Co.", "Dixxon Flannel Co."),  # off-graph brand-direct
    ],
)
def test_recognised_merchants(source, brand):
    assert rec._is_known_merchant(_p(source, brand=brand))


def test_the_locale_suffix_rescue():
    """The first run of this instrument reported a brand's OWN store as unknown.

    "Original Penguin US" did not slug-match "Original Penguin US" as a seller because the suffix
    was on both sides but the graph host was not; stripping it moved four merchants from unknown
    to known and took the measured unknown rate from 19% to 5%.
    """
    assert rec._is_known_merchant(_p("Original Penguin US", brand="Original Penguin"))
    assert rec._is_known_merchant(_p("Holland Cooper US", brand="Holland Cooper"))


def test_a_brand_direct_host_is_known_even_off_graph():
    """Hanks Belts is not in the brand graph. Its own storefront is still a brand-direct store."""
    assert rec._is_known_merchant(
        _p("Hanks Belts", brand="Hanks Belts", seller_domain="hanksbelts.com", engine="catalog")
    )


def test_a_genuinely_anonymous_seller_is_unknown():
    assert not rec._is_known_merchant(_p("Bundl Clothing", brand="H&M"))


def test_the_instrument_never_raises_and_never_ranks(monkeypatch, caplog):
    """Count only. If this ever starts reordering, the decision above was never revisited."""
    products = [_p("Nordstrom", brand="Patagonia"), _p("Bundl Clothing", brand="H&M")]
    before = list(products)
    with caplog.at_level("INFO"):
        rec._log_merchant_trust(products, "shirts")
    assert products == before
    assert "merchant_trust" in caplog.text
    assert "known=1 unknown=1" in caplog.text


def test_empty_products_are_a_noop(caplog):
    with caplog.at_level("INFO"):
        rec._log_merchant_trust([], "shirts")
    assert "merchant_trust" not in caplog.text
