"""Normalize a raw Shopify /products.json product into:
  * a PERSISTENCE ROW (the local_products columns) — used by the sync job, and
  * a FEED DICT (row_to_feed_dict) exactly matching SerpAPI's _parse_product shape —
    used by the query path so local candidates are indistinguishable downstream.

Only the feed dict flows through the (untouched) per-need pipeline. Every value the
pipeline reads — title, brand, source, price, product_url, image_url, extensions,
immersive_token — is reconstructed here to match search_service._parse_product
(search_service.py:248-269), so brand-match, gender/constraint/fit filters, source
quality, graders, feed judge, max_per_brand and category dedup all behave as with a
SerpAPI row.

`source` has two meanings by design (board review):
  - persistence column `source` = data provenance ('shopify')
  - feed dict `source`        = brand display name (the app card shows it verbatim)
Classification/legitimacy key on product_url's domain + the brand graph, never on either.
"""

from __future__ import annotations

import re
from typing import Any

from services.mart.garment_vocab import canonical_garment, normalize_gender

from .brand_config import ShopifyBrand

# --- color vocabulary ------------------------------------------------------------------
# Known garment color words. 'gray' folds to 'grey' so the stored array + the query filter
# agree on one spelling. Kept deliberately small/curated (menswear palette) — an unknown
# token is dropped, never guessed, so `colors` stays a high-precision filter dimension.
_COLOR_CANON: dict[str, str] = {"gray": "grey", "grey": "grey"}
_COLORS: set[str] = {
    "black",
    "white",
    "grey",
    "charcoal",
    "silver",
    "navy",
    "blue",
    "indigo",
    "denim",
    "cobalt",
    "teal",
    "green",
    "olive",
    "khaki",
    "sage",
    "forest",
    "mint",
    "tan",
    "beige",
    "camel",
    "sand",
    "ecru",
    "cream",
    "ivory",
    "natural",
    "oatmeal",
    "stone",
    "taupe",
    "brown",
    "chocolate",
    "coffee",
    "mocha",
    "rust",
    "terracotta",
    "red",
    "burgundy",
    "maroon",
    "wine",
    "crimson",
    "orange",
    "pink",
    "rose",
    "blush",
    "purple",
    "lavender",
    "violet",
    "yellow",
    "mustard",
    "gold",
}

# Small, deliberately closed vocabularies for outfit visual matching. These are
# product facts that can be read from a Shopify title/tag/type; unknown is left
# empty rather than guessed. The same extractor is used by ingestion and by the
# outfit resolver, preventing query/index vocabulary drift.
_MATERIAL_WORDS = frozenset(
    {
        "cotton",
        "linen",
        "wool",
        "merino",
        "cashmere",
        "denim",
        "corduroy",
        "leather",
        "suede",
        "canvas",
        "silk",
        "nylon",
        "polyester",
        "fleece",
    }
)
_SILHOUETTE_WORDS = frozenset(
    {"slim", "fitted", "straight", "relaxed", "oversized", "wide", "cropped", "tapered", "boxy"}
)
_FORMALITY_WORDS = frozenset({"casual", "formal", "tailored", "smart", "business", "workwear", "athletic", "evening"})
_AESTHETIC_WORDS = frozenset(
    {"minimal", "classic", "preppy", "rugged", "streetwear", "workwear", "sporty", "western", "technical"}
)


def _metadata_tokens(*values: str) -> set[str]:
    """Word-bounded normalized product metadata tokens."""
    return set(re.findall(r"[a-z]+", " ".join(str(v or "").lower() for v in values)))


def extract_outfit_metadata(
    *, title: str, product_type: str = "", tags: list[str] | None = None
) -> dict[str, list[str]]:
    """Extract only explicit, check-in-vocabulary visual attributes from Shopify data.

    Empty arrays intentionally mean unknown. They do not mean that a product
    contradicts an attribute named by Eura.
    """
    tokens = _metadata_tokens(title, product_type)
    # Merchant tags often describe promotions or related products. Only an
    # exact vocabulary tag or an explicitly keyed tag can assert a product fact.
    for raw_tag in tags or []:
        tag = str(raw_tag or "").strip().lower()
        exact = re.fullmatch(r"[a-z]+", tag)
        keyed = re.fullmatch(r"(?:material|fabric|fit|silhouette|formality|style|aesthetic)\s*[:_-]\s*([a-z -]+)", tag)
        if exact:
            tokens.add(tag)
        elif keyed:
            tokens |= _metadata_tokens(keyed.group(1))
    formality: set[str] = set()
    if "smart" in tokens or "business" in tokens:
        formality.add("business-casual")
    if "tailored" in tokens:
        formality.add("formal")
    if "formal" in tokens or "evening" in tokens:
        formality.add("formal")
    if "casual" in tokens:
        formality.add("casual")
    if "athletic" in tokens or "sporty" in tokens:
        formality.add("athletic")
    if "workwear" in tokens:
        formality.add("workwear")
    return {
        "materials": sorted(tokens & _MATERIAL_WORDS),
        "silhouette_tags": sorted(tokens & _SILHOUETTE_WORDS),
        "formality_tags": sorted(formality),
        "aesthetic_tags": sorted(tokens & _AESTHETIC_WORDS),
    }


