"""Contract test: the harness→app REST serializer (`services/mart/app_feed.py`) must
produce EVERY field the frozen frontend type (`frontend/src/services/api/mart.types.ts`)
requires, plus a stable `product_id`, plus the Look container.

This is the §4.1c guardrail (docs/design/EURA_MART_SLICE1_RESPONSE_CONTRACT.md). It locks the
mapping so the Slice-1 fork-merge can't silently drop a field the iOS app reads — the drift
CLASS that killed `cv_gate` (backend serving a shape the client no longer matched). It does
NOT boot a route or a DB; it drives the pure serializer over a hand-built blended feed.

The required-field lists are PARSED from `mart.types.ts` (so a new required field added to
the TS interface fails this test until the serializer provides it). If that file is absent —
a backend-only checkout — it falls back to a frozen list, and when the TS file IS present the
frozen list is asserted to be a subset of it, so the two can't drift apart unnoticed.

Run:  cd backend && pytest tests/test_mart_app_contract.py -q
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.app_feed import (
    _is_cart_url,
    build_app_feed_response,
    serialize_item,
    serialize_look,
    serialize_look_item,
)
from services.mart.harness.feed_blend import look_to_feed_entry
from services.mart.harness.looks_resolver import _summary as looks_resolver_summary

REPO_ROOT = Path(__file__).parent.parent.parent
MART_TYPES_TS = REPO_ROOT / "frontend" / "src" / "services" / "api" / "mart.types.ts"

# Frozen fallback (used only if mart.types.ts is absent). Kept as the last-known REQUIRED
# (non-optional) fields of each interface. When the TS file IS present, these must be a
# subset of the parsed required set (asserted below) — so this list can't rot silently.
FROZEN_MARTPRODUCT_REQUIRED = {
    "product_id",
    "title",
    "brand",
    "price",
    "currency",
    "image_url",
    "product_url",
    "source",
    "rating",
    "reviews",
    # `origin` is the non-null taste-first key that replaced the retired `gap_id` (PR D tail).
    "origin",
    "mode",
}
FROZEN_FEEDRESPONSE_REQUIRED = {
    "mode",
    "item_count",
    "closet_size",
    "items",
    "message",
    "page",
    "has_more",
}

# The retired closet-gap fields the harness doesn't produce. PR D tail deleted the five inert
# ones (gap_id→origin rename; gap_title/integration_score/outfit_unlock_count/best_pairings/
# is_favorite_brand dropped from the frozen TS type). `mode` survives — pinned to "starter" so
# shipped clients don't fire the retired /mart/feed/item scoring fetch (see serialize_item).
DEPRECATE_KEEP = {"mode"}


def _parse_interface_required(ts_src: str, name: str) -> set[str]:
    """Required (non-`?`) field names of a TS `export interface <name> { ... }` block."""
    m = re.search(rf"export interface {re.escape(name)}\s*\{{(.*?)\n\}}", ts_src, re.DOTALL)
    if not m:
        raise AssertionError(f"interface {name} not found in mart.types.ts")
    body = m.group(1)
    required: set[str] = set()
    for line in body.splitlines():
        line = line.strip()
        # a field line looks like `name: Type;` or `name?: Type;`
        fm = re.match(r"([A-Za-z_][A-Za-z0-9_]*)(\??):", line)
        if fm and fm.group(2) != "?":
            required.add(fm.group(1))
    return required


def _required_fields() -> tuple[set[str], set[str]]:
    """(MartProduct required, MartFeedResponse required) — parsed from TS, frozen fallback."""
    if not MART_TYPES_TS.exists():
        return set(FROZEN_MARTPRODUCT_REQUIRED), set(FROZEN_FEEDRESPONSE_REQUIRED)
    ts = MART_TYPES_TS.read_text(encoding="utf-8", errors="ignore")
    product = _parse_interface_required(ts, "MartProduct")
    feed = _parse_interface_required(ts, "MartFeedResponse")
    # The frozen lists must not drift from the live TS type.
    assert product >= FROZEN_MARTPRODUCT_REQUIRED, (
        f"frozen MartProduct list drifted from TS; missing in TS: {FROZEN_MARTPRODUCT_REQUIRED - product}"
    )
    assert feed >= FROZEN_FEEDRESPONSE_REQUIRED, (
        f"frozen MartFeedResponse list drifted from TS; missing in TS: {FROZEN_FEEDRESPONSE_REQUIRED - feed}"
    )
    return product, feed


# --------------------------------------------------------------------------- #
# Fixtures — a hand-built blended feed mirroring build_blended_feed's shape     #
# (with the §1 product_id propagation applied), no engine / LLM / SerpAPI.      #
# --------------------------------------------------------------------------- #
def _standalone_entry(**over) -> dict:
    base = {
        "type": "item",
        "category": "outerwear",
        "need": "affinity_overcoat",
        "origin": "affinity",
        "rationale": "leans into your old-money lane",
        "score": 0.82,
        "product_id": "serp-abc-123",
        "title": "Wool Overcoat",
        "brand": "A.P.C.",
        "price": "$450",
        "price_currency": "USD",
        "rating": 4.6,
        "reviews": 42,
        "source": "apc.com",
        "url": "https://google/shopping/overcoat",
        "image_url": "https://img/overcoat.jpg",
        "retailer_url": "https://apc.com/overcoat",
    }
    base.update(over)
    return base


def _look_entry(**over) -> dict:
    base = {
        "type": "look",
        "look_id": "old_money_weekend",
        "name": "Old Money Weekend",
        "taste_lane": "old-money",
        "palette": "earthy neutrals",
        "silhouette": "relaxed",
        "eura_pov": "quiet-luxury weekend",
        "item_count": 2,
        "role_total": 3,
        "covered": 2,
        "complete": False,
        "set_score": 0.8,
        "set_coherence": 0.88,
        "items": [
            {
                "slot": "layer",
                "category": "knitwear",
                "descriptor": "lambswool sweater",
                "eura_pov": "the anchor",
                "role_score": 0.8,
                "on_color": True,
                "product_id": "serp-knit-1",
                "title": "Lambswool Sweater",
                "brand": "A.P.C.",
                "price": "$200",
                "source": "apc.com",
                "url": "https://g/knit",
                "image_url": "https://img/knit.jpg",
                "retailer_url": "https://apc.com/knit",
            },
            {  # NO product_id → must synthesize a stable id
                "slot": "bottom",
                "category": "trousers",
                "descriptor": "pleated wool trouser",
                "eura_pov": "the base",
                "role_score": 0.75,
                "on_color": True,
                "title": "Pleated Trouser",
                "brand": "Drake's",
                "price": "$260",
                "source": "drakes.com",
                "url": "https://g/trouser",
                "image_url": "https://img/trouser.jpg",
            },
        ],
    }
    base.update(over)
    return base


def _blend(**over) -> dict:
    look = _look_entry()
    item = _standalone_entry()
    base = {
        "feed": [look, item],  # canonical order: looks lead, then items
        "looks": [look],
        "items": [item],
        "size": 2,
        "ratio": "1:1",
        "thin": False,
        "origins": {"looks": 1, "affinity": 1},
    }
    base.update(over)
    return base


# --------------------------------------------------------------------------- #
# Tests                                                                        #
# --------------------------------------------------------------------------- #
def test_feed_response_has_every_required_field():
    _, feed_required = _required_fields()
    data = build_app_feed_response(_blend(), closet_size=7)
    missing = feed_required - set(data)
    assert not missing, f"serializer dropped required MartFeedResponse fields: {missing}"


def test_each_item_has_every_required_martproduct_field():
    product_required, _ = _required_fields()
    data = build_app_feed_response(_blend())
    assert data["items"], "expected at least one standalone item"
    for it in data["items"]:
        missing = product_required - set(it)
        assert not missing, f"item dropped required MartProduct fields: {missing}"


def test_deprecate_keep_fields_present_with_safe_defaults():
    it = serialize_item(_standalone_entry())
    for f in DEPRECATE_KEEP:
        assert f in it, f"never-remove field {f!r} was dropped"
    # "starter", NOT "gap": mode==="gap" makes shipped clients fire the retired
    # /mart/feed/item scoring fetch on every card tap (see serialize_item's mode note).
    assert it["mode"] == "starter"
    assert it["origin"]  # non-null (keyExtractor / analytics) — the gap_id replacement
    # the five inert fields are gone from the serialized shape (PR D tail).
    for dropped in ("gap_id", "gap_title", "integration_score", "outfit_unlock_count", "best_pairings"):
        assert dropped not in it, f"retired field {dropped!r} should no longer be serialized"


def test_origin_falls_back_to_non_null_when_entry_omits_it():
    # `origin` replaced `gap_id` as the keyExtractor / analytics key — it MUST be non-null even
    # when the harness entry has None, "", or no origin at all, or a null key would orphan
    # bookmarks. This pins the `entry.get("origin") or _DEFAULT_ORIGIN` fallback.
    assert serialize_item(_standalone_entry(origin=None))["origin"] == "affinity"
    assert serialize_item(_standalone_entry(origin=""))["origin"] == "affinity"
    absent = _standalone_entry()
    absent.pop("origin")
    assert serialize_item(absent)["origin"] == "affinity"
    # a real origin is preserved, not overwritten by the default.
    assert serialize_item(_standalone_entry(origin="enhancement"))["origin"] == "enhancement"


def test_feed_level_mode_is_starter():
    # feed-level mode drives renderHeader; "gap" would show a stale gap banner.
    assert build_app_feed_response(_blend())["mode"] == "starter"


def test_product_id_serpapi_wins_and_is_non_empty():
    it = serialize_item(_standalone_entry(product_id="serp-xyz"))
    assert it["product_id"] == "serp-xyz"


def test_product_id_synthesized_when_missing_and_stable():
    e = _standalone_entry(title="Mystery Coat", source="shop.example")
    e.pop("product_id")
    a = serialize_item(e)["product_id"]
    b = serialize_item(dict(e))["product_id"]
    assert a.startswith("syn_")
    assert a == b, "synthetic product_id must be stable for the same (title, source)"
    # a different product → a different id
    other = serialize_item(_standalone_entry(product_id="", title="Other", source="x.com"))
    assert other["product_id"] != a


def test_live_product_fields_mapped():
    it = serialize_item(_standalone_entry())
    assert it["title"] == "Wool Overcoat"
    assert it["brand"] == "A.P.C."
    assert it["currency"] == "USD"
    # resolved retailer link wins over the Google Shopping url
    assert it["product_url"] == "https://apc.com/overcoat"
    assert it["category"] == "outerwear"  # additive harness-native field
    assert it["origin"] == "affinity"


def test_currency_defaults_to_usd_when_absent():
    e = _standalone_entry()
    e.pop("price_currency")
    assert serialize_item(e)["currency"] == "USD"


def test_look_container_serialized_not_flattened():
    data = build_app_feed_response(_blend())
    assert len(data["looks"]) == 1, "look must appear in the additive looks[] array"
    look = data["looks"][0]
    assert look["type"] == "look"
    assert look["look_id"] == "old_money_weekend"
    assert look["product_id"] == "look:old_money_weekend"  # keyed as one unit
    assert look["item_count"] == 2
    assert len(look["items"]) == 2
    # a look's pieces do NOT leak into the standalone grid
    grid_ids = {it["product_id"] for it in data["items"]}
    assert "serp-knit-1" not in grid_ids


def test_look_items_carry_product_id():
    look = build_app_feed_response(_blend())["looks"][0]
    ids = [it["product_id"] for it in look["items"]]
    assert all(pid for pid in ids), "every look item needs a non-empty product_id"
    assert ids[0] == "serp-knit-1"
    assert ids[1].startswith("syn_")  # the piece without a SerpAPI id


def test_pagination_is_one_drop_no_pages():
    data = build_app_feed_response(_blend())
    assert data["page"] == 1
    assert data["has_more"] is False


def test_item_order_preserved_for_diffable_persistence():
    # two standalone items → response items[] follows feed order (position = index),
    # so the later delta surface can diff on (product_id, index).
    a = _standalone_entry(product_id="p1", title="A")
    b = _standalone_entry(product_id="p2", title="B")
    data = build_app_feed_response(_blend(feed=[a, b], looks=[], items=[a, b]))
    assert [it["product_id"] for it in data["items"]] == ["p1", "p2"]


def test_empty_feed_is_valid():
    data = build_app_feed_response(_blend(feed=[], looks=[], items=[]))
    assert data["items"] == []
    assert data["looks"] == []
    assert data["item_count"] == 0
    _, feed_required = _required_fields()
    assert not (feed_required - set(data))


def test_none_blend_yields_valid_empty_drop_never_raises():
    # The route must not 500 on a feed that didn't build — a None/empty blend serializes to a
    # valid (empty) MartFeedResponse rather than raising AttributeError.
    _, feed_required = _required_fields()
    for blend in (None, {}):
        data = build_app_feed_response(blend, closet_size=3)
        assert not (feed_required - set(data)), f"required fields missing for blend={blend!r}"
        assert data["items"] == [] and data["looks"] == []
        assert data["item_count"] == 0 and data["closet_size"] == 3
        assert data["page"] == 1 and data["has_more"] is False


# --------------------------------------------------------------------------- #
# Provenance — a field must come from the RIGHT source key, not just be present. #
# (A pure key-membership check would pass `"image_url": entry.get("thumbnail")`.) #
# --------------------------------------------------------------------------- #
def test_item_fields_sourced_from_correct_keys():
    # every source key gets a DISTINCT sentinel; decoys ("thumbnail", "product_url") are
    # present but wrong — the serializer must not pick them up.
    e = {
        "type": "item",
        "product_id": "PID",
        "title": "TITLE",
        "brand": "BRAND",
        "price": "PRICE",
        "price_currency": "EUR",
        "rating": 3.3,
        "reviews": 7,
        "source": "SOURCE",
        "url": "URL",
        "retailer_url": "RETAILER",
        "image_url": "IMAGE",
        "origin": "ORIGIN",
        "rationale": "RATIONALE",
        "category": "CATEGORY",
        # decoys the serializer must ignore
        "thumbnail": "WRONG_IMAGE",
        "product_url": "WRONG_URL",
    }
    it = serialize_item(e)
    assert it["product_id"] == "PID"
    assert it["title"] == "TITLE"
    assert it["brand"] == "BRAND"
    assert it["price"] == "PRICE"
    assert it["currency"] == "EUR"  # from price_currency, not hardwired USD
    assert it["rating"] == 3.3
    assert it["reviews"] == 7
    assert it["source"] == "SOURCE"
    assert it["image_url"] == "IMAGE"  # NOT the "thumbnail" decoy
    assert it["image_urls"] == ["IMAGE"]
    assert it["product_url"] == "RETAILER"  # retailer_url wins over url/product_url decoy
    assert it["gap_category"] == "CATEGORY"  # from category
    assert it["rationale"] == "RATIONALE"  # taste-first copy source (gap_title retired)
    assert it["origin"] == "ORIGIN"  # non-null key sourced from origin (gap_id retired)


def test_item_serializes_the_full_image_gallery():
    entry = _standalone_entry(
        image_url="https://img/front.jpg",
        image_urls=["https://img/front.jpg", "https://img/back.jpg"],
    )
    assert serialize_item(entry)["image_urls"] == [
        "https://img/front.jpg",
        "https://img/back.jpg",
    ]


def test_product_url_falls_back_to_url_when_no_retailer_url():
    e = _standalone_entry(retailer_url=None)
    assert serialize_item(e)["product_url"] == "https://google/shopping/overcoat"


# --------------------------------------------------------------------------- #
# The cart-URL backstop. `catalog_mapper` is where cart links are prevented;    #
# this is the belt-and-braces guard for a mapper regression, a Shopify response #
# shape change, or a future retrieval engine that mints one.                    #
# --------------------------------------------------------------------------- #

CART = "https://us.sunspel.com/cart/45672032862260:1?_gsid=abc"
PRODUCT = "https://us.sunspel.com/products/linen-shirt?variant=45672032862260"


@pytest.mark.parametrize(
    "url",
    [
        CART,
        "https://shop.example/cart",
        "https://shop.example/checkout",
        "https://shop.example/checkouts/abc123",
        "https://shop.example/x?add-to-cart=991",
    ],
)
def test_cart_urls_are_recognised(url):
    assert _is_cart_url(url)


@pytest.mark.parametrize(
    "url",
    [
        PRODUCT,
        # THE FALSE-POSITIVE CLASS a substring match would condemn. Both are legitimate product
        # slugs, and losing a card's real destination is worse than the cart it was fixing.
        "https://shop.example/products/checkout-tote",
        "https://shop.example/products/go-cart-tee",
        "https://google/shopping/overcoat",
        "",
        None,
        12345,
    ],
)
def test_product_pages_are_not_flagged(url):
    assert not _is_cart_url(url)


def test_cart_retailer_url_is_demoted_to_the_product_page():
    it = serialize_item(_standalone_entry(retailer_url=CART, url=PRODUCT))
    assert it["product_url"] == PRODUCT


def test_a_cart_only_item_still_ships_its_link():
    """NEVER DROP THE ITEM. A card pointing at a cart beats no card, and a silent filter here
    would subtract from the drop with nothing in the short-reason instrumentation able to say
    why."""
    it = serialize_item(_standalone_entry(retailer_url=CART, url=CART))
    assert it["product_url"] == CART
    it = serialize_item(_standalone_entry(retailer_url=CART, url=None))
    assert it["product_url"] == CART


def test_the_backstop_does_not_disturb_the_ordinary_answer():
    """retailer_url still wins over url — board #133, unchanged."""
    it = serialize_item(_standalone_entry())
    assert it["product_url"] == "https://apc.com/overcoat"


