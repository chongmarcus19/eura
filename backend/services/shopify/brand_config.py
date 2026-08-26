"""The vouched DTC brands whose public Shopify /products.json feeds we ingest.

Each store is single-brand, so `canonical_brand` from config is authoritative — this IS
the "Stüssy vendor override" (board Q6): store config's canonical brand and ignore
Shopify's per-product `vendor` field, which is inconsistent across stores. The canonical
form is the brand-graph full_name (services/fashion/data/brand_graph.jsonl) so a
local-index row and a SerpAPI row for the same brand group identically under max_per_brand
(which keys on the exact `brand` string).

`default_gender` is the fallback when a product carries no gender tag: 'men' for the
menswear stores, 'unisex' where the brand genuinely is (Sporty & Rich). Per-product tags
(mens/womens) still override it at normalization time (see normalize._extract_gender).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ShopifyBrand:
    key: str  # stable slug used in product_id + --only CLI selection
    canonical_brand: str  # brand-graph full_name — stored + displayed
    store_url: str  # store base (no trailing slash); scopes the unique key + stale-mark
    default_gender: str = "men"  # 'men' | 'women' | 'unisex' fallback
    products_json_path: str = "/products.json"

    @property
    def domain(self) -> str:
        """Bare host of the store, e.g. 'stussy.com'. Real domain lives in product_url too;
        classification/legitimacy key on that, not on this."""
        host = self.store_url.split("://", 1)[-1]
        host = host.split("/", 1)[0]
        return host[4:] if host.startswith("www.") else host


# Ordered; --only on the sync CLI filters by `key`.
# canonical_brand MUST be the exact brand-graph full_name — the taste-lane gate
# (query._lane_gate) and max_per_brand both key on it. store_url is the recon-confirmed
# working /products.json base (board id 40/48). The sync's browser UA (_get_json) is global,
# so Corridor/Kith — which 503'd on a bot UA — are covered without any per-brand config.
BRANDS: list[ShopifyBrand] = [
    ShopifyBrand("noah", "Noah", "https://noahny.com"),
    ShopifyBrand("aime_leon_dore", "Aimé Leon Dore", "https://www.aimeleondore.com"),
    ShopifyBrand("stussy", "Stüssy", "https://www.stussy.com"),
    ShopifyBrand("3sixteen", "3sixteen", "https://www.3sixteen.com"),
    ShopifyBrand("rogue_territory", "Rogue Territory", "https://www.rogueterritory.com"),
    ShopifyBrand("alex_mill", "Alex Mill", "https://www.alexmill.com"),
    ShopifyBrand("taylor_stitch", "Taylor Stitch", "https://www.taylorstitch.com"),
    ShopifyBrand("sporty_and_rich", "Sporty & Rich", "https://sportyandrich.com", default_gender="unisex"),
    # 12-brand expansion (board id 48/49) — all confirmed in brand_graph.jsonl before adding.
    ShopifyBrand("fear_of_god", "Fear of God", "https://www.fearofgod.com"),
    ShopifyBrand("kith", "Kith", "https://kith.com"),
    ShopifyBrand("drakes", "Drake's", "https://www.drakes.com"),
    ShopifyBrand("sunspel", "Sunspel", "https://www.sunspel.com"),
    ShopifyBrand("filson", "Filson", "https://www.filson.com"),
    ShopifyBrand("belstaff", "Belstaff", "https://www.belstaff.com"),
    ShopifyBrand("schott_nyc", "Schott NYC", "https://www.schottnyc.com"),
    ShopifyBrand("stan_ray", "Stan Ray", "https://www.stanray.com"),
    ShopifyBrand("rowing_blazers", "Rowing Blazers", "https://rowingblazers.com"),
    ShopifyBrand("wtaps", "WTAPS", "https://www.wtaps.com"),
    ShopifyBrand("needles", "Needles", "https://needlesjp.com"),
    ShopifyBrand("corridor", "Corridor", "https://corridornyc.com"),
    # BREADTH, NOT DEPTH (2026-08-26, board Goal 1b). Under illustration-only the bar is "does
    # this look like the thing she described", so a wider shallower index is strictly better
    # than more rows per brand — and the batch exposed the gaps by category rather than by
    # taste. Measured on the live 19,551-row index before choosing these, men+unisex:
    #
    #     derby 16 · sandal 41 · loafer 98 · sneaker 126 · boot 177 · shoe 248
    #     trench 5 · overcoat 5 · peacoat 11 · suit 14
    #
    # Footwear was the thinnest surface in the whole index and six of the eleven below are
    # footwear houses. The rest are the mass-market and basics tiers the batch found missing
    # when she named a Uniqlo-level piece and the index could only answer with a $300 one.
    #
    # EVERY ONE IS ALREADY IN brand_graph.jsonl AND MARKED `retrievable_via: shopify`, so this
    # adds no curated data and needs no brand-graph branch — the vouching gate is untouched.
    # Each was probed against its live /products.json before being added; Carhartt, Todd
    # Snyder, Buck Mason, SuitShop and Kotn are in the graph too and are NOT here because
    # their endpoints 403 or 404 (Shopify Plus stores can disable it). Named rather than
    # silently omitted, so nobody re-derives the same list.
    #
    # `default_gender="men"` throughout, including the balanced houses: `_extract_gender` now
    # promotes an explicit "women" in the title above a store-wide tag, and these stores title
    # their womenswear ("Men's Huarache Sandal", "Women's ..."), so the leak the fallback used
    # to cause is caught one layer up.
    ShopifyBrand("dickies", "Dickies", "https://www.dickies.com"),
    ShopifyBrand("champion", "Champion", "https://www.champion.com"),
    ShopifyBrand("percival", "Percival", "https://www.percivalclo.com"),
    ShopifyBrand("norse_projects", "Norse Projects", "https://norseprojects.com"),
    ShopifyBrand("lady_white_co", "Lady White Co.", "https://ladywhiteco.com"),
    # Footwear — the thinnest categories in the index.
    ShopifyBrand("thursday_boots", "Thursday Boot Company", "https://thursdayboots.com"),
    ShopifyBrand("grant_stone", "Grant Stone", "https://grantstoneshoes.com"),
    ShopifyBrand("beckett_simonon", "Beckett Simonon", "https://beckettsimonon.com"),
    ShopifyBrand("oliver_cabell", "Oliver Cabell", "https://olivercabell.com"),
    ShopifyBrand("greats", "GREATS", "https://greats.com"),
    ShopifyBrand("nisolo", "Nisolo", "https://nisolo.com"),
]

BRANDS_BY_KEY: dict[str, ShopifyBrand] = {b.key: b for b in BRANDS}