def extract_color_image_urls(product: dict[str, Any]) -> dict[str, str]:
    """Map an explicit Shopify color variant to the image that depicts it."""
    color_position = 0
    for option in product.get("options") or []:
        if str(option.get("name") or "").strip().lower() in ("color", "colour"):
            try:
                color_position = int(option.get("position") or 0)
            except (TypeError, ValueError):
                color_position = 0
            break
    variant_colors: dict[int, list[str]] = {}
    if color_position:
        for variant in product.get("variants") or []:
            try:
                variant_id = int(variant.get("id"))
            except (TypeError, ValueError):
                continue
            raw = variant.get(f"option{color_position}")
            if raw is None:
                options = variant.get("options") or []
                raw = options[color_position - 1] if len(options) >= color_position else ""
            colors = [color for token in _colour_tokens(str(raw or "")) if (color := _canon_color(token))]
            if colors:
                variant_colors[variant_id] = colors
    out: dict[str, str] = {}
    for image in product.get("images") or []:
        url = str(image.get("src") or "").strip()
        if not url:
            continue
        for raw_variant_id in image.get("variant_ids") or []:
            try:
                colors = variant_colors.get(int(raw_variant_id), [])
            except (TypeError, ValueError):
                colors = []
            for color in colors:
                out.setdefault(color, url)
    all_colors = _extract_colors(product)
    images = product.get("images") or []
    first_url = str(images[0].get("src") or "").strip() if images and isinstance(images[0], dict) else ""
    if len(all_colors) == 1 and first_url:
        out.setdefault(all_colors[0], first_url)
    return out


def image_quality(product: dict[str, Any]) -> int:
    """A cheap, request-free quality signal for product images (0..6)."""
    images = product.get("images") or []
    first = images[0] if images and isinstance(images[0], dict) else {}
    url = str(first.get("src") or "")
    score = 2 if url.startswith("https://") else 0
    if url:
        score += 2
    try:
        if min(int(first.get("width") or 0), int(first.get("height") or 0)) >= 600:
            score += 1
    except (TypeError, ValueError):
        pass
    if first.get("position") in (None, 1, "1"):
        score += 1
    score += board_image_presentation_score(url, str(first.get("alt") or ""))
    return max(0, min(score, 6))


def board_image_presentation_score(url: str, alt: str = "") -> int:
    """Prefer isolated product photography using only merchant-supplied text.

    This is intentionally a weak ranking signal, not image understanding. It
    improves board consistency when a catalog exposes both flat/front and
    model/editorial images while leaving unknown filenames neutral.
    """
    text = f"{url} {alt}".lower().replace("_", "-")
    if any(token in text for token in ("model", "lookbook", "lifestyle", "campaign", "editorial", "on-body", "onbody")):
        return -2
    if any(token in text for token in ("flat", "front", "packshot", "product-only", "still-life", "pck")):
        return 1
    return 0


def _canon_color(word: str) -> str:
    w = word.strip().lower()
    w = _COLOR_CANON.get(w, w)
    return w if w in _COLORS else ""


# --- umbrella product_type -> canonical_category fallback -------------------------------
# canonical_garment() parses garment head-NOUNS from a title; Shopify's category umbrella
# words (Outerwear/Footwear/Eyewear/Soft Goods) aren't nouns, so it returns '' for them.
# A small STATIC map (not a parser) recovers a dedup key for those; anything unmapped stays
# NULL (per spec — a missed dedup is the safe failure direction).
#: Umbrellas that name an unambiguous BODY REGION, and therefore outrank a title noun that says
#: something else. A thing on your feet is not a knit whatever the title calls it.
#:
#: The coarse umbrellas are deliberately absent: `outerwear`, `soft goods` and `accessories` are
#: broad enough that the title is the better signal, and overriding on them would flatten a
#: "Quilted Liner Jacket" from `jacket` to `jacket` at best and to something wrong at worst.
_UMBRELLA_OVERRIDES_TITLE: frozenset[str] = frozenset({"shoe", "bag", "hat", "sunglasses"})

_UMBRELLA_COMPATIBLE_CATEGORIES: dict[str, frozenset[str]] = {
    "shoe": frozenset({"shoe", "boot", "sneaker", "loafer", "sandal", "chelsea", "derby", "oxford"}),
    "bag": frozenset({"bag"}),
    "hat": frozenset({"hat", "cap", "beanie"}),
    "sunglasses": frozenset({"sunglasses"}),
}

_UMBRELLA_CATEGORY: dict[str, str] = {
    "outerwear": "jacket",
    "jackets": "jacket",
    "coats": "coat",
    "footwear": "shoe",
    "shoes": "shoe",
    "men's shoes": "shoe",
    "mens shoes": "shoe",
    "women's shoes": "shoe",
    "womens shoes": "shoe",
    "eyewear": "sunglasses",
    "soft goods": "accessory",
    "accessories": "accessory",
    "bags": "bag",
    "headwear": "hat",
    "hats": "hat",
}


