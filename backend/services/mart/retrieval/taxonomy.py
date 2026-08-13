"""Need category -> Shopify taxonomy category id.

WHY THIS IS THE MOST IMPORTANT FILE IN THE PACKAGE

Under `filters.shops` the search is confined to a handful of merchants. When a gated shop
does not stock the requested silhouette, Catalog does not return empty — it returns the
nearest thing that shop DOES stock. Measured, without this filter:

    "suede chelsea boots tan earth tone leather sole" against Ami Paris  -> sneakers, jeans, a hoodie
    "woven leather belt tan cognac dress casual" against 3 brands        -> trousers, suit jackets
    "straight fit chinos stone khaki cotton twill" against Alex Mill     -> a denim shirt, a work jacket

That is the WORSE failure mode than SerpAPI's. SerpAPI failed loudly by returning nothing,
which is detectable and is what the requery fallback exists for. Catalog fails quietly with
a plausible product from the right brand at the right price with a working checkout URL, and
nothing downstream catches it — the taste layer would happily surface a sneaker as the answer
to a chelsea boot need.

With `filters.categories` set to the matching taxonomy id, measured on the same three:

    chelsea boots -> 0 results (Ami Paris genuinely has no boots)
    belt          -> 0 results
    chinos        -> 8 results, all pants, the denim shirt gone

Control: the boots query with categories=Sneakers returns the Mirage sneakers, so the filter
discriminates rather than just suppressing.

Zero is the RIGHT answer there. An honest empty is detectable and routes to the SerpAPI
fallback, which then serves a real boot. This trades a quiet wrong answer for a loud absence,
which raises the fallback rate and raises correctness with it.

MAPPING DISCIPLINE
Each need category maps to the BROADEST taxonomy node that still excludes the substitutions
we measured. `boots` maps to Boots (aa-8-3) rather than Shoes (aa-8), because Shoes would
re-admit the sneakers. `outerwear` maps to the Outerwear parent rather than Coats & Jackets,
because vests and parkas are legitimately outerwear and the parent holds them all.

A need category NOT in this map sends no category filter, falls through to the silhouette
guard, and is logged. That is a deliberate open door: a new category from the need generator
degrades to today's behaviour rather than returning nothing.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# Verified against the Shopify Standard Product Taxonomy (dist/en/categories.txt).
# The API takes PLAIN ID STRINGS in a list — `["aa-8-3"]`. A list of dicts is rejected
# ("value at /catalog/filters/categories/0 is not a string"), and a bare string is rejected
# ("not an array"). Both shapes were tried; this is the one that works.
NEED_TAXONOMY: dict[str, list[str]] = {
    # --- tops -----------------------------------------------------------------------------
    "shirts": ["aa-1-13-7"],  # Clothing Tops > Shirts
    "oxford_shirts": ["aa-1-13-7"],
    "western_shirts": ["aa-1-13-7"],
    "linen": ["aa-1-13-7"],
    "tees": ["aa-1-13-8"],  # Clothing Tops > T-Shirts
    "basics": ["aa-1-13-8"],
    "polos": ["aa-1-13-6"],  # Clothing Tops > Polos
    # Overshirts are a shirt-jacket hybrid; both nodes are legitimate and excluding either
    # loses real product, so this is deliberately the one multi-id entry with a wide reading.
    "overshirts": ["aa-1-13-5", "aa-1-13-7"],
    "sweatshirts": ["aa-1-13-14"],  # Clothing Tops > Sweatshirts
    "hoodies": ["aa-1-13-13"],  # Clothing Tops > Hoodies
    "knitwear": ["aa-1-13-12"],  # Clothing Tops > Sweaters
    "sweaters": ["aa-1-13-12"],
    # --- bottoms --------------------------------------------------------------------------
    # Pants (aa-1-12) is the parent covering chinos, trousers and jeans. The taxonomy has no
    # separate denim node under Clothing, so `denim` maps here too — the QUERY still carries
    # "selvedge"/"raw indigo", so semantic search does the fabric work while the taxonomy
    # filter does the silhouette work. That division is the whole design.
    "trousers": ["aa-1-12"],
    "chinos": ["aa-1-12"],
    "pants": ["aa-1-12"],
    "cargo_pants": ["aa-1-12"],
    "denim": ["aa-1-12"],
    "shorts": ["aa-1-14"],  # Clothing > Shorts
    # Board 90. MEASURED, not guessed — this file's own rule, and the reason `dress_shoes` is
    # still unmapped below. Each node was probed live and cross-checked with a query it should
    # REFUSE: aa-1-4 answers "wool tailored trousers" with wool DRESSES, and aa-1-15 answers it
    # with "Trouser Skirt" and "Skirt Pants". That is the node constraining the silhouette while
    # the query does the fabric work, which is the division this file is built on. The near
    # misses are recorded so nobody re-probes them: aa-1-6 is intimates, aa-1-9 one-pieces
    # (rompers/jumpsuits), aa-1-16 skorts, aa-1-17 pants.
    "dresses": ["aa-1-4"],
    "skirts": ["aa-1-15"],
    # --- outerwear ------------------------------------------------------------------------
    # The Outerwear PARENT, not Coats & Jackets — vests, parkas and gilets are all
    # legitimately outerwear and the parent is the only node that holds them together.
    "outerwear": ["aa-1-10"],
    "jackets": ["aa-1-10"],
    "trucker_jackets": ["aa-1-10"],
    "blazers": ["aa-1-19", "aa-1-10"],  # Suits + Outerwear: an odd jacket sits in both
    "suits": ["aa-1-19"],  # Clothing > Suits
    "tailoring": ["aa-1-19"],
    # --- footwear -------------------------------------------------------------------------
    # Boots, NOT Shoes. Shoes (aa-8) re-admits the sneakers this filter exists to exclude.
    "boots": ["aa-8-3"],
    "sneakers": ["aa-8-8", "aa-8-1"],  # Sneakers + Athletic Shoes
    "sandals": ["aa-8-6"],
    # `dress_shoes` and `loafers` are DELIBERATELY UNMAPPED. The Shoes node has exactly
    # Athletic / Boots / Flats / Heels / Sandals / Slippers / Sneakers — no Oxfords or
    # Derbies. Mapping them to Flats is a guess that could zero out the whole category if
    # merchants file oxfords elsewhere, and unlike boots and belts I have no measurement
    # saying it helps. Unmapped means no category filter and the guard backstops, which is
    # today's behaviour — strictly safer than a guess that silently returns nothing.
    # --- accessories ----------------------------------------------------------------------
    # `accessories` is DELIBERATELY ABSENT. It is a wide need category over a narrow query
    # ("woven leather belt") and it failed 3 of 3 measured feed runs. It routes to SerpAPI
    # before a Catalog call is spent — see EURA_CATALOG_ACCESSORIES_SERP. The specific
    # accessory categories below are mapped for the day the need generator emits them.
    "belts": ["aa-2-6"],
    "hats": ["aa-2-17"],
    "caps": ["aa-2-17"],
    "scarves": ["aa-2-26"],  # Scarves & Shawls
    "ties": ["aa-2-23"],  # Neckties
    "eyewear": ["aa-2-27"],  # Sunglasses
    "socks": ["aa-1-18"],
    "underwear": ["aa-1-8-3"],  # Men's Undergarments > Men's Underwear
    "activewear": ["aa-1-1"],
    "loungewear": ["aa-1-17"],  # Sleepwear & Loungewear
}


def taxonomy_ids_for(need_category: str | None) -> list[str]:
    """Taxonomy ids for a need category, or [] when unmapped.

    Empty means "send no category filter" — the call still happens and the silhouette guard
    becomes the backstop. An unmapped category degrading to today's behaviour is much safer
    than one returning nothing.
    """
    if not need_category:
        return []
    ids = NEED_TAXONOMY.get(need_category.strip().lower())
    if not ids:
        logger.debug("catalog_taxonomy_unmapped need_category=%r (guard is the backstop)", need_category)
        return []
    return list(ids)
