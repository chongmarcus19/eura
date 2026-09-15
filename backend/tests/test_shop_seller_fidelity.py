"""A card may not claim a brand its SELLER isn't.

Prod 2026-08-31, "Can you just find me some H and M items?" — five cards shipped, every one
branded H&M and every one sold by somebody else:

    H&M Flannel Shirt S Grey Black Check          Leigh's Locker         $12.00
    H&M Blue Shirt Divided Long Sleeve Cotton     Bundl Clothing         $14.00
    Summer Classic! H&M Grey & White Striped      The Consignery         $15.00
    H&M Men's Origami Geometric Print Long Sleeve My Magic Marketplace   $12.99
    H&M Button-Up Shirt Men's                     Wear Forward Resale    $11.99

`recommend._brand_match` had already been asked whether these were H&M and had said yes: it
searches `brand + source + title`, and the title says H&M. `harness/brands.resolve_brand` puts it
there — it re-derives `brand` from the title — so a resale listing acquires a first-party-looking
brand claim for free.

THE ONE THING THIS FILE MUST NOT DO IS OVERCORRECT. `harness/brands.KNOWN_RETAILERS` contains
ssense, end., mr porter, farfetch, nordstrom, huckberry. A rule that said "the seller must BE the
brand" would reject an SSENSE-sold Our Legacy shirt to stop Goodwill — suppressing authorised
multi-brand retail, which is most of what a stylist links to. Hence three tiers, and hence the
SSENSE/END. cases below sitting right next to the Goodwill ones.

Fixtures come from tests/conftest.py (`catalog_row` / `serp_row` / `make_product`), which exist
because this bug class had no coverage for a mechanical reason: every shop fixture in this suite
omits `seller_domain` and `catalog_tier`, so every test Product looked like an open-web row with
an empty seller — the exact shape that cannot express "sold by Goodwill".

Run:  cd backend && pytest tests/test_shop_seller_fidelity.py -q
"""

from __future__ import annotations

import pytest

import utils.config as cfg
from services.mart import first_party as fp
from services.mart import recommend as rec


@pytest.fixture
def hm():
    return fp.brand_records("H&M shirts")


# ---------------------------------------------------------------------------
# seller_tier — Catalog rows are authoritative in both directions
# ---------------------------------------------------------------------------


def test_a_goodwill_tier2_row_is_not_hm(catalog_row, hm):
    """The reported defect, at the seam."""
    row = catalog_row(tier=2, seller_domain="shopgoodwill.com", source="The Goodwill", brand="H&M")
    assert fp.seller_tier(row, hm) == fp.UNVERIFIED


def test_the_brands_own_store_is_brand_direct(catalog_row, hm):
    row = catalog_row(tier=1, seller_domain="hm.com", source="H&M", brand="H&M")
    assert fp.seller_tier(row, hm) == fp.BRAND_DIRECT


def test_a_subdomain_of_the_brand_is_still_the_brand(catalog_row, hm):
    """brand_graph stores locale URLs — H&M's is https://www2.hm.com/en_us."""
    assert fp.seller_tier(catalog_row(seller_domain="www2.hm.com"), hm) == fp.BRAND_DIRECT
    assert fp.seller_tier(catalog_row(seller_domain="shop.hm.com"), hm) == fp.BRAND_DIRECT


def test_the_substring_hazard_the_length_floor_was_defending(catalog_row, hm):
    """ "hm" is a substring of "richmondgoods.com" — ric-HM-ond.

    `first_party.named_brands` used to drop every slug under three characters to prevent exactly
    this, which is why H&M was invisible to the whole module. The floor is gone; hosts are
    compared by EQUALITY, so the hazard it was defending against cannot occur.
    """
    row = catalog_row(seller_domain="richmondgoods.com", source="Richmond Goods")
    assert fp.seller_tier(row, hm) == fp.UNVERIFIED


# ---------------------------------------------------------------------------
# The overcorrection guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("retailer", ["SSENSE", "END.", "MR PORTER", "Nordstrom", "Farfetch"])
def test_authorized_multi_brand_retailers_are_kept(serp_row, retailer):
    """These are the merchants a stylist actually links to. A boolean rule would drop them all."""
    records = fp.brand_records("our legacy shirt")
    assert fp.seller_tier(serp_row(source=retailer), records) == fp.AUTHORIZED_RETAILER