def test_look_items_get_the_same_backstop():
    """A look's pieces are bought the same way its standalone cousins are."""
    piece = {"title": "Linen Shirt", "source": "Sunspel", "retailer_url": CART, "url": PRODUCT}
    assert serialize_look_item(piece)["product_url"] == PRODUCT


# --------------------------------------------------------------------------- #
# data.reactions — the client's card lock, rehydrated from server truth.        #
# The JOIN is the whole risk: the ledger keys on `product_identity` and the wire #
# keys on `product_id`, and a mismatch is a silent miss (every card reads        #
# un-reacted) rather than an error.                                             #
# --------------------------------------------------------------------------- #


def test_reactions_are_keyed_by_the_wire_product_id():
    from services.mart.harness.identity import product_identity

    entry = _standalone_entry()
    blend = {"feed": [entry]}
    ledger = {product_identity(entry): "positive"}

    data = build_app_feed_response(blend, reactions=ledger)
    pid = data["items"][0]["product_id"]
    assert data["reactions"] == {pid: "positive"}, "must key on the id the card carries"


def test_reactions_join_a_look_on_its_look_prefixed_id():
    entry = _look_entry()
    data = build_app_feed_response({"feed": [entry]}, reactions={("look", "old_money_weekend"): "positive"})
    assert data["reactions"] == {data["looks"][0]["product_id"]: "positive"}
    assert data["looks"][0]["product_id"].startswith("look:")


