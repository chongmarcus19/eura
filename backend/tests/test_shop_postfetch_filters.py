"""Problem 8 (R2) — post-fetch product quality filters in the conversational shop path.

Offline tests (no network / LLM) for the three fixes that run after SerpAPI results
arrive and before the taste reorder:
  FIX 1 — age/kids hard-drop (`_drop_age`), guarded so it never empties the result.
  FIX 2 — resale source flag (`classify_source` -> `_card` source_type), threaded to
          coaching. Extends the single source of truth (domains.py); no new list.
  FIX 3 — brand fallback (`_resolve_brand`) when the source is a bare domain.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.mart.recommend as rec
import utils.config as cfg
from controller.handlers.chat_handlers import _compact_shop_products
from services.mart.harness.domains import classify_source
from services.mart.harness.engine import Product


@dataclass
class FakeProduct:
    title: str
    brand: str = ""
    source: str = ""
    product_url: str = ""
    domain: str = ""
    raw_price: str = ""
    image_url: str = ""
    category: str = ""
    immersive_token: str = ""
    price_amount: float | None = field(default=None)


def _raw(title, brand, price="$120.00", source="shop.com", url=None):
    return {
        "product_id": title,
        "title": title,
        "brand": brand,
        "price": price,
        "currency": "USD",
        "image_url": "https://img/x.jpg",
        "product_url": url or f"https://{source}/{title.replace(' ', '-')}",
        "source": source,
        "rating": 4.5,
        "reviews": 100,
    }


def _prod(title, brand, **kw):
    return Product.from_raw(_raw(title, brand, **kw))


# --- FIX 1: age/kids drop ------------------------------------------------------------


def test_drop_age_removes_kids_keeps_adult():
    prods = [
        FakeProduct(title="Boys Puffer Jacket"),
        FakeProduct(title="Toddler Chelsea Boot"),
        FakeProduct(title="Mens Wool Overcoat"),
        FakeProduct(title="Navy Field Jacket"),
    ]
    kept = {p.title for p in rec._drop_age(prods)}
    assert kept == {"Mens Wool Overcoat", "Navy Field Jacket"}


def test_drop_age_word_boundary_protects_real_brands():
    # Bare "boy"/"girl" substrings must NOT nuke real brands.
    prods = [
        FakeProduct(title="Girlfriend Collective Legging"),
        FakeProduct(title="Boy Smells Candle Tee"),
        FakeProduct(title="Navy Field Jacket"),
    ]
    kept = {p.title for p in rec._drop_age(prods)}
    assert kept == {"Girlfriend Collective Legging", "Boy Smells Candle Tee", "Navy Field Jacket"}


def test_drop_age_never_empty_guard():
    # An all-kids set signals bad matching, not a reason to starve narration — keep it.
    prods = [FakeProduct(title="Boys Tee"), FakeProduct(title="Kids Hoodie")]
    kept = rec._drop_age(prods)
    assert kept == prods  # unchanged (would leave < floor)


def test_drop_age_keys_off_title_not_source():
    # "Kids Foot Locker" in the source must NOT drop the product — the match is title-only.
    prods = [
        _prod("Nike Air Force 1", "Nike", source="Kids Foot Locker"),
        _prod("New Balance 990v6", "New Balance", source="newbalance.com"),
    ]
    kept = rec._drop_age(prods)
    assert len(kept) == 2, "a 'Kids ...' source must not drop an adult-title product"


# --- FIX 2: resale classification + card flag ----------------------------------------


def test_classify_source_stockx_by_name():
    assert classify_source("StockX", "https://www.google.com/r", "Nike", "Air Max 90") == "curated_resale"


def test_classify_source_goat_by_domain():
    assert classify_source("GOAT", "https://www.goat.com/sneakers/x", "Nike", "Air Max 90") == "curated_resale"


def test_classify_source_goat_title_collision_is_not_resale():
    # A bare "goat" title token must NOT classify as resale (GOAT is domain-only, excluded
    # from the NAME set) — otherwise "Goat Suede Chelsea Boot" at Nordstrom mislabels.
    assert (
        classify_source("Huckberry", "https://huckberry.com/x", "Filson", "Goat Suede Chelsea Boot") == "unclassified"
    )


def test_classify_source_social_status_stays_unclassified():
    # Social Status sells new releases at retail — deliberately NOT curated_resale.
    assert classify_source("Social Status", "https://www.google.com/r", "Nike", "Dunk Low") == "unclassified"


def test_classify_source_grailed_and_ebay_unchanged():
    assert classify_source("Grailed", "https://www.google.com/r", "Our Legacy", "Wool Coat") == "curated_resale"
    assert classify_source("eBay - seller123", "https://www.google.com/r", "Todd Snyder", "Jacket") == "junk_resale"


def test_card_sets_source_type_for_resale_only():
    resale = _prod("Wool Coat", "Our Legacy", source="Grailed", url="https://www.google.com/r")
    clean = _prod("Merino Sweater", "Vince", source="Nordstrom", url="https://nordstrom.com/x")
    assert rec._card(resale)["source_type"] == "resale"
    assert rec._card(clean)["source_type"] == ""


def test_goat_source_field_match_with_redirect_url():
    # P8 polish: live SerpAPI gives source=GOAT + a Google-redirect URL (never goat.com), so
    # the domain belt can't fire — the exact source-field override must catch it.
    redirect = "https://www.google.com/shopping/product/1?ibp=oshop"
    assert classify_source("GOAT", redirect, "Nike", "Air Max 90") == "curated_resale"


def test_goat_title_token_is_not_resale():
    # "goat" in a product title (goat leather) must NOT classify as resale — the override is
    # source-field-only and case-sensitive.
    assert (
        classify_source("Huckberry", "https://huckberry.com/x", "Filson", "Goat Suede Chelsea Boot") == "unclassified"
    )
    assert classify_source("goat", "https://www.google.com/r", "x", "y") == "unclassified"  # lowercase != GOAT


def test_classify_source_tolerates_none_source():
    # The source-field override must not break classify_source's prior None-tolerance — it's a
    # shared harness function (grader/engine) with a `source: str = ""` default.
    assert classify_source(None, "https://grailed.com/x", "brand", "title") == "curated_resale"
    assert classify_source(None, None, None, None) == "unclassified"


def test_compact_shop_products_preserves_source_type():
    # FIX 2 threading: source_type must survive into the later-turn stash (_SHOP_STASH_FIELDS)
    # or a follow-up turn can't frame the pick as secondhand.
    cards = [
        {
            "title": "Wool Coat",
            "brand": "Our Legacy",
            "source": "Grailed",
            "source_type": "resale",
            "price": "$400",
            "product_url": "https://g/x",
            "image_url": "y",
            "category": "outerwear",
        },
        {
            "title": "Sweater",
            "brand": "Vince",
            "source": "Nordstrom",
            "source_type": "",
            "price": "$120",
            "product_url": "https://n/x",
        },
    ]
    stashed = _compact_shop_products(cards)
    assert stashed[0]["source_type"] == "resale"
    assert stashed[1]["source_type"] == ""
    assert "image_url" not in stashed[0]  # compaction still drops the heavy fields


# --- FIX 3: brand fallback for domain-looking source ---------------------------------


def test_looks_like_domain():
    assert rec._looks_like_domain("nordstrom.com")
    assert rec._looks_like_domain("LUISAVIAROMA.COM")
    assert not rec._looks_like_domain("J.Crew")  # dotted brand, not a domain
    assert not rec._looks_like_domain("Nordstrom")
    assert not rec._looks_like_domain("Todd Snyder")


def test_looks_like_domain_strips_country_suffix():
    # R4 P4-C: a trailing region tag ("2tall.com US") must not defeat the domain gate.
    assert rec._looks_like_domain("2tall.com US")
    assert rec._looks_like_domain("2tall.com UK")
    assert rec._looks_like_domain("asos.com EU")
    # But a real two-word brand name is NOT a domain — the suffix strip only removes the tag,
    # leaving a still-non-domain string.
    assert not rec._looks_like_domain("Todd Snyder US")


def test_resolve_brand_title_guess_on_country_suffixed_domain():
    # "2tall.com US" -> treated as a domain -> brand recovered from the title (board acceptance).
    p = FakeProduct(title="Skopes Mens Big Tall Wool Blend Suit Jacket", source="2tall.com US")
    assert rec._resolve_brand(p) == "Skopes"


def test_resolve_brand_title_guess_on_domain_source():
    # Graph miss + domain source -> a rough title proper-noun guess (2-word cap), not the URL.
    p = FakeProduct(title="Madeupbrand Rugged Field Jacket", source="somestore.com")
    assert rec._resolve_brand(p) == "Madeupbrand Rugged"


def test_resolve_brand_keeps_clean_source():
    # A non-domain source that is not a known multi-brand retailer is left untouched (board #19
    # discipline) — no title guessing.
    #
    # The example was "Grailed" until R3 Pass B (CD board #9, defect 3). Grailed sat in domains'
    # CURATED_RESALE_NAMES but not in brands' KNOWN_RETAILERS — two hand-maintained lists of "this
    # name is a merchant" that had drifted — so a Koio sneaker sold through Grailed resolved to
    # brand="Grailed". `_is_known_retailer` now derives from the shared source tiers, which makes
    # Grailed a retailer and this a bad illustration of the rule. The RULE is unchanged; only the
    # example moved to a source that is genuinely neither a domain nor a merchant.
    p = FakeProduct(title="Some Unknown Maker Waxed Trucker Jacket", source="Sunspel Atelier")
    assert rec._resolve_brand(p) == "Sunspel Atelier"


def test_resolve_brand_domain_source_but_lowercase_title_falls_back():
    # No capitalized lead -> no garbage guess; fall back to the source unchanged.
    p = FakeProduct(title="3-pack ribbed crew socks", source="nordstrom.com")
    assert rec._resolve_brand(p) == "nordstrom.com"


def test_resolve_brand_caps_span_at_two_words():
    # P8 polish: over-extraction. The product line (Beatle) past the 2-word brand is dropped.
    p = FakeProduct(title="Rick Owens Beatle Bogun Ankle Boots", source="rickowens.eu")
    assert rec._resolve_brand(p) == "Rick Owens"
    p2 = FakeProduct(title="Rick Owens Temple Pull-On Mega Tractor Boots", source="rickowens.eu")
    assert rec._resolve_brand(p2) == "Rick Owens"


def test_resolve_brand_falls_back_when_no_garment_noun():
    # P8 polish: a bare model line with no garment noun ('Mega Bumper Geobasket') has no
    # brand/product boundary to trust -> fall back to source, not the whole title.
    p = FakeProduct(title="Mega Bumper Geobasket", source="rickowens.eu")
    assert rec._resolve_brand(p) == "rickowens.eu"


def test_resolve_brand_full_title_belt_falls_back():
    # Full-title belt: when even the 2-word guess is ~the whole (short) title, we've probably
    # grabbed the product name itself -> fall back to source, not narrate a garment as a brand.
    p = FakeProduct(title="Acme Tee", source="somestore.com")  # 2 words, has garment noun 'tee'
    assert rec._resolve_brand(p) == "somestore.com"


# --- Integration: all three fixes through recommend_products -------------------------


async def test_recommend_products_applies_all_three_filters(monkeypatch):
    products = [
        _prod("Boys Puffer Jacket", "Nike", source="footlocker.com"),  # FIX 1: dropped
        _prod("Our Legacy Wool Coat", "Our Legacy", source="Grailed", url="https://www.google.com/r"),  # FIX 2
        _prod("Madeupbrand Rugged Field Jacket", "x", source="somestore.com"),  # FIX 3: domain -> guess
        _prod("Filson Mackinaw Cruiser", "Filson", source="filson.com"),  # clean adult
    ]
    monkeypatch.setattr("services.mart.harness.engine.run_spec_through_engine", lambda *a, **k: list(products))
    monkeypatch.setattr(cfg, "EURA_SHOP_AGE_FILTER", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_SOURCE_QUALITY", False)  # flag OFF -> resale flag must still hold
    monkeypatch.setattr(cfg, "EURA_SHOP_TASTE_REORDER", False)

    cards = await rec.recommend_products("field jacket", taste_identity="workwear", resolve_links=False)

    titles = [c["title"] for c in cards]
    assert "Boys Puffer Jacket" not in titles  # FIX 1
    # FIX 2: the Grailed pick carries the resale flag even with source-quality filtering off.
    grailed = [c for c in cards if c["source"] == "Grailed"]
    assert grailed and grailed[0]["source_type"] == "resale"
    # FIX 3: the domain-source pick narrates a brand, not a URL.
    domain_card = [c for c in cards if c["title"].startswith("Madeupbrand")]
    assert domain_card and domain_card[0]["brand"] != "somestore.com"
