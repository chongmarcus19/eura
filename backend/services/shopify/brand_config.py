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

`distinguishes_gender` says whether that fallback is TRUSTWORTHY for this store, and it is
the difference between a leak and an empty catalogue. Two populations, measured on the live
13,844-row index:

  BLIND STORES tag nothing per product and sell no womenswear at all -- Drake's (0% of its
  888 rows carry gender evidence), Stan Ray 0%, Norse Projects 0%, Noah 0%, 3sixteen 0%,
  Corridor 0%, Grant Stone 0%, Rogue Territory 0%, Needles 0%, Schott 0%, Lady White 0%,
  Aime Leon Dore 1%, Percival 14%. For these the default is the ONLY signal and it is right;
  distrusting it takes Drake's and Filson to zero rows and guts the men's index.

  DISCRIMINATING STORES mark gender on MOST products AND sell womenswear, so a product with
  no marking is a genuine gap rather than a menswear row -- Sunspel 100%, Nisolo 100%,
  Belstaff 100%, Thursday Boot 99%, Beckett Simonon 93%, Alex Mill 92%, Dickies 90%,
  Fear of God 88%, Kith 78%, Rowing Blazers 65%, plus GREATS and Oliver Cabell. These carry
  `distinguishes_gender=True` and an unmarked row resolves to 'unknown' instead of silently
  entering the men's pool.

TWO STORES SIT BETWEEN THE POPULATIONS AND BOTH KEEP THEIR DEFAULT, for the same reason:
partial coverage is not evidence of anything.
  Filson  21% coverage -- and 100% of that evidence is WOMENSWEAR. A store that labels only
          its women's line makes the ABSENCE of a label evidence of MENSWEAR, so flagging it
          would be exactly backwards; it keeps its default and its 604 rows.
  Sporty & Rich 36%, Champion 22% -- they mark some products and not most, so an unmarked row
          says nothing either way. Their women's rows are caught by the evidence pass itself.

MEASURED EFFECT of the flags above, against the live index: the men/unisex pool goes
12,416 -> 10,842 (-12.7%) and the 605 women's rows currently leaking into it go to 0. The
naive version of this rule -- distrust every dual-line brand -- costs 35.2% and takes Drake's
(888 rows) and Filson (604) to ZERO, which is why the population test exists at all.

The flag is a checked-in constant, deliberately, rather than a ratio computed at sync time --
a threshold that moves with the catalogue is a threshold that silently reclassifies rows on a
Tuesday. Recompute it on purpose when brands are added (see scripts/gender_coverage.py).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ShopifyBrand:
    key: str  # stable slug used in product_id + --only CLI selection
    canonical_brand: str  # brand-graph full_name — stored + displayed
    store_url: str  # store base (no trailing slash); scopes the unique key + stale-mark
    default_gender: str = "men"  # 'men' | 'women' | 'unisex' fallback
    # True when this store marks gender on most products AND sells womenswear, so an
    # UNMARKED product is a real gap rather than menswear. See the module docstring.
    distinguishes_gender: bool = False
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
    ShopifyBrand("alex_mill", "Alex Mill", "https://www.alexmill.com", distinguishes_gender=True),
    ShopifyBrand("taylor_stitch", "Taylor Stitch", "https://www.taylorstitch.com"),
    ShopifyBrand("sporty_and_rich", "Sporty & Rich", "https://sportyandrich.com", default_gender="unisex"),
    # 12-brand expansion (board id 48/49) — all confirmed in brand_graph.jsonl before adding.
    ShopifyBrand("fear_of_god", "Fear of God", "https://www.fearofgod.com", distinguishes_gender=True),
    ShopifyBrand("kith", "Kith", "https://kith.com", distinguishes_gender=True),
    ShopifyBrand("drakes", "Drake's", "https://www.drakes.com"),
    ShopifyBrand("sunspel", "Sunspel", "https://www.sunspel.com", distinguishes_gender=True),
    ShopifyBrand("filson", "Filson", "https://www.filson.com"),
    ShopifyBrand("belstaff", "Belstaff", "https://www.belstaff.com", distinguishes_gender=True),
    ShopifyBrand("schott_nyc", "Schott NYC", "https://www.schottnyc.com"),
    ShopifyBrand("stan_ray", "Stan Ray", "https://www.stanray.com"),
    ShopifyBrand("rowing_blazers", "Rowing Blazers", "https://rowingblazers.com", distinguishes_gender=True),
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
    ShopifyBrand("dickies", "Dickies", "https://www.dickies.com", distinguishes_gender=True),
    ShopifyBrand("champion", "Champion", "https://www.champion.com"),
    ShopifyBrand("percival", "Percival", "https://www.percivalclo.com"),
    ShopifyBrand("norse_projects", "Norse Projects", "https://norseprojects.com"),
    ShopifyBrand("lady_white_co", "Lady White Co.", "https://ladywhiteco.com"),
    # Footwear — the thinnest categories in the index.
    ShopifyBrand("thursday_boots", "Thursday Boot Company", "https://thursdayboots.com", distinguishes_gender=True),
    ShopifyBrand("grant_stone", "Grant Stone", "https://grantstoneshoes.com"),
    ShopifyBrand("beckett_simonon", "Beckett Simonon", "https://beckettsimonon.com", distinguishes_gender=True),
    ShopifyBrand("oliver_cabell", "Oliver Cabell", "https://olivercabell.com", distinguishes_gender=True),
    ShopifyBrand("greats", "GREATS", "https://greats.com", distinguishes_gender=True),
    ShopifyBrand("nisolo", "Nisolo", "https://nisolo.com", distinguishes_gender=True),
]

BRANDS_BY_KEY: dict[str, ShopifyBrand] = {b.key: b for b in BRANDS}