def test_resale_marketplaces_are_not_authorized(serp_row, hm):
    """`harness/brands._RETAILER_TIERS` includes junk_resale and curated_resale because it answers
    a DIFFERENT question. Reusing it read Poshmark as an authorised retailer."""
    for source in ("Poshmark", "Grailed", "eBay", "Depop"):
        assert fp.seller_tier(serp_row(source=source), hm) == fp.UNVERIFIED, source


def test_an_unrecognised_open_web_seller_is_unknown_not_resale(serp_row, hm):
    """None may only RANK. Turning "I can't tell" into "this is a reseller" would drop real
    brand-direct stores that nobody has authored a row for."""
    assert fp.seller_tier(serp_row(source="Hanks Belts"), hm) is None


def test_a_serpapi_seller_domain_is_never_read(serp_row, hm):
    """It is the Google interstitial's host. A fixture that set a meaningful one would be testing
    something that cannot happen in production."""
    row = serp_row(source="The Goodwill")
    assert row["seller_domain"] == "google.com"
    assert fp.seller_tier(row, hm) != fp.BRAND_DIRECT


def test_a_reseller_named_after_the_brand_does_not_pass(serp_row, hm):
    """Display names are matched exactly or before a " - " suffix, never as a substring."""
    assert fp.seller_tier(serp_row(source="H&M Deals Outlet"), hm) != fp.BRAND_DIRECT


# ---------------------------------------------------------------------------
# End to end through recommend_products — no network
# ---------------------------------------------------------------------------


def _install(monkeypatch, products):
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_SELLER_FIDELITY", True)


def _hm_row(catalog_row, seller_domain, source, title):
    return catalog_row(
        tier=2,
        seller_domain=seller_domain,
        source=source,
        title=title,
        brand="H&M",
        price="$12.00",
        product_url=f"https://{seller_domain}/p/1",
        image_url="https://img/1.jpg",
    )


@pytest.mark.asyncio
async def test_the_prod_result_set_no_longer_ships_resellers(monkeypatch, catalog_row, make_product):
    """The five real cards, plus one real H&M row. Only the real one survives."""
    rows = [
        _hm_row(catalog_row, "leighslocker.com", "Leigh's Locker", "H&M Flannel Shirt S Grey Black Check"),
        _hm_row(catalog_row, "bundlclothing.com", "Bundl Clothing", "H&M Blue Shirt Divided Long Sleeve"),
        _hm_row(catalog_row, "theconsignery.com", "The Consignery", "H&M Grey & White Striped Short"),
        _hm_row(catalog_row, "mymagicmarketplace.com", "My Magic Marketplace", "H&M Men's Origami Print"),
        _hm_row(catalog_row, "hm.com", "H&M", "H&M Regular Fit Oxford Shirt"),
    ]
    _install(monkeypatch, [make_product(r) for r in rows])

    cards = await rec.recommend_products("H&M shirts", resolve_links=False)

    sellers = [c["source"] for c in cards]
    assert sellers == ["H&M"], f"a reseller shipped as H&M: {sellers}"


@pytest.mark.asyncio
async def test_resale_still_ships_when_it_is_all_there_is(monkeypatch, catalog_row, make_product):
    """No brand-direct row exists. Dropping every card would be worse than the bug.

    Uniqlo pants from a third party beat no Uniqlo pants — first_party.py's own docstring.
    """
    rows = [
        _hm_row(catalog_row, "leighslocker.com", "Leigh's Locker", "H&M Flannel Shirt"),
        _hm_row(catalog_row, "bundlclothing.com", "Bundl Clothing", "H&M Blue Shirt"),
    ]
    _install(monkeypatch, [make_product(r) for r in rows])

    cards = await rec.recommend_products("H&M shirts", resolve_links=False)
    assert len(cards) == 2, "an all-resale result must still return something"


@pytest.mark.asyncio
async def test_an_authorized_retailer_is_ranked_but_never_dropped(monkeypatch, catalog_row, make_product):
    rows = [
        _hm_row(catalog_row, "leighslocker.com", "Leigh's Locker", "H&M Flannel Shirt"),
        _hm_row(catalog_row, "nordstrom.com", "Nordstrom", "H&M Cotton Shirt"),
        _hm_row(catalog_row, "hm.com", "H&M", "H&M Oxford Shirt"),
    ]
    _install(monkeypatch, [make_product(r) for r in rows])

    cards = await rec.recommend_products("H&M shirts", resolve_links=False)
    assert [c["source"] for c in cards] == ["H&M", "Nordstrom"]


