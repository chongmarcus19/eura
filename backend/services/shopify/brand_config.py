"""The 8 vouched DTC brands whose public Shopify /products.json feeds we ingest.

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
BRANDS: list[ShopifyBrand] = [
    ShopifyBrand("noah", "Noah", "https://noahny.com"),
    ShopifyBrand("aime_leon_dore", "Aimé Leon Dore", "https://www.aimeleondore.com"),
    ShopifyBrand("stussy", "Stüssy", "https://www.stussy.com"),
    ShopifyBrand("3sixteen", "3sixteen", "https://www.3sixteen.com"),
    ShopifyBrand("rogue_territory", "Rogue Territory", "https://www.rogueterritory.com"),
    ShopifyBrand("alex_mill", "Alex Mill", "https://www.alexmill.com"),
    ShopifyBrand("taylor_stitch", "Taylor Stitch", "https://www.taylorstitch.com"),
    ShopifyBrand("sporty_and_rich", "Sporty & Rich", "https://sportyandrich.com", default_gender="unisex"),
]

BRANDS_BY_KEY: dict[str, ShopifyBrand] = {b.key: b for b in BRANDS}
