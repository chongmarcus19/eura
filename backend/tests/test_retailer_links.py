"""Unit tests for retailer-link + thumbnail enrichment (board #133).

Fully offline: a FAKE resolver stands in for the SerpAPI Immersive Product API, and
fake search results carry (or omit) an immersive_token. Covers the token plumbing
(_parse_product, Product), SearchService.resolve_immersive parsing, the shared
resolve_retailer_links pass (resolve / fallback / footwear thumb), and the two
consumers (shop recommend_products, feed build_feed).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.engine import Product
from services.mart.harness.feed import build_feed
from services.mart.harness.specs import ProductSpec
from services.mart.retailer_links import resolve_retailer_links
from services.mart.search_service import SearchService


# --------------------------------------------------------------------------- #
# fakes                                                                        #
# --------------------------------------------------------------------------- #
def _resolver(mapping):
    """token -> {'link':..,'thumbnails':[..]} ; missing token -> None."""

    def _fn(token):
        return mapping.get(token)

    return _fn


def _raw(pid, title, token="", source="brand.com"):
    return {
        "product_id": pid,
        "title": title,
        "brand": title.split()[0],
        "price": "$80.00",
        "currency": "USD",
        "image_url": "https://img/front.jpg",
        "product_url": f"https://google.com/shopping/{pid}",
        "source": source,
        "immersive_token": token,
    }


def _keyed_search(by_query):
    def _fn(query, brands, max_results, start, max_price=None):
        return by_query.get(query, [])[:max_results]

    return _fn


# --------------------------------------------------------------------------- #
# token plumbing                                                               #
# --------------------------------------------------------------------------- #
def test_parse_product_captures_immersive_token():
    svc = SearchService(api_key="x")
    parsed = svc._parse_product(
        {
            "title": "Florsheim Chelsea Boot",
            "source": "Nordstrom",
            "price": "$120",
            "product_link": "https://google.com/shopping/abc",
            "thumbnail": "https://serpapi.com/x.webp",
            "immersive_product_page_token": "TOK123",
        }
    )
    assert parsed["immersive_token"] == "TOK123"
    assert parsed["product_url"] == "https://google.com/shopping/abc"


def test_parse_product_absent_token_is_empty():
    svc = SearchService(api_key="x")
    parsed = svc._parse_product({"title": "Tee", "source": "Gap", "price": "$20"})
    assert parsed["immersive_token"] == ""


def test_product_carries_token_through_from_raw_and_to_dict():
    p = Product.from_raw(_raw("p1", "Sneaker", token="TOK"))
    assert p.immersive_token == "TOK"
    assert p.to_dict()["immersive_token"] == "TOK"
    # absent -> empty (the offline no-op guarantee)
    assert Product.from_raw({"title": "x"}).immersive_token == ""


# --------------------------------------------------------------------------- #
# SearchService.resolve_immersive parsing                                      #
# --------------------------------------------------------------------------- #
class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


_MULTI_STORE_PAYLOAD = {
    "product_results": {
        # SerpAPI orders `stores` "Best price" first, which is why the off-price merchant leads
        # here. That ordering is the Problem 17 defect in miniature, and this fixture predates the
        # fix: it was written to pin "take stores[0]".
        "stores": [
            {"name": "Nordstrom Rack", "link": "https://nordstromrack.com/s/boot/123"},
            {"name": "Zappos", "link": "https://zappos.com/p/boot"},
        ],
        "thumbnails": ["https://gstatic/a", "https://gstatic/side", "https://gstatic/c"],
    }
}


def test_resolve_immersive_picks_the_best_store_not_the_first(monkeypatch):
    # R3 Pass B (Step 17) — CONTRACT CHANGE, not a rewritten expectation. `stores[0]` is the
    # cheapest merchant, not the best one; the link now goes to the highest source tier available.
    import services.mart.search_service as ss

    monkeypatch.setattr(ss.requests, "get", lambda *a, **k: _FakeResp(_MULTI_STORE_PAYLOAD))
    svc = SearchService(api_key="x")
    out = svc.resolve_immersive("TOK")
    assert out["link"] == "https://zappos.com/p/boot"  # clean retailer beats the off-price lead
    assert out["thumbnails"][1] == "https://gstatic/side"


def test_resolve_immersive_always_picks_the_best_store_now_that_the_flag_is_gone(monkeypatch):
    """FLAG-REMOVAL SAFETY NET (R4 Pass C). This used to pin the pre-Pass-B first-store-with-a-link
    behaviour one env var away. `EURA_MART_BEST_STORE` shipped ON by config default and is now baked
    in, so the assertion is inverted: best-store selection must be unconditional. `resolve_immersive`
    is shared by the feed, the shop and the look resolver, so a missed call site would regress all
    three — this is what catches it."""
    import services.mart.search_service as ss
    import utils.config as cfg

    assert not hasattr(cfg, "EURA_MART_BEST_STORE"), "flag must be gone, not defaulted"
    monkeypatch.setattr(ss.requests, "get", lambda *a, **k: _FakeResp(_MULTI_STORE_PAYLOAD))
    out = SearchService(api_key="x").resolve_immersive("TOK")
    assert out["link"] != "https://nordstromrack.com/s/boot/123", "the first-store branch is deleted"
    assert out["thumbnails"][1] == "https://gstatic/side"


def test_resolve_immersive_no_key_returns_none():
    svc = SearchService(api_key=None)
    assert svc.resolve_immersive("TOK") is None


def test_resolve_immersive_empty_token_returns_none():
    svc = SearchService(api_key="x")
    assert svc.resolve_immersive("") is None


def test_resolve_immersive_network_error_returns_none(monkeypatch):
    import services.mart.search_service as ss

    def _boom(*a, **k):
        raise ss.requests.exceptions.RequestException("timeout")

    monkeypatch.setattr(ss.requests, "get", _boom)
    svc = SearchService(api_key="x", max_retries=0)
    assert svc.resolve_immersive("TOK") is None


def test_resolve_immersive_skips_store_with_empty_link(monkeypatch):
    # Real responses sometimes have a first store with no link — take the next that has one.
    payload = {
        "product_results": {
            "stores": [
                {"name": "NoLink Shop", "link": ""},
                {"name": "Real Retailer", "link": "https://realstore.com/p"},
            ],
            "thumbnails": [],
        }
    }
    import services.mart.search_service as ss

    monkeypatch.setattr(ss.requests, "get", lambda *a, **k: _FakeResp(payload))
    assert SearchService(api_key="x").resolve_immersive("TOK")["link"] == "https://realstore.com/p"


def test_resolve_immersive_none_when_no_link_and_no_thumbnails(monkeypatch):
    # No usable data -> None, so the caller keeps the existing Google link (graceful).
    payload = {"product_results": {"stores": [{"name": "X", "link": ""}], "thumbnails": []}}
    import services.mart.search_service as ss

    monkeypatch.setattr(ss.requests, "get", lambda *a, **k: _FakeResp(payload))
    assert SearchService(api_key="x").resolve_immersive("TOK") is None


def test_resolve_immersive_accepts_single_thumbnail_string(monkeypatch):
    payload = {
        "product_results": {
            "stores": [],
            "thumbnails": "https://gstatic/single.jpg",
        }
    }
    import services.mart.search_service as ss

    monkeypatch.setattr(ss.requests, "get", lambda *a, **k: _FakeResp(payload))
    assert SearchService(api_key="x").resolve_immersive("TOK")["thumbnails"] == [
        "https://gstatic/single.jpg"
    ]


# --------------------------------------------------------------------------- #
# resolve_retailer_links — the shared pass                                     #
# --------------------------------------------------------------------------- #
def test_no_resolver_is_noop():
    items = [{"immersive_token": "T", "url": "g", "product_url": "g", "image_url": "i"}]
    out = asyncio.run(resolve_retailer_links(items, resolver=None))
    assert out[0]["url"] == "g" and "retailer_url" not in out[0]


def test_empty_items_is_noop():
    assert asyncio.run(resolve_retailer_links([], resolver=_resolver({"T": {"link": "r"}}))) == []


def test_footwear_thumb_swaps_even_when_no_retailer_link():
    # link resolution can fail/be absent while thumbnails resolve — the footwear thumb
    # swap must still happen, and with no link there's no retailer_url marker.
    items = [{"immersive_token": "T", "product_url": "g", "image_url": "front", "title": "Suede Boots"}]
    resolved = {"T": {"link": "", "thumbnails": ["a", "side"]}}
    out = asyncio.run(resolve_retailer_links(items, resolver=_resolver(resolved)))
    assert out[0]["image_url"] == "side"
    assert out[0]["product_url"] == "g" and "retailer_url" not in out[0]


def test_mixed_batch_each_item_handled_independently():
    # The real call passes the WHOLE feed at once: a footwear+token item, a no-token item,
    # and a non-footwear+token item must each resolve correctly in one gather.
    items = [
        {"immersive_token": "B", "url": "g1", "product_url": "g1", "image_url": "f1", "title": "Chukka Boots"},
        {"immersive_token": "", "url": "g2", "product_url": "g2", "image_url": "f2", "title": "Plain Tee"},
        {"immersive_token": "K", "url": "g3", "product_url": "g3", "image_url": "f3", "title": "Merino Sweater"},
    ]
    resolved = {
        "B": {"link": "https://store.com/boot", "thumbnails": ["x", "side"]},
        "K": {"link": "https://store.com/knit", "thumbnails": ["y", "z"]},
    }
    out = asyncio.run(resolve_retailer_links(items, resolver=_resolver(resolved)))
    assert out[0]["url"] == "https://store.com/boot" and out[0]["image_url"] == "side"  # footwear: link + thumb
    assert out[1]["url"] == "g2" and "retailer_url" not in out[1]  # no token: untouched
    assert out[2]["url"] == "https://store.com/knit" and out[2]["image_url"] == "f3"  # non-footwear: link only


def test_item_without_token_is_untouched():
    items = [{"immersive_token": "", "url": "g", "product_url": "g", "image_url": "i", "title": "Tee"}]
    out = asyncio.run(resolve_retailer_links(items, resolver=_resolver({"T": {"link": "r"}})))
    assert out[0]["url"] == "g" and "retailer_url" not in out[0]


def test_resolved_link_repoints_url_and_marks_retailer():
    items = [{"immersive_token": "T", "url": "g", "product_url": "g", "image_url": "i", "title": "Crewneck"}]
    out = asyncio.run(resolve_retailer_links(items, resolver=_resolver({"T": {"link": "https://realstore.com/x"}})))
    assert out[0]["url"] == "https://realstore.com/x"
    assert out[0]["product_url"] == "https://realstore.com/x"
    assert out[0]["retailer_url"] == "https://realstore.com/x"
    # non-footwear keeps its original image
    assert out[0]["image_url"] == "i"


def test_footwear_swaps_to_nonprimary_thumbnail_by_title():
    items = [{"immersive_token": "T", "product_url": "g", "image_url": "front", "title": "Leather Chelsea Boots"}]
    resolved = {"T": {"link": "https://store.com/boot", "thumbnails": ["front2", "side", "back"]}}
    out = asyncio.run(resolve_retailer_links(items, resolver=_resolver(resolved)))
    assert out[0]["image_url"] == "side"  # thumbnails[1]


def test_footwear_by_category_slug():
    items = [{"immersive_token": "T", "product_url": "g", "image_url": "front", "category": "sneakers", "title": "X"}]
    resolved = {"T": {"link": "https://store.com/s", "thumbnails": ["a", "b"]}}
    out = asyncio.run(resolve_retailer_links(items, resolver=_resolver(resolved)))
    assert out[0]["image_url"] == "b"


def test_non_footwear_keeps_primary_image():
    items = [{"immersive_token": "T", "product_url": "g", "image_url": "front", "title": "Merino Sweater"}]
    resolved = {"T": {"link": "https://store.com/k", "thumbnails": ["a", "b", "c"]}}
    out = asyncio.run(resolve_retailer_links(items, resolver=_resolver(resolved)))
    assert out[0]["image_url"] == "front"
    assert out[0]["image_urls"] == ["front", "a", "b", "c"]


def test_oxford_shirt_is_not_footwear():
    # Regression (found live): "oxford" names a shoe AND a shirt fabric; an oxford-cloth
    # shirt must NOT get a footwear thumbnail swap. (derby/chelsea are likewise excluded;
    # a chelsea/derby BOOT still matches via "boot".)
    for title in ("J.Crew Oxford Cloth Button-Down Shirt", "Brooks Brothers Derby Stripe Shirt"):
        items = [{"immersive_token": "T", "product_url": "g", "image_url": "front", "title": title}]
        resolved = {"T": {"link": "https://store.com/s", "thumbnails": ["a", "b", "c"]}}
        out = asyncio.run(resolve_retailer_links(items, resolver=_resolver(resolved)))
        assert out[0]["image_url"] == "front", f"{title!r} wrongly treated as footwear"


def test_footwear_single_thumbnail_not_swapped():
    items = [{"immersive_token": "T", "product_url": "g", "image_url": "front", "title": "Boots"}]
    resolved = {"T": {"link": "https://store.com/b", "thumbnails": ["only"]}}
    out = asyncio.run(resolve_retailer_links(items, resolver=_resolver(resolved)))
    assert out[0]["image_url"] == "front"  # need >= 2 to swap


def test_footwear_gallery_starts_with_the_selected_card_image_and_dedupes():
    items = [
        {
            "immersive_token": "T",
            "product_url": "g",
            "image_url": "front",
            "image_urls": ["front"],
            "title": "Leather Boots",
        }
    ]
    resolved = {"T": {"link": "https://store.com/b", "thumbnails": ["front", "side", "back"]}}

    out = asyncio.run(resolve_retailer_links(items, resolver=_resolver(resolved)))

    assert out[0]["image_url"] == "side"
    assert out[0]["image_urls"] == ["side", "front", "back"]


def test_resolver_returning_none_is_graceful():
    items = [{"immersive_token": "T", "product_url": "g", "image_url": "i", "title": "Tee"}]
    out = asyncio.run(resolve_retailer_links(items, resolver=_resolver({})))  # token T not in map
    assert out[0]["product_url"] == "g" and "retailer_url" not in out[0]


def test_resolver_raising_is_graceful():
    def _boom(token):
        raise RuntimeError("kaboom")

    items = [{"immersive_token": "T", "product_url": "g", "image_url": "i", "title": "Tee"}]
    out = asyncio.run(resolve_retailer_links(items, resolver=_boom))
    assert out[0]["product_url"] == "g" and "retailer_url" not in out[0]


# --------------------------------------------------------------------------- #
# consumer wiring                                                              #
# --------------------------------------------------------------------------- #
def test_recommend_products_resolves_links_and_strips_token(monkeypatch):
    # Pinned explicitly rather than left to the default: EURA_SHOP_DEFER_LINKS now ships ON, which
    # moves resolution to the caller (controller/shop_transport). This test is the INLINE contract,
    # so it states the flag it is testing instead of inheriting whatever the default happens to be.
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_SHOP_DEFER_LINKS", False)

    import services.mart.recommend as rec

    by_query = {"mens leather boots": [_raw("b1", "Thursday Captain Boots", token="TOK")]}
    monkeypatch.setattr(rec, "_get_search_fn", lambda: _keyed_search(by_query))
    resolver = _resolver({"TOK": {"link": "https://thursdayboots.com/captain", "thumbnails": ["f", "side"]}})

    cards = asyncio.run(rec.recommend_products("leather boots", gender="men", category="boots", link_resolver=resolver))
    assert cards, "expected at least one card"
    c = cards[0]
    assert c["product_url"] == "https://thursdayboots.com/captain"
    assert c["retailer_url"] == "https://thursdayboots.com/captain"
    assert c["image_url"] == "side"  # footwear thumb swap
    assert "immersive_token" not in c  # popped before returning to the handler


def test_deferred_links_keep_the_token_the_caller_needs(monkeypatch):
    """The DEFERRED contract, and the token is the whole reason it is separate from
    `resolve_links=False`.

    Deferring returns the card unresolved but keeps `immersive_token`, because that token is the
    input `resolve_cards_in_place` needs a moment later. `resolve_links=False` means "nobody will
    ever resolve this" and pops the token. Conflating the two would leave the deferred cards
    permanently pointing at Google's interstitial with no way to fix them."""
    import utils.config as cfg

    monkeypatch.setattr(cfg, "EURA_SHOP_DEFER_LINKS", True)
    monkeypatch.setattr(cfg, "EURA_SHOP_PUSH_ON_COMPLETE", True)

    import services.mart.recommend as rec

    by_query = {"mens leather boots": [_raw("b1", "Thursday Captain Boots", token="TOK")]}
    monkeypatch.setattr(rec, "_get_search_fn", lambda: _keyed_search(by_query))
    resolver = _resolver({"TOK": {"link": "https://thursdayboots.com/captain", "thumbnails": ["f", "side"]}})

    cards = asyncio.run(rec.recommend_products("leather boots", gender="men", category="boots", link_resolver=resolver))
    assert cards, "expected at least one card"
    c = cards[0]
    assert c["product_url"].startswith("https://google.com/shopping/"), "not resolved yet — that is the point"
    assert c["immersive_token"] == "TOK", "the caller cannot resolve without it"

    # ...and the caller finishing the job gets the same result the inline path would have.
    asyncio.run(rec.resolve_cards_in_place(cards, resolver))
    assert cards[0]["product_url"] == "https://thursdayboots.com/captain"
    assert "immersive_token" not in cards[0]