# A "short/long sleeve" descriptor must not reach canonical_garment: its head-final scan
# reads the "Short" in "Short Sleeve Crew" as the noun "shorts" (via _GARMENT_SINGULAR),
# mis-keying a tee as shorts. Strip the descriptor for garment resolution ONLY (colors are
# extracted from the untouched title). CD decision: ingestion-only preprocess, do NOT touch
# garment_vocab (that moves frozen A/B). A title left with no garment noun (e.g. a bare
# "...Crew") then resolves NULL and is dropped by the apparel gate — a drop beats a mis-key.
_SLEEVE_RE = re.compile(r"\b(?:short|long)[\s-]?sleeve[sd]?\b", re.IGNORECASE)

# Apparel gate (CD decision): only fashion-relevant canonical categories survive ingestion.
# The generic umbrella "accessory" is deliberately EXCLUDED — it is what let non-apparel
# (storage bins, carabiners) in via product_type=Accessories. Title-resolved wearable
# accessories (scarf/belt/hat/bag/sunglasses/watch) still pass on their own noun. A product
# whose category is NULL or not in this set is dropped — "if we can't classify it, it's not
# a garment."
_APPAREL_CATEGORIES: frozenset[str] = frozenset(
    {
        # tops
        "shirt",
        "tee",
        "polo",
        "henley",
        "overshirt",
        "tank",
        # knits / sweaters
        "sweater",
        "sweatshirt",
        "hoodie",
        "cardigan",
        "knit",
        "turtleneck",
        "mockneck",
        "crewneck",
        # outerwear
        "jacket",
        "coat",
        "blazer",
        "vest",
        "parka",
        "trench",
        "bomber",
        "windbreaker",
        "puffer",
        "anorak",
        "peacoat",
        "overcoat",
        "raincoat",
        "gilet",
        "suit",
        # bottoms
        "pant",
        "pants",
        "trousers",
        "chino",
        "chinos",
        "jeans",
        "shorts",
        "jogger",
        "joggers",
        "sweatpant",
        "sweatpants",
        # footwear
        "boot",
        "shoe",
        "sneaker",
        "loafer",
        "sandal",
        "chelsea",
        "derby",
        "oxford",
        # wearable accessories
        "hat",
        "cap",
        "beanie",
        "scarf",
        "belt",
        "bag",
        "sunglasses",
        "watch",
    }
)


def is_apparel(category: str | None) -> bool:
    """True if `category` is a fashion-relevant garment/accessory the feed should carry."""
    return category in _APPAREL_CATEGORIES


# Colorway suffix: brands append the color with one of a few separators — " in X" (Taylor Stitch /
# Alex Mill), " ~ X" (3sixteen), " // X" (Rogue Territory), " - X" (Sporty & Rich). Stripping it
# exposes the product BASE, shared by the head-noun check + category resolution (below) and the
# query-side colorway dedup (query.py) so they can't drift.
_COLORWAY_RE = re.compile(r"\s+(?:in|~|//|-)\s+.*$", re.IGNORECASE)


def _title_base(title: str) -> str:
    """The product title with any trailing colorway suffix removed, lowercased + stripped."""
    return _COLORWAY_RE.sub("", (title or "").strip()).strip().lower()


def _head_noun(title: str) -> str:
    """The last word of the colorway-stripped title — the true head noun of the product name."""
    parts = _title_base(title).split()
    return parts[-1] if parts else ""


