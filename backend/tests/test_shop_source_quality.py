"""CD #233 item 1 — shop-path source quality.

The conversational shop path (recommend_products) surfaced pure-P2P resale listings
(a real brand via Poshmark/eBay/Grailed — wrong provenance, no affiliate attribution).
The fix runs the mart `_apply_source_quality` stage post-fetch, behind EURA_SHOP_SOURCE_
QUALITY, INDEPENDENT of the taste-reorder flag (source quality is a legitimacy concern,
not a taste one). Floor-backed: never empties a slot when resale is the only source.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.mart.recommend as rec
import utils.config as cfg
from services.mart.harness.engine import Product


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


async def test_shop_drops_resale_when_cleaner_exists(monkeypatch):
    # A Poshmark reseller listing must not survive when a clean retailer of a real product
    # is available — even with taste-reorder OFF (source quality is independent, build req 2).
    products = [
        _prod("Todd Snyder Chore Coat", "Todd Snyder", source="poshmark.com"),
        _prod("Filson Mackinaw Cruiser", "Filson", source="filson.com"),
        _prod("Noah Core Logo Tee", "Noah", source="noah.com"),
        _prod("Drake's Oxford Shirt", "Drake's", source="drakes.com"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)

    cards = await rec.recommend_products("chore coat", taste_identity="workwear", resolve_links=False)
    sources = [c["source"] for c in cards]
    assert "poshmark.com" not in sources  # resale dropped
    assert cards, "expected a non-empty result"


async def test_shop_junk_only_returns_empty(monkeypatch):
    # Board #36 Plan C: the standalone shop path now HARD-DROPS junk resale (allow_backfill=False)
    # — a random-P2P-only result returns EMPTY rather than floor-backfilling junk. "No pick beats
    # a junk pick," matching the look path; the caller's "loosen it up" branch handles the empty.
    products = [
        _prod("Kapital Ring Coat", "Kapital", source="poshmark.com"),
        _prod("Kapital Boro Vest", "Kapital", source="ebay.com"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", True)

    cards = await rec.recommend_products("boro vest", taste_identity="workwear", resolve_links=False)
    assert cards == []  # junk-only -> empty, not backfilled with a stranger's secondhand listing


async def test_shop_curated_resale_survives_as_only_source(monkeypatch):
    # Curated resale (Grailed/The RealReal — authenticated) is NOT junk: kept even as the only
    # source (just retailer-rank demoted). Only random P2P is dropped. Unchanged by Plan C.
    products = [
        _prod("Kapital Ring Coat", "Kapital", source="grailed.com"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", True)

    cards = await rec.recommend_products("ring coat", taste_identity="workwear", resolve_links=False)
    assert len(cards) >= 1  # curated resale is not junk


async def test_shop_flag_off_keeps_resale(monkeypatch):
    # Flag OFF -> byte-identical to today: the resale listing is not dropped.
    products = [
        _prod("Todd Snyder Chore Coat", "Todd Snyder", source="poshmark.com"),
        _prod("Filson Mackinaw Cruiser", "Filson", source="filson.com"),
        _prod("Noah Core Logo Tee", "Noah", source="noah.com"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)

    cards = await rec.recommend_products("chore coat", taste_identity="workwear", resolve_links=False)
    assert "poshmark.com" in [c["source"] for c in cards]  # not dropped when off


async def test_shop_source_quality_independent_of_taste_reorder(monkeypatch):
    # Build req 2: source quality holds with taste-reorder ON too (the drop is not gated on it).
    # Needs >=3 clean items so the drop fires rather than the floor backfilling the resale.
    products = [
        _prod("Todd Snyder Chore Coat", "Todd Snyder", source="poshmark.com"),
        _prod("Filson Mackinaw Cruiser", "Filson", source="filson.com"),
        _prod("Noah Core Logo Tee", "Noah", source="noah.com"),
        _prod("Drake's Oxford Shirt", "Drake's", source="drakes.com"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", True)

    cards = await rec.recommend_products("chore coat", taste_identity="workwear", resolve_links=False)
    assert "poshmark.com" not in [c["source"] for c in cards]


# --- R4 P5: low-credibility source demotion ------------------------------------------
# LOW_CREDIBILITY_SOURCES (MensUSA, CALI Clothing, Temu, ...) sink BELOW recognized-source
# products. A demote, never a drop — a lone low-credibility result is still shown.
#
# EVERY FIXTURE BELOW IS THE GARMENT ITS QUERY ASKS FOR, and that is load-bearing rather than
# tidy. These cases used to pit a MensUSA BLAZER against a Nordstrom FIELD JACKET on the query
# "blazer", which passes only while EURA_SHOP_CONSTRAINT_ENFORCEMENT is off — with it on (and it
# IS on in prod) the subtype partition correctly leads with the item that is actually a blazer,
# and the assertion inverts. That inversion was the constraint stage working, not the demote
# breaking, but it meant these tests silently stopped guarding anything under the configuration
# production actually runs. Keeping category coherent isolates the variable under test — source
# credibility — so each case now pins the same behaviour with the flag on or off.


def test_is_low_credibility_matching_semantics():
    # Exact + prefix-before-" - " match (case-insensitive); never substring; empty -> False.
    assert rec._is_low_credibility("MensUSA")
    assert rec._is_low_credibility("mensusa")  # case-insensitive
    assert rec._is_low_credibility("MensUSA - Formal Wear")  # prefix-before-" - "
    assert rec._is_low_credibility("Temu") and rec._is_low_credibility("Shein")
    assert not rec._is_low_credibility("Wishlist Boutique")  # "wish" substring must NOT match
    assert not rec._is_low_credibility("Nordstrom")
    assert not rec._is_low_credibility("") and not rec._is_low_credibility("   ")


async def test_shop_demotes_low_credibility_below_recognized(monkeypatch):
    # Low-credibility source listed FIRST must end up LAST, below a recognized-source product.
    products = [
        _prod("Aldous Two Button Blazer", "Aldous", source="MensUSA"),  # low-credibility, input-first
        _prod("Bratton Peak Lapel Blazer", "Bratton", source="Nordstrom"),  # recognized
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)

    cards = await rec.recommend_products("blazer", taste_identity="tailored", resolve_links=False)
    sources = [c["source"] for c in cards]
    assert sources.index("Nordstrom") < sources.index("MensUSA")


async def test_shop_demotes_shein_below_recognized_after_value_move(monkeypatch):
    # CD Pass A regression: SHEIN moved from VALUE_BRANDS -> the shared LOW_CREDIBILITY set. It must
    # still sink below a recognized-source product on the shop path. If the move left SHEIN read as
    # 'value' (un-demoted), Nordstrom would no longer lead — this pins the moved item's behavior.
    products = [
        _prod("Aldous Two Button Blazer", "Aldous", source="Shein"),  # low-credibility, input-first
        _prod("Bratton Peak Lapel Blazer", "Bratton", source="Nordstrom"),  # recognized
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)

    cards = await rec.recommend_products("blazer", taste_identity="tailored", resolve_links=False)
    sources = [c["source"] for c in cards]
    assert sources.index("Nordstrom") < sources.index("Shein")


async def test_shop_low_credibility_still_shown_when_only_result(monkeypatch):
    # Never filtered to zero: a lone MensUSA product is still returned.
    products = [_prod("Aldous Two Button Blazer", "Aldous", source="MensUSA")]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)

    cards = await rec.recommend_products("blazer", taste_identity="tailored", resolve_links=False)
    assert [c["source"] for c in cards] == ["MensUSA"]


async def test_shop_legit_small_brand_not_demoted(monkeypatch):
    # Flint and Tinder / Thursday Boot Co. are NOT in the low-credibility set — order preserved
    # relative to a recognized retailer (no spurious demotion).
    products = [
        _prod("Flint and Tinder Waxed Trucker Jacket", "Flint and Tinder", source="huckberry.com"),
        _prod("Thursday Waxed Chore Jacket", "Thursday Boot Company", source="thursdayboots.com"),
        _prod("Generic Waxed Trucker Jacket", "Generic", source="Nordstrom"),
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)

    cards = await rec.recommend_products("trucker jacket", taste_identity="workwear", resolve_links=False)
    # none of the three are low-credibility -> nothing sinks; all present.
    assert {"huckberry.com", "thursdayboots.com", "Nordstrom"} == set(c["source"] for c in cards)


async def test_shop_demotion_holds_after_taste_reorder(monkeypatch):
    # Placement guarantee: even when the taste reorder would lift an ON-taste low-credibility
    # product (Filson via MensUSA), the credibility demote runs LAST and sinks it below the
    # off-taste recognized product.
    products = [
        _prod("Filson Mackinaw Cruiser Jacket", "Filson", source="MensUSA"),  # on-taste but low-credibility
        _prod("Dockers Signature Field Jacket", "Dockers", source="Nordstrom"),  # off-taste, recognized
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", False)
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", True)

    cards = await rec.recommend_products("jacket", taste_identity="workwear rugged", resolve_links=False)
    sources = [c["source"] for c in cards]
    assert sources.index("Nordstrom") < sources.index("MensUSA")


# --- R2 Pass A: the shared classifier reaches this surface too --------------------#
# domains.py is the single source of truth, so classifying whatnot/reversible/loopi as
# junk_resale changes the SHOP path as well as the feed. `_card` passes the product TITLE
# into classify_source, which is exactly where a naive "reversible" name-set entry would
# have mislabeled (and, via _apply_source_quality, dropped) a legitimate garment.

_REDIRECT = "https://www.google.com/search?ibp=oshop&q=x"


def _prod_named(title, brand, source):
    """A product whose `source` is a merchant DISPLAY NAME behind a Google redirect — the
    shape live SerpAPI actually returns, where the domain belt never fires."""
    return Product.from_raw(
        {
            "product_id": title,
            "title": title,
            "brand": brand,
            "price": "$120.00",
            "currency": "USD",
            "image_url": "https://img/x.jpg",
            "product_url": _REDIRECT,
            "source": source,
            "rating": 4.5,
            "reviews": 100,
        }
    )


def test_r2_pass_a_platforms_drop_on_the_shop_path():
    from services.mart.harness.engine import _apply_source_quality

    clean = [_prod_named(f"Chore Coat {i}", "Todd Snyder", "Huckberry") for i in range(3)]
    leaker = _prod_named("Bape Sta Sneaker", "Bape", "Reversible")
    out = _apply_source_quality([leaker, *clean])
    assert leaker not in out
    assert len(out) == 3


def test_r2_pass_a_does_not_mislabel_a_reversible_garment_on_the_shop_path():
    # The marketplace -> resale. The garment descriptor in a title -> untouched.
    assert _card_source_type("Bape Sta Sneaker", "Bape", "Reversible") == "resale"
    assert _card_source_type("Supreme Puffy Jacket", "Supreme", "Whatnot") == "resale"
    assert _card_source_type("Reversible Bomber Jacket", "Flint and Tinder", "Huckberry") == ""
    assert _card_source_type("Reversible Leather Belt", "Todd Snyder", "Todd Snyder") == ""


def _card_source_type(title, brand, source):
    return rec._card(_prod_named(title, brand, source))["source_type"]