def test_recommend_products_resolve_links_off_keeps_google_link(monkeypatch):
    import services.mart.recommend as rec

    by_query = {"mens tee": [_raw("t1", "Buck Mason Tee", token="TOK")]}
    monkeypatch.setattr(rec, "_get_search_fn", lambda: _keyed_search(by_query))
    cards = asyncio.run(rec.recommend_products("tee", gender="men", category="tees", resolve_links=False))
    assert cards[0]["product_url"].startswith("https://google.com/shopping/")
    assert "retailer_url" not in cards[0]
    assert "immersive_token" not in cards[0]


def test_build_feed_resolves_links_on_final_items():
    by_query = {
        "mens boots": [_raw("b1", "Red Wing Iron Ranger Boots", token="TOKB")],
        "mens tee": [_raw("t1", "Buck Mason Tee", token="TOKT")],
    }
    needs = [
        ProductSpec(
            spec_id="n1",
            query="mens boots",
            intent="open",
            category="boots",
            constraints={"budget_max": 400, "currency": "USD"},
            user_context={"taste_identity": "x"},
        ),
        ProductSpec(
            spec_id="n2",
            query="mens tee",
            intent="open",
            category="tees",
            constraints={"budget_max": 100, "currency": "USD"},
            user_context={"taste_identity": "x"},
        ),
    ]
    resolver = _resolver(
        {
            "TOKB": {"link": "https://redwingshoes.com/iron-ranger", "thumbnails": ["f", "side"]},
            "TOKT": {"link": "https://buckmason.com/tee", "thumbnails": ["a", "b"]},
        }
    )
    res = asyncio.run(
        build_feed(needs, "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False, link_resolver=resolver)
    )
    by_title = {f["title"]: f for f in res["feed"]}
    boot = by_title["Red Wing Iron Ranger Boots"]
    assert boot["url"] == "https://redwingshoes.com/iron-ranger"
    assert boot["retailer_url"] == "https://redwingshoes.com/iron-ranger"
    assert boot["image_url"] == "side"  # footwear thumb swap
    tee = by_title["Buck Mason Tee"]
    assert tee["url"] == "https://buckmason.com/tee"
    assert tee["image_url"] == "https://img/front.jpg"  # not footwear -> primary kept
    assert res["link_calls"] == 2  # one Immersive call per tokened final item (cost visibility)


def test_build_feed_resolve_links_off_keeps_google_link():
    by_query = {"mens tee": [_raw("t1", "Buck Mason Tee", token="TOK")]}
    needs = [
        ProductSpec(
            spec_id="n1",
            query="mens tee",
            intent="open",
            category="tees",
            constraints={"budget_max": 100, "currency": "USD"},
            user_context={"taste_identity": "x"},
        )
    ]
    res = asyncio.run(
        build_feed(needs, "raw_serpapi", search_fn=_keyed_search(by_query), with_taste=False, resolve_links=False)
    )
    item = res["feed"][0]
    assert item["url"].startswith("https://google.com/shopping/")
    assert item["retailer_url"] is None