# THE "non-garment token wins canonical_category" CLASS (D4 sock, D9 pin, D11 colorway). Three
# instances of one failure: canonical_garment's head-final scan lands on a NON-garment token instead
# of the real garment — because the true head noun isn't in the vocab ("...Hiking Sock" -> knit,
# "...Bottle Tote" -> bag-umbrella, "Knit Gaiter" -> knit) OR because a colorway suffix's noun
# overrides the head ("The Bywater Polo in ...Knit Stripe" -> knit, D11). The structural fix, applied
# once in _resolve_category:
#   1. Decide from the TRUE head noun (last word of the colorway-stripped base): RE-KEY it (tote/pouch
#      -> bag, gaiter -> scarf — a gaiter is scarf-adjacent and the vocab has "scarf") or DROP it
#      (sock/pin/bottle/... — non-garment merch/homeware).
#   2. Resolve canonical_garment on the colorway-stripped BASE, so a colorway noun can't set the
#      garment, with a FALLBACK to the full title when the base yields NULL (keeps "Made in USA Tee").
# A fourth token type is then caught by adding one entry to _REKEY_HEADS / _DROP_HEADS, not a new pass.
_REKEY_HEADS: dict[str, str] = {
    "tote": "bag",
    "totes": "bag",
    "pouch": "bag",
    "pouches": "bag",
    "gaiter": "scarf",  # D11: a neck gaiter is scarf-adjacent; map rather than drop (CD refinement)
    "gaiters": "scarf",
}
_DROP_HEADS: frozenset[str] = frozenset(
    {
        "sock",
        "socks",
        "bottle",
        "bottles",
        "bin",
        "bins",
        "keychain",
        "keychains",
        "carabiner",
        "carabiners",
        "mug",
        "mugs",
        "candle",
        "candles",
        "incense",
        "blanket",
        "blankets",
        "towel",
        "towels",
        "sticker",
        "stickers",
        "coaster",
        "coasters",
        # D9: merch mis-filed as garments — "Enamel Pin ~ Type 3s Jacket" reduces to head "pin"
        # (colorway-stripped), but category resolution runs on the full title and files it as jacket.
        # Dropping the head kills it. 3sixteen/Noah carry pins, patches, prints, books, zines.
        "pin",
        "pins",
        "patch",
        "patches",
        "badge",
        "badges",
        "magnet",
        "magnets",
        "print",
        "prints",
        "poster",
        "posters",
        "book",
        "books",
        "zine",
        "zines",
        # D12 (2026-08-26) — A GIFT CARD IS NOT A BLAZER, and the brand name is what made it
        # one. Measured:
        #
        #     canonical_garment("Rowing Blazers Gift Card") -> 'blazer'
        #     canonical_garment("Gift Card")                -> ''
        #
        # The head-final scan found nothing in "gift card", walked left, and hit the BRAND. So
        # the row keyed `blazer`, passed the apparel gate, and reached a user asking for a
        # blazer with a picture of a gift card. Fourth instance of the class this block is
        # named for, with a new cause — and the class comment's own extension path is one
        # entry here, which is what this is.
        "card",
        "cards",
        "voucher",
        "vouchers",
        "certificate",
        "certificates",
        # D13 (2026-08-26) — SHOE CARE IS NOT A SHOE. `celebrity_decode` f75e9257 carded a
        # CEDAR SHOE TREE for the phrase "shoe": the title's head noun is `tree`, the
        # head-final scan walked left, found `shoe`, and filed it as footwear. D12's class
        # again, and the reason CD asked what else in the index is shoe-shaped and is not a
        # shoe. Surveyed, and the answer is a small family: boot trees, shoe horns, sneaker
        # kits and loafer care kits.
        #
        # SAFE BECAUSE IT IS HEAD-FINAL. "Lace Up Waterproof Boot" and "Knit No Lace Boots"
        # head-noun to `boot`, so a real boot with a care word mid-title is untouched.
        "tree",
        "trees",
        "kit",
        "kits",
        "horn",
        "horns",
        "insole",
        "insoles",
        "polish",
        "brush",
        "brushes",
        "cleaner",
        "cleaners",
        "conditioner",
        "protector",
        # Gloves are not currently a supported local-product category. Without
        # this explicit head drop, "WATCH GLOVES" walks left and is filed as a
        # watch, producing a wrong-category accessory image.
        "glove",
        "gloves",
        # Watch storage is an accessory for a watch, not a wearable watch. These
        # heads are deliberately exact and head-final, so a garment that merely
        # mentions a case/box elsewhere in its title is unaffected.
        "case",
        "cases",
        "box",
        "boxes",
    }
)

#: The same family where the HEAD NOUN cannot see it. "Men's Sneaker Laces | Brown" head-nouns
#: to `brown` — the colorway strip does not take a pipe-delimited suffix — so the denylist
#: above never gets a look. Whole-title, word-bounded PHRASES rather than bare words, because
#: "lace" alone would take "Lace Up Boot" with it and that is a real boot.
_NON_GARMENT_PHRASE_RE = re.compile(
    r"\b(?:shoe|boot|sneaker|trainer)\s+(?:trees?|horns?|laces?|polish|cream|care)\b"
    r"|\b(?:care|cleaning|repair|shoe|sneaker|boot)\s+kit\b"
    r"|\bgift\s+(?:card|voucher|certificate)\b",
    re.IGNORECASE,
)

# D10: kids/youth/junior sizing has no place in a men's pool and the gender field doesn't catch it
# (Sporty & Rich tags these as men/unisex). Match the plural "kids" (not singular "kid", which is the
# fabric "kid mohair"/"kidskin") plus youth/junior, word-bounded.
# 2026-08-26: `juniors` was missed — `\bjunior\b` does not match the plural, and the very
# first product Dickies' /products.json returns is "Juniors Ribbed Tank". Found while probing
# the breadth candidates, before a single row was synced.
_KIDS_RE = re.compile(r"\b(?:kids|youth|juniors?)\b", re.IGNORECASE)