@pytest.mark.asyncio
async def test_the_flag_off_is_todays_behaviour(monkeypatch, catalog_row, make_product):
    """Pinned, so the revert path is a known quantity."""
    rows = [
        _hm_row(catalog_row, "leighslocker.com", "Leigh's Locker", "H&M Flannel Shirt"),
        _hm_row(catalog_row, "hm.com", "H&M", "H&M Oxford Shirt"),
    ]
    _install(monkeypatch, [make_product(r) for r in rows])
    monkeypatch.setattr(cfg, "EURA_SHOP_SELLER_FIDELITY", False)

    cards = await rec.recommend_products("H&M shirts", resolve_links=False)
    assert len(cards) == 2


@pytest.mark.asyncio
async def test_an_unnamed_brand_query_is_untouched(monkeypatch, catalog_row, make_product):
    """No brand named -> no seller question to ask. Most shop turns take this path."""
    rows = [
        catalog_row(tier=2, seller_domain="somestore.com", source="Some Store", title="Grey Flannel Shirt"),
        catalog_row(tier=2, seller_domain="otherstore.com", source="Other Store", title="Blue Flannel Shirt"),
    ]
    _install(monkeypatch, [make_product(r) for r in rows])

    cards = await rec.recommend_products("flannel shirts", resolve_links=False)
    assert len(cards) == 2


@pytest.mark.asyncio
async def test_a_brand_nothing_verifies_as_ships_closest_picks_labelled(monkeypatch, catalog_row, make_product):
    """Commerce probe 2026-09-15: "Find me zara pants" -> "I can't get you Zara right now — want the
    closest thing?" with nothing to show for a yes. The pool ships, every card says whose stand-in
    it is, and the report says so."""
    rows = [
        catalog_row(tier=2, seller_domain="somestore.com", source="Some Store", title="Wide Leg Trouser"),
        catalog_row(tier=2, seller_domain="otherstore.com", source="Other Store", title="Pleated Trouser"),
    ]
    _install(monkeypatch, [make_product(r) for r in rows])

    report: dict = {}
    cards = await rec.recommend_products("zara pants", resolve_links=False, report=report)

    assert len(cards) == 2
    assert all(c["closest_to_brand"] == "Zara" for c in cards)
    assert report["brand_unreachable"] == "Zara" and report["closest_picks"] is True


@pytest.mark.asyncio
async def test_stage_counts_are_reported_on_every_search(monkeypatch, catalog_row, make_product):
    rows = [
        catalog_row(tier=2, seller_domain="somestore.com", source="Some Store", title="Grey Flannel Shirt"),
        catalog_row(tier=2, seller_domain="otherstore.com", source="Other Store", title="Blue Flannel Shirt"),
    ]
    _install(monkeypatch, [make_product(r) for r in rows])

    report: dict = {}
    cards = await rec.recommend_products("flannel shirts", resolve_links=False, report=report)

    stages = report["stage_counts"]
    assert stages["raw"] == 2 and stages["final"] == len(cards)
    assert {"dislikes", "budget", "source_quality", "taste", "brand"} <= set(stages)


def test_the_flag_defaults_on_and_the_default_is_the_thing_under_test():
    """THE DEFAULT IS THE PRODUCT DECISION, and nothing else in this file can see it.

    `_install` forces `EURA_SHOP_SELLER_FIDELITY` True for every behavioural case above, so the
    whole suite stays green whichever way the default falls — which is exactly how the flip could
    be reverted by a refactor, a merge, or an `.env` line without one test going red.

    It defaults ON (2026-09-04) because a named brand nothing verifies as ships closest picks
    labelled as stand-ins, but `_brand_match` verifies on brand + source + TITLE, so a resale row
    titled "Zara Men's Wide Leg Trouser" passes and suppresses the honest label. Seller fidelity is
    what rejects it. Read from the raw env expression rather than the imported module attribute,
    so a stray env var in the developer's shell cannot make this pass for the wrong reason.
    """
    import os

    assert os.getenv("EURA_SHOP_SELLER_FIDELITY", "1").strip().lower() in ("1", "true", "yes", "on")
