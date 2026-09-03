"""Catalog product -> the normalized dict `engine.Product.from_raw` consumes.

Mirrors `services/shopify/normalize.row_to_feed_dict` field for field, so a Catalog row is
indistinguishable downstream from a SerpAPI or local-index row. Every value the pipeline reads
(title, brand, source, price, product_url, image_url, extensions, immersive_token) is
reconstructed here.

THE TRAP THAT MUST NOT BE REPEATED
    `variants[].seller` carries BOTH `domain` and `url`, and they are different things:
        domain = sunspel-us.myshopify.com   <- the merchant's INTERNAL Shopify host
        url    = https://us.sunspel.com     <- the real public storefront
    Classifying on `domain` marks every genuine first-party store as an unknown third party,
    because no brand's myshopify host matches its public domain. That bug shipped into the
    investigation probe and understated first-party coverage until it was caught. `seller_url`
    is authoritative; `seller.domain` is recorded but never classified on.

WHAT CATALOG DOES NOT RETURN — confirmed absent, do not code against it
    no `categories` / taxonomy id on the product (it is an INPUT filter only)
    no `attributes` block, and therefore no gender — filterable, never readable
    no `product_type`
That absence is why `need_category` is stamped rather than derived: 24% of first-party titles
carry no parseable garment noun (Schott's "370", 3sixteen's "RS-203x ~ Relaxed Straight"), and
the local index only survives that because /products.json returns product_type. Catalog has no
equivalent, so title parsing alone would silently drop a quarter of every vouched brand.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from services.mart.retrieval.base import ENGINE_CATALOG, blank_product


def _public_host(url: str) -> str:
    try:
        netloc = urlparse((url or "").strip()).netloc.lower()
    except ValueError:
        return ""
    return netloc[4:] if netloc.startswith("www.") else netloc


def _price_string(price: dict[str, Any] | None) -> tuple[str, str]:
    """Catalog prices are MINOR UNITS (amount 15500 = 155.00 USD) where SerpAPI returned a
    formatted string. Convert HERE and nowhere else — a second conversion site is how unit
    bugs get shipped. Returns (display_string, currency)."""
    price = price or {}
    amount = price.get("amount")
    currency = (price.get("currency") or "USD").upper()
    if amount is None:
        return "", currency
    try:
        major = int(amount) / 100.0
    except (TypeError, ValueError):
        return "", currency
    # R5 Pass C — the DISPLAY half of the currency defect. A non-USD row used to render as a bare
    # number, so "Italian Crafted Suede Ludhovic Chelsea Boots" showed 52798.40 on the card with
    # nothing to say those were rupees. Cosmetic on its own, and named as cosmetic: the BUDGET half
    # of that defect lives in `engine.price_uncomparable`, keys on `price_currency` rather than on
    # this string, and would still have been open with a perfectly formatted symbol here.
    #
    # ISO CODE rather than a symbol table for the non-USD case. A symbol table is a second piece of
    # currency data to keep correct, and the code is unambiguous where a glyph is not ($ is nine
    # currencies). USD keeps its "$" so every existing consumer and every frozen fixture is
    # byte-identical.
    if currency == "USD":
        return f"${major:.2f}", currency
    return f"{major:.2f} {currency}", currency


def _colour_extensions(product: dict[str, Any]) -> list[str]:
    """Colour option values -> `extensions`, title-cased.

    The palette scorer reads `extensions` (it is where colour lives when the title omits it),
    and `row_to_feed_dict` already feeds it the same way for local rows. Without this, Catalog
    rows would score as colourless and lose every palette comparison.
    """
    out: list[str] = []
    for opt in product.get("options") or []:
        if str(opt.get("name") or "").strip().lower() not in ("color", "colour"):
            continue
        for value in opt.get("values") or []:
            label = value.get("label") if isinstance(value, dict) else value
            label = str(label or "").strip().lstrip("_").strip()
            if label and label.title() not in out:
                out.append(label.title())
    return out


def to_feed_dict(
    product: dict[str, Any], *, need_category: str | None = None, tier: int | None = None
) -> dict[str, Any] | None:
    """One Catalog product -> one normalized row, or None if it cannot be minimally represented.

    None means no variant, no title, or no usable destination — a row we could not render or
    link. Dropping it here beats emitting a card that renders a dead link.
    """
    variants = product.get("variants") or []
    variant = next((v for v in variants if isinstance(v, dict)), None)
    if not variant:
        return None

    title = str(product.get("title") or variant.get("title") or "").strip()
    if not title:
        return None

    seller = variant.get("seller") or {}
    seller_url = str(seller.get("url") or "").strip()
    checkout_url = str(variant.get("checkout_url") or "").strip()
    # The variant's own url is the product page; the checkout url goes straight to cart.
    #
    # KEPT AS ITS OWN LOCAL, and that is the whole fix. `product_url` below collapses the
    # variant url into a fallback that ends at the seller HOMEPAGE, so once collapsed there is
    # no way to ask "did this variant have a real product page?" — which is exactly the question
    # `retailer_url` has to answer.
    variant_url = str(variant.get("url") or "").strip()
    product_url = variant_url or seller_url
    if not product_url and not checkout_url:
        return None

    price_display, currency = _price_string(variant.get("price"))

    media = product.get("media") or []
    image_urls: list[str] = []
    for item in media:
        if not isinstance(item, dict):
            continue
        if str(item.get("type") or "image").strip().lower() != "image":
            continue
        url = str(item.get("url") or "").strip()
        if url and url not in image_urls:
            image_urls.append(url)
    image_url = image_urls[0] if image_urls else ""

    rating = product.get("rating") or {}
    rating_value = rating.get("value") if isinstance(rating, dict) else None
    rating_count = rating.get("count") if isinstance(rating, dict) else None

    row = blank_product(ENGINE_CATALOG)
    row.update(
        {
            "product_id": str(product.get("id") or variant.get("id") or ""),
            "title": title,
            # The seller display name doubles as the brand. Every gated shop is first-party by
            # construction (the router only sends vouched GIDs), so the merchant IS the brand —
            # unlike SerpAPI, where `source` is a retailer and brand must be parsed out.
            "brand": str(seller.get("name") or "").strip(),
            "price": price_display,
            "currency": currency,
            "image_url": image_url,
            "image_urls": image_urls,
            "product_url": product_url,
            "source": str(seller.get("name") or "").strip(),
            "rating": rating_value,
            "reviews": rating_count,
            "extensions": _colour_extensions(product),
            # Deliberately EMPTY. No immersive token means the retailer-link enrichment pass
            # no-ops on this row — which is the entire SerpAPI call saving, since that pass
            # costs one call per surfaced item.
            "immersive_token": "",
            # THE BUY DESTINATION, final at emit rather than resolved by a later enrichment
            # call (there is no immersive token on this row to resolve with).
            #
            # THE VARIANT URL LEADS, and it took a user-visible bug to get here. This read
            # `checkout_url or product_url`, and Shopify's `checkout_url` is a CART PERMALINK
            # (`https://us.sunspel.com/cart/45672032862260:1?_gsid=...`) — it adds the variant to
            # the cart and lands the user ON THE CART PAGE. `app_feed` maps the card's buy link
            # from `retailer_url`, so every Catalog card in the drop opened a cart. The variant's
            # own url is the product page with the variant PRE-SELECTED and carries the same
            # `_gsid`, so it is strictly better on every axis.
            #
            # THREE TIERS, NOT A SWAP. `product_url` is already `variant_url or seller_url`, and
            # `seller_url` is the brand HOMEPAGE — so the tempting one-line reorder
            # (`product_url or checkout_url`) sends any row lacking a variant url to a homepage,
            # which is WORSE than the cart it was fixing. checkout_url has to sit in the middle.
            # `test_unparseable_title_still_maps` is exactly that row and asserts only that the
            # row exists, so it would have passed the wrong version in silence.
            "retailer_url": variant_url or checkout_url or product_url,
            "seller_domain": _public_host(seller_url) or _public_host(product_url),
            "need_category": need_category,
            # R5 Pass E (board id 74) — see `blank_product`. The gated/ungated discriminator
            # `resolve_brand` reads, stamped where the row is built rather than guessed later.
            "catalog_tier": tier,
        }
    )
    return row


def map_products(
    products: list[dict[str, Any]], *, need_category: str | None = None, tier: int | None = None
) -> list[dict[str, Any]]:
    """Map a Catalog result set, dropping unrepresentable rows and deduping by NORMALISED TITLE.

    Title, not product id: Catalog assigns DISTINCT ids to colourway siblings that carry
    IDENTICAL titles, so id-dedup is a measured no-op (0 of 96 rows) while title-dedup catches
    them. This matches `harness/identity.product_identity`, which the no-repeat window and the
    downstream dedup passes already speak.
    """
    from services.mart.harness.identity import normalize_key

    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for product in products:
        row = to_feed_dict(product, need_category=need_category, tier=tier)
        if not row:
            continue
        key = normalize_key(row["title"])
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out