def is_non_garment_title(title: str) -> bool:
    """True when the title's head noun is a KNOWN non-garment — a gift card, a sock, a mug.

    `_resolve_category` returns None for two different facts and this separates them: a title
    that will not RESOLVE ("Schott's 370", 3sixteen's "RS-203x") and a title that resolves to
    something we have deliberately dropped. The sync path treats both as "not for the feed",
    which is correct there; `retrieval.guard.classify` treats a None as "no garment noun, so
    the need's category stands" and STAMPS it, which is correct for the first and wrong for
    the second.

    Found in self-review, and it is a side effect of this round's own D12 fix rather than a
    pre-existing hole widened by accident. Measured, "Rowing Blazers Gift Card" against six
    need categories:

        before D12   flag_silhouette x5, stamped_confirmed x1   (it resolved to `blazer`,
                                                                 and disagreeing with the
                                                                 need is what dropped it)
        after D12    stamped x6                                 (resolves to None now)

    So the wrong resolution had been accidentally protecting the retrieval path, and fixing it
    at the sync layer let gift cards through at the retrieval one. The whole `_DROP_HEADS`
    family — socks, pins, mugs, candles, stickers — was already stamping through for the same
    reason; this closes the class rather than the instance.
    """
    t = title or ""
    return _head_noun(t) in _DROP_HEADS or bool(_NON_GARMENT_PHRASE_RE.search(t))


def _strip_brand(title: str, brand_name: str) -> str:
    """The title with a leading brand name removed. "" when nothing is left.

    D12's structural half. Dropping "card" above kills the instance; this kills the CLASS —
    any brand whose name contains a garment noun poisoning any title whose own head noun is
    not one. "Rowing Blazers", "Buck Mason", "Todd Snyder Shirt Shop" all sit in front of
    titles the vocabulary would otherwise resolve honestly.

    LEADING ONLY, and word-bounded. A brand name that appears mid-title is usually a
    collaboration ("Noah x Rowing Blazers Rugby") where the garment noun after it is real, and
    a bare substring strip would eat the word "blazer" out of a genuine blazer title.
    """
    t = (title or "").strip()
    b = (brand_name or "").strip()
    if not t or not b:
        return t
    if t.lower().startswith(b.lower()):
        rest = t[len(b) :].lstrip(" -–—:·,")
        return rest or ""
    return t


def _resolve_category(title: str, product_type: str, brand_name: str = "") -> str | None:
    """Resolve the canonical garment category, or None to drop. See the class comment above.

    (1) The TRUE head noun (last word of the colorway-stripped base) re-keys (tote/pouch->bag,
    gaiter->scarf) or drops (sock/pin/card/...). (2) canonical_garment on the BRAND-STRIPPED,
    colorway-stripped BASE, so neither a colorway suffix's noun (D11) nor the brand's own name
    (D12) can set the garment, FALLBACK to the full title when the base yields NULL. (3) the
    product_type umbrella map. (4) else NULL (dropped by the gate)."""
    head = _head_noun(title)
    if head in _REKEY_HEADS:
        return _REKEY_HEADS[head]
    if head in _DROP_HEADS or _NON_GARMENT_PHRASE_RE.search(title or ""):
        return None
    base = _strip_brand(_title_base(title), brand_name)
    # The fallback deliberately keeps the BRAND-stripped full title rather than the raw one:
    # falling back to the raw title would hand the brand name a second chance to set the
    # category, which is the defect this argument exists to close.
    cat = canonical_garment(_SLEEVE_RE.sub(" ", base)) or canonical_garment(
        _SLEEVE_RE.sub(" ", _strip_brand(title, brand_name))
    )
    product_type_cat = canonical_garment(product_type or "")
    # Some merchants use WATCH as a garment model name. When the structured
    # Shopify product type names a real garment (for example CARDIGANS - M), it
    # is stronger evidence than the otherwise-unqualified title token. This is
    # intentionally scoped to `watch`: product_type is often a coarse umbrella
    # and should not flatten correctly resolved garment subtypes generally.
    if cat == "watch" and product_type_cat and product_type_cat != "watch":
        return product_type_cat
    umbrella = _UMBRELLA_CATEGORY.get((product_type or "").strip().lower(), "")
    # C3 — AN EXPLICIT PHYSICAL product_type BEATS A TITLE NOUN FROM A DIFFERENT BODY REGION.
    #
    # `GREATS-Mens-RoyaleKnit2.0` is a SNEAKER. `canonical_garment` finds `knit` in the title, and
    # `knit` is deliberately left unmapped in `_GARMENT_FAMILY` so it keys as its own family -- so
    # the shoe was persisted with `canonical_category = "knit"`. Then `canonical_garment("fine
    # knit")` also returns `knit`, `query.py` filters `canonical_category = 'knit'`, and a
    # reference card labelled "fine knit" renders a sneaker.
    #
    # THIS IS A DIFFERENT FIX FROM THE KNIT-TIE ONE. That added `tie` to `GARMENT_NOUNS` -- the
    # PHRASE side, for one word. Ingestion was never touched, so every phrase whose last garment
    # noun is `knit` still lands on the same shelf. The layer that owns it is here.
    #
    # NARROW ON PURPOSE. Only the four umbrellas that name an unambiguous body region override --
    # a thing on your feet is not a knit whatever the title says. `outerwear`, `soft goods` and
    # `accessories` do NOT override, because they are coarse enough that a title noun is genuinely
    # more informative: a "Quilted Liner Jacket" under product_type Outerwear should stay `jacket`
    # by its title, not be flattened.
    #
    # The class is already documented two screens up -- "the non-garment token wins
    # canonical_category (D4 sock, D9 pin, D11 colorway)" -- and its stated structural fix is
    # `_REKEY_HEADS`/`_DROP_HEADS`, which are keyed on the LAST WORD. A title ending "2.0" is in
    # neither table, so that mechanism could not reach this one.
    if (
        cat
        and umbrella
        and umbrella != cat
        and umbrella in _UMBRELLA_OVERRIDES_TITLE
        and cat not in _UMBRELLA_COMPATIBLE_CATEGORIES.get(umbrella, frozenset())
    ):
        return umbrella
    if cat:
        return cat
    return umbrella or None