def test_reactions_ignore_cards_that_are_not_in_this_drop():
    data = build_app_feed_response({"feed": [_standalone_entry()]}, reactions={("other", "card"): "negative"})
    assert data["reactions"] == {}


def test_reactions_is_always_present_even_when_empty():
    """A client must never have to tell 'no reactions' apart from 'field missing'."""
    assert build_app_feed_response({"feed": [_standalone_entry()]})["reactions"] == {}
    assert build_app_feed_response(None)["reactions"] == {}


def test_reactions_round_trip_through_the_real_mart_method():
    """The producer and the consumer of this key, joined for real — a hand-built dict on both
    sides would agree with itself while the two real functions drifted apart."""
    from services.mart.harness.mart import Mart

    entry = _standalone_entry()
    mart = Mart({"taste_identity": "minimalist"}, looks=[])
    mart.saved_collection = [entry]
    mart.disliked_items = []

    data = build_app_feed_response({"feed": [entry]}, reactions=mart.reactions())
    assert data["reactions"] == {data["items"][0]["product_id"]: "positive"}


# --------------------------------------------------------------------------- #
# The blocker guard (§1): product_id must survive the REAL resolver→blend hops, #
# not just a hand-built fixture. These import the real functions so the         #
# whitelist in looks_resolver._summary can't silently drop product_id again.    #
# --------------------------------------------------------------------------- #
def test_looks_resolver_summary_carries_product_id_and_currency():
    # _summary is the hop that used to drop these — it whitelists fields, so a future edit
    # that removes them re-breaks look bookmarks. Lock it here.
    raw = {"product_id": "serp-real-1", "title": "Sweater", "source": "apc.com", "price_currency": "EUR"}
    s = looks_resolver_summary(raw)
    assert s["product_id"] == "serp-real-1"
    assert s["price_currency"] == "EUR"