#: A tag that STATES the product's colourway, as opposed to one that merely contains a colour
#: word. Matches 'Color:Grey', 'color-black', 'primary color: blue', 'colour group: blue' and
#: 'colour title : black'; deliberately does NOT match 'black-friday-cyber-monday',
#: 'green friday fw24', 'bf21:w-boot-brown' or 'related:...-belt-black', because in those the
#: colour belongs to a promotion or to a different product. See `_extract_colors`.
_COLOR_KEYED_TAG = re.compile(
    r"^\s*(?:\w+\s+)?colou?r(?:\s+\w+)?\s*[:\-_]\s*(?P<value>.+)$",
    re.IGNORECASE,
)


def _colour_tokens(value: str) -> list[str]:
    """The individual words in a colourway string, ready for `_canon_color`.

    EVERY SOURCE IS TOKENIZED THE SAME WAY, and that is the fix. `_canon_color` is an EXACT
    membership test against a 43-word set, so a multi-word colourway passed to it whole matches
    nothing -- and sources (1) and (3) below used to pass the whole string. Shopify colourway
    option values are overwhelmingly multi-word on these stores, so this was not an edge case:

        "Vintage Black"  "Washed Indigo"  "Off-White"  "Color:Sea Salt"  "Faded Olive"

    all resolved to NO COLOUR, while the title source -- the only one that split on whitespace --
    happily read "black" out of a title. Measured on the live index: 3,911 of 12,416 men/unisex
    rows carry an empty `colors` array (556 tees, 428 shirts, 320 jackets), so the `colors &&`
    predicate could only ever see about two thirds of the catalogue.

    Hyphens split too. "Off-White" is one token to `str.split`, so `off-white` was dropped by a
    vocabulary that contains `white`. Slashes were already split by the title source; they are
    handled here now so all three sources agree.

    NOTHING IS GUESSED. An unknown token is still dropped by `_canon_color` -- this only gives it
    the chance to see the words. "Sea Salt" still yields nothing, correctly, because neither word
    is a menswear colour; "Vintage Black" now yields `black`, which it always should have.
    """
    return [t.strip(",.()") for t in value.replace("/", " ").replace("-", " ").split()]


def _extract_colors(product: dict[str, Any]) -> list[str]:
    """Three sources, union, order-stable: (1) `Color:Blue` / plain color tags,
    (2) color words in the title, (3) the 'Color'/'Colour' option's values.

    All three are tokenized through `_colour_tokens` — see there for why that matters.
    """
    found: list[str] = []

    def add(value: str) -> None:
        for tok in _colour_tokens(value):
            c = _canon_color(tok)
            if c and c not in found:
                found.append(c)

    def add_exact(value: str) -> None:
        c = _canon_color(value)
        if c and c not in found:
            found.append(c)

    # (1) tags. A COLOUR-KEYED tag is tokenized; a bare tag is not, and the asymmetry is the
    # whole point. Measured on the live index, tokenizing every tag reads a colour off 2,762
    # distinct tag/colour pairs, and the loudest of them are other products' colourways or
    # promo furniture:
    #
    #     'green friday fw24'                     -> green   on a BLUE STRIPED pyjama shirt (130 rows)
    #     'bf21:women-belt-black'                 -> black   on "Fancy | Burgundy"          (109 rows)
    #     'related:noemi-womens-leather-belt-black' -> black on "Women's Huarache Oxford Brandy"
    #     'black-friday-cyber-monday'             -> black   on work pants                   (45 rows)
    #     'stone island'                          -> stone   from a BRAND NAME               (55 rows)
    #
    # Every one of those is a tag ABOUT something other than this product's colour. The keyed
    # ones are the opposite -- 'color-black', 'primary color: blue', 'colour group: blue',
    # 'colour title : black' are the merchant stating the colourway, and the old exact-match
    # test could not read any of them because the key was welded to the value.
    for tag in product.get("tags") or []:
        t = str(tag)
        keyed = _COLOR_KEYED_TAG.match(t)
        if keyed:
            add(keyed.group("value"))
        else:
            add_exact(t)

    # (2) title
    add(str(product.get("title") or ""))

    # (3) variant option named Color/Colour
    for opt in product.get("options") or []:
        if str(opt.get("name") or "").strip().lower() in ("color", "colour"):
            for val in opt.get("values") or []:
                add(str(val))

    return found


# A product whose TITLE names a gender. Stores that tag nothing per-product otherwise inherit
# `brand.default_gender` for their entire catalogue — including the half of it that is not that
# gender. Measured on the live index: 546 of 9,903 men/unisex rows were titled "Women's" (5.5%),
# almost all of them Filson and Rowing Blazers, whose /products.json carries no gender tag at all.
# A card path then showed a man a "Women's Wool Cruiser Coat".
# THE POSSESSIVE WAS REQUIRED AND IT IS NOT ALWAYS THERE (2026-08-26). Measured on the live
# 19,551-row index: 239 rows are tagged `men` and say "women" in their own title. Kith writes
# "Kith Women Convertible Scarf Top" with no apostrophe-s, and this pattern missed every one.
# Bare "women"/"woman" now counts. Asymmetric on purpose — `_TITLE_MENS` stays possessive-only,
# because the failure direction that matters is a man being shown womenswear.
_TITLE_GENDER = re.compile(r"\b(?:wo?m[ae]n(?:'|\u2019)?s|womens|women|woman|ladies)\b", re.IGNORECASE)
_TITLE_MENS = re.compile(r"\bm[ae]n(?:'|\u2019)?s\b", re.IGNORECASE)

# TAG EVIDENCE, WHICH `normalize_gender` COULD NOT SEE. That function is an exact-match lookup
# over a 12-key map, so it answers "" for every real gender tag in the live index except the
# bare ones: `feed-gender-female`, `womens-wovens`, `Womens_SP23`, `women's_FA24-1`,
# `All Women's`, `mens-shirts-button-up`, `men-outerwear-coats-jackets`. Those are the tags
# stores actually write, and every one of them fell through to `brand.default_gender`.
#
# MEN IS A SUBSTRING OF WOMEN AND MALE IS A SUBSTRING OF FEMALE. This is the whole reason
# these are regexes with a lookbehind rather than `"men" in tag`: `"men" in "womens"` is True,
# so a naive substring pass genders `womens-wovens` as MENSWEAR -- inverting the exact defect
# it was added to fix. The women pattern is also evaluated FIRST and short-circuits, so a tag
# carrying both readings resolves to women, which is the safe direction (see `_extract_gender`).
_TAG_WOMENS = re.compile(r"wo?m[ae]n|womxn|ladies|female|femme", re.IGNORECASE)
_TAG_MENS = re.compile(r"(?<!wo)(?<!fe)\bm[ae]n(?:s|swear)?\b|\bmale\b", re.IGNORECASE)


def _extract_gender(product: dict[str, Any], brand: ShopifyBrand) -> str:
    """An explicit WOMEN in the title wins, then women tag evidence, then any men evidence
    (tag or title), then the brand default -- or "unknown" where that default is untrustworthy.

    THE ORDER CHANGED ON 2026-08-26 and the measurement is in the body. The title used to sit
    below the tag on the reasoning that a real tag is better evidence than the merchant's prose;
    239 rows in the live index say otherwise, because a store that tags its whole catalogue one
    way produces a tag that is not about the product at all.

    Only the women branch was promoted. A men's title still loses to a women tag — the failure
    that matters is a man shown womenswear, and the reverse costs a row.
    """
    title = str(product.get("title") or "")
    tags = [str(t) for t in (product.get("tags") or [])]
    # AN EXPLICIT "WOMEN" IN THE TITLE OUTRANKS A MEN TAG (2026-08-26), which inverts the
    # precedence this docstring used to claim, and the measurement is the reason.
    #
    # 239 rows in the live index are tagged `men` and say "women" in their own title. Rowing
    # Blazers accounts for 29 of them — "Women's Striped Polo Maxi Dress" tagged men — because
    # the store tags its whole catalogue one way and the tag won. A store-wide tag is not
    # better evidence than the merchant's own words about THAT product; it is worse, and the
    # rule that said otherwise was reasoned about rather than measured.
    #
    # Strictly one-directional. A men's title does NOT override a women tag, because the
    # failure that matters is a man shown womenswear and the reverse costs a row.
    if _TITLE_GENDER.search(title):
        return "women"
    # WOMEN FIRST, ACROSS ALL TAGS, BEFORE ANY MEN TEST. Not per-tag-then-next-tag: a product
    # tagged both `mens-sale` and `womens-wovens` must read women, and iterating tag-by-tag
    # would let whichever sorted first decide. Same one-directional asymmetry the title rule
    # above is built on -- the failure that matters is a man shown womenswear.
    if any(_TAG_WOMENS.search(t) for t in tags):
        return "women"
    for tag in tags:
        g = normalize_gender(tag)
        if g:
            return g
    if any(_TAG_MENS.search(t) for t in tags):
        return "men"
    if _TITLE_MENS.search(title):
        return "men"
    # NO PER-PRODUCT EVIDENCE. Whether the brand default is worth anything here is a property
    # of the STORE, not of this product -- see `brand_config.distinguishes_gender` for the
    # measurement. A store that marks gender on most of its catalogue and sells womenswear has
    # told us, by omission, that it does not know; "unknown" is that answer, and it falls out
    # of `query_local_products`' men-first filter instead of silently joining the men's pool.
    if brand.distinguishes_gender:
        return "unknown"
    return brand.default_gender