def test_look_piece_real_product_id_survives_resolver_to_app_chain():
    # Model resolve_look's output (roles[].product == _summary(...)), then run the REAL
    # look_to_feed_entry -> serialize_look. A real SerpAPI id must reach the app un-synthed.
    resolved = {
        "look_id": "lk_chain",
        "name": "Chain Look",
        "roles": [
            {
                "slot": "layer",
                "category": "knitwear",
                "product": looks_resolver_summary(
                    {"product_id": "serp-chain-1", "title": "Sweater", "source": "apc.com", "price_currency": "EUR"}
                ),
            }
        ],
        "set": {"role_total": 1, "covered": 1, "complete": True, "mean_role_score": 0.8},
    }
    look = serialize_look(look_to_feed_entry(resolved))
    piece = look["items"][0]
    assert piece["product_id"] == "serp-chain-1", "real SerpAPI id must survive; not fall to syn_"
    assert not piece["product_id"].startswith("syn_")
    assert piece["currency"] == "EUR"  # real currency, not hardwired USD


def test_look_product_id_stable_when_id_and_name_missing():
    # two nameless looks with different pieces must NOT collapse to the bare "look:" key.
    a = serialize_look({"type": "look", "items": [{"title": "A", "source": "x.com"}]})
    b = serialize_look({"type": "look", "items": [{"title": "B", "source": "y.com"}]})
    assert a["product_id"].startswith("look:syn_")
    assert a["product_id"] != b["product_id"]
    assert a["product_id"] != "look:"


def test_the_wire_carries_a_looks_quality_number_when_the_grader_is_off():
    """`set_coherence` is populated from the GRADE, and the grader is off in production since the
    look/grid decoupling — so reading it alone shipped a hard null on every drop while `set_score`,
    the number that actually ordered the looks, sat unused one key away.

    `feed_blend._look_coherence` has always fallen back that way for ordering; the wire now mirrors
    it, so the field means the same thing on both sides. Nothing in `frontend/src` reads it, which
    makes this correctness rather than a client fix — and exactly the kind of silent null that
    survives precisely because no one is looking."""
    from services.mart.app_feed import serialize_look

    graded = serialize_look({"type": "look", "look_id": "a", "set_coherence": 0.88, "set_score": 0.8, "items": []})
    assert graded["set_coherence"] == 0.88, "a real grade still wins"

    ungraded = serialize_look({"type": "look", "look_id": "a", "set_coherence": None, "set_score": 0.8, "items": []})
    assert ungraded["set_coherence"] == 0.8, "grader off -> the mean role score, not null"

    neither = serialize_look({"type": "look", "look_id": "a", "items": []})
    assert neither["set_coherence"] is None, "absent both -> honestly absent"