def _price_cents(product: dict[str, Any]) -> int | None:
    variants = product.get("variants") or []
    if not variants:
        return None
    raw = variants[0].get("price")
    if raw in (None, ""):
        return None
    try:
        return round(float(str(raw)) * 100)
    except (TypeError, ValueError):
        return None


def _available(product: dict[str, Any]) -> bool:
    """Available if any variant is. Shopify /products.json variants carry `available`."""
    variants = product.get("variants") or []
    if not variants:
        return False
    return any(bool(v.get("available", True)) for v in variants)


def normalize_product(product: dict[str, Any], brand: ShopifyBrand) -> dict[str, Any] | None:
    """Raw Shopify product -> a local_products persistence row (dict of columns), or None
    if the product can't be minimally represented (no id / title / handle)."""
    shopify_id = product.get("id")
    title = str(product.get("title") or "").strip()
    handle = str(product.get("handle") or "").strip()
    if not shopify_id or not title or not handle:
        return None

    if _KIDS_RE.search(title):
        return None  # D10: kids/youth/junior sizing — not for a men's pool

    category = _resolve_category(title, str(product.get("product_type") or ""), brand.canonical_brand)
    if not is_apparel(category):
        return None  # apparel gate: non-garment / unclassifiable → not for the feed

    price_cents = _price_cents(product)
    if not price_cents or price_cents <= 0:
        return None  # D8: zero/null-price rows are layout placeholders (TS "Spacer -"), not products

    images = product.get("images") or []
    image_url = str(images[0].get("src")) if images and images[0].get("src") else ""

    tags = [str(t) for t in (product.get("tags") or [])]
    metadata = extract_outfit_metadata(title=title, product_type=str(product.get("product_type") or ""), tags=tags)

    return {
        "shopify_id": int(shopify_id),
        "store_url": brand.store_url,
        "source": "shopify",  # provenance
        "brand": brand.canonical_brand,
        "title": title,
        "product_type": str(product.get("product_type") or ""),
        "canonical_category": category,
        "colors": _extract_colors(product),
        "gender": _extract_gender(product, brand),
        "price_cents": price_cents,
        "currency": "USD",
        "image_url": image_url,
        "product_url": f"{brand.store_url}/products/{handle}",
        "handle": handle,
        "available": _available(product),
        "tags": tags,
        **metadata,
        "color_image_urls": extract_color_image_urls(product),
        "image_quality": image_quality(product),
        "metadata_version": 1,
    }


def row_to_feed_dict(row: dict[str, Any]) -> dict[str, Any]:
    """A local_products row -> the SerpAPI-compatible dict the engine's Product.from_raw
    consumes. `source` is the brand DISPLAY name (not the provenance column); colors ride in
    `extensions` (title-cased) so the palette-scoring path that reads extensions still fires
    on a color-less title. `product_url` carries the real brand domain for classification."""
    cents = row.get("price_cents")
    price = f"${cents / 100:.2f}" if cents is not None else ""
    colors = row.get("colors") or []
    product_url = row.get("product_url") or ""
    return {
        "product_id": f"shopify_{row.get('brand', '')}_{row.get('shopify_id', '')}".lower().replace(" ", "_"),
        "title": row.get("title") or "",
        "brand": row.get("brand") or "",
        "price": price,
        "currency": row.get("currency") or "USD",
        "image_url": row.get("image_url") or "",
        "product_url": product_url,
        "source": row.get("brand") or "",  # display name — the card shows this verbatim
        "rating": None,
        "reviews": None,
        "extensions": [c.title() for c in colors],
        "immersive_token": "",  # brand-direct URL is already final — retailer-link enrichment no-ops
        # R3 Pass C (C6, Marcus R2). Stock status EXISTS on `local_products` and was dropped here,
        # at the feed boundary — so no candidate anywhere in the pipeline knew whether it was still
        # buyable. Carried through on its own merits. It does NOT make labelled re-introduction
        # shippable: that needs price history and seasonality too, and neither exists anywhere
        # (engine.Product carries fifteen fields and none of the three), which is why R2 put
        # re-introduction out of scope this round.
        "available": row.get("available"),
        # F2 (CD board id 28): the direct brand URL IS the destination, so mirror it into
        # retailer_url. SerpAPI leaves retailer_url None until enrichment; local fills it here so
        # the iOS card reads retailer_url uniformly and local cards don't render dead links.
        "retailer_url": product_url,
    }
