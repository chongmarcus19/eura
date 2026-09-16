"""Conversational product recommendation — coaching's entry to Mart.

This is the FIRST production caller of the calibrated retrieval engine. Until now
the engine (`harness/engine.py`) was real product logic exercised only by the eval
harness (runner/grader/MCP). Coaching's shop handler builds a need from the live
user model — taste identity + gender + an optional budget parsed from the utterance
— and calls `recommend_products`, which runs it through the LOCKED shipping config
(`brand_gate_filtered`): brand gate + constraint filter + knowledge-layer fit rules.
Same engine the harness A/Bs, here invoked for real instead of by the simulation.

The engine files stay under `harness/` on purpose — relocating them would disturb
the locked frozen fixtures (a billable re-record) for no functional gain. This
module is the clean seam between coaching and that engine; the simulation
(runner/grader/MCP) stays behind.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from typing import Any

from services.mart.audience import AGE_RE, drop_age_items

# R6 parity D1 — the SAME title rules the Mart feed applies in `app_feed.serialize_item`.
from services.mart.display_title import display_title
from services.mart.garment_vocab import detected_color, first_garment_noun, normalize_gender

# Brand resolution moved to a shared module (CD R2 Pass D2) so the feed path (runner.run_spec)
# and this conversational path resolve retailer-as-brand identically. Re-exported under the
# original private names so existing call sites + tests (rc._resolve_brand, rc._is_known_retailer,
# rc._looks_like_domain, rc.KNOWN_RETAILERS, ...) resolve unchanged.
from services.mart.harness.brands import (  # noqa: F401 — re-exported for callers/tests
    KNOWN_RETAILERS,
    _brand_from_retailer_title,
    _brand_from_title,
    _is_known_retailer,
    _looks_like_domain,
)
from services.mart.harness.brands import (
    resolve_brand as _resolve_brand,
)
from services.mart.harness.domains import LOW_CREDIBILITY_NAMES, classify_source

logger = logging.getLogger(__name__)

# The shipping config — the string the feed/preview paths also lock to (see
# harness/engine.py ENGINE_CONFIGS). brand gate + constraint filter + fit rules.
_SHIP_CONFIG = "brand_gate_filtered"

# Major multi-brand retailers — used only as a dedup tie-break (prefer a trusted
# retailer over a marketplace listing of the same product). Not exhaustive; a miss
# just falls through to the lowest-price tie-break.
_MAJOR_RETAILERS: tuple[str, ...] = (
    "nordstrom",
    "ssense",
    "end.",
    "endclothing",
    "mr porter",
    "mrporter",
    "mytheresa",
    "matchesfashion",
    "zappos",
    "huckberry",
    "backcountry",
    "rei",
    "todd snyder",
    "j.crew",
    "jcrew",
    "uniqlo",
    "everlane",
    "bloomingdale",
)

# Lazily-built real search function (SerpAPI-backed SearchService). Cached so a
# coaching turn doesn't reconstruct the service every call.
_search_fn: Any = None


_search_fn_engine: str = ""


def _get_search_fn() -> Any:
    global _search_fn, _search_fn_engine
    import utils.config as _cfg

    # The cache is keyed on the ENGINE, not just on being non-None. Rollback is a flag flip
    # with no redeploy — but this module-level cache is built once per process, so a plain
    # `if _search_fn is None` would pin whichever engine was live at the first coaching turn
    # and ignore the flag until a restart. That is precisely the rollback path failing on the
    # voice surface, which is the one place a bad engine is most visible.
    engine = (getattr(_cfg, "EURA_RETRIEVAL_ENGINE", "serpapi") or "serpapi").strip().lower()
    if _search_fn is None or _search_fn_engine != engine:
        from services.mart.retrieval import get_search_fn
        from utils.config import (
            EURA_SHOP_OPENWEB_SOFT_DEADLINE_S,
            EURA_SHOP_SERPAPI_MAX_RETRIES,
            EURA_SHOP_SERPAPI_TIMEOUT,
        )

        # Voice-scoped budget: fail fast (5s/1 by default) so a slow SerpAPI call
        # can't blow the spoken-response cap. The feed/fixture paths build their own
        # SearchService at the global 15s/2 default — untouched.
        #
        # Routed through the retrieval factory (EURA_RETRIEVAL_ENGINE). With the flag unset
        # this resolves to the SerpAPI retriever, which wraps the same `default_search_fn`
        # with the same timeout budget — byte-identical to what this line did before. The
        # timeouts stay SerpAPI-specific because the Catalog client owns its own budget and
        # its own ~2 calls/sec pacing; a voice-path timeout would not apply to it.
        _search_fn = get_search_fn(
            timeout=EURA_SHOP_SERPAPI_TIMEOUT,
            max_retries=EURA_SHOP_SERPAPI_MAX_RETRIES,
            openweb_soft_deadline=EURA_SHOP_OPENWEB_SOFT_DEADLINE_S,
        )
        _search_fn_engine = engine
    return _search_fn


# Seller-tier sort order. Unknown sits ABOVE resale and below a recognised seller: "I cannot tell
# who this is" is not the same claim as "I can tell, and it is a reseller", and only the second
# earns a demotion it can be dropped for.
_SELLER_TIER_RANK = {
    "brand_direct": 0,
    "authorized_retailer": 1,
    None: 2,
    "unverified_or_resale": 3,
}


def _rank_by_seller_tier(products: list[Any], query: str) -> list[Any]:
    """Rank a named-brand result by WHO IS SELLING IT, and drop resale when better rows exist.

    Never empties the list: the drop is guarded on there being survivors. Logs one line per shop
    turn so the tier mix is a number rather than an argument.
    """
    from services.mart import first_party as _fp

    records = _fp.brand_records(query)
    if not records:
        return products

    tiers = [(p, _fp.seller_tier(_seller_row(p), records)) for p in products]
    counts: dict[str, int] = {}
    for _p, tier in tiers:
        counts[str(tier)] = counts.get(str(tier), 0) + 1

    keepable = [p for p, tier in tiers if tier != _fp.UNVERIFIED]
    dropped = len(products) - len(keepable)
    if keepable and dropped:
        tiers = [(p, t) for p, t in tiers if t != _fp.UNVERIFIED]
    else:
        dropped = 0

    logger.info(
        "[SHOP] seller_tier query=%r direct=%d authorized=%d unknown=%d resale=%d dropped=%d",
        query,
        counts.get("brand_direct", 0),
        counts.get("authorized_retailer", 0),
        counts.get("None", 0),
        counts.get("unverified_or_resale", 0),
        dropped,
    )
    return [p for p, _t in sorted(tiers, key=lambda pt: _SELLER_TIER_RANK.get(pt[1], 2))]


def _seller_row(p: Any) -> dict[str, Any]:
    """The seller-bearing fields of a Product, as the dict `first_party` reads."""
    return {
        "source": getattr(p, "source", "") or "",
        "seller_domain": getattr(p, "seller_domain", "") or "",
        "product_url": getattr(p, "product_url", "") or "",
        "engine": getattr(p, "engine", "") or "",
        "catalog_tier": getattr(p, "catalog_tier", None),
    }


def _card(p: Any) -> dict[str, Any]:
    """Trim a normalized engine Product to the fields a coaching card needs.

    `immersive_token` rides along so the retailer-link enrichment can resolve the
    real store URL; it's popped from the card before it's returned to the handler.

    Problem 8 R2 FIX 2 — `source_type="resale"` labels curated/authenticated resale
    (Grailed, The RealReal, StockX, GOAT…) and any floor-backfilled junk resale so
    coaching can say "this one's secondhand via Grailed". This is a DISPLAY flag, not a
    drop — and it is intentionally computed regardless of EURA_SHOP_SOURCE_QUALITY: the
    label must hold even when source-quality FILTERING is off. `classify_source` is the
    single source of truth (services/mart/harness/domains.py). `_card` runs only on the
    final top_n slice, so this is at most top_n classifications.

    R6 PARITY D1 — `title` is CLEANED here, by the same `display_title` the Mart feed applies in
    `app_feed.serialize_item`. One rule, both doors: the discipline C4 established between the app
    renderer and the harness renderer, extended to the third renderer nobody had counted. Without
    it the voice shop strip showed the raw merchant string (SKU tails, bracketed heads, colourway
    junk) while the feed showed the cleaned one — two names for the same product inside one app —
    and Eura read the raw one out loud, because the narration summary reads this same field.

    NOTHING ON THIS PATH KEYS ON IT, checked rather than assumed. The consumers are the narration
    summary (`_narrate_products`, chat_handlers.py), the readback stash (`_SHOP_STASH_FIELDS`) and
    the sidecar wire (`_SHOP_CARD_FIELDS`, api/routes/hume.py) — all display. The dislike filter
    matches the Product object UPSTREAM of `_card`, so it still sees the raw title, and
    `classify_source` below is deliberately still passed `p.title`: it reads the title as a
    MERCHANT-NAME signal, and cleaning is exactly what would strip the merchant tail it looks for.
    Same split `app_feed` makes — identity and classification off the raw record, display off
    `display_title`.
    """
    return {
        "title": display_title(p.title),
        "brand": p.brand,
        "price": p.raw_price,
        "source": p.source,
        "source_type": "resale"
        if classify_source(p.source, p.product_url, p.brand, p.title) in ("curated_resale", "junk_resale")
        else "",
        "image_url": p.image_url,
        "product_url": p.product_url,
        "category": getattr(p, "category", "") or "",
        "immersive_token": getattr(p, "immersive_token", "") or "",
        # WHICH LANE SERVED THIS ROW — "catalog" | "serpapi". `retrieval/base.py` puts `engine`
        # on every row precisely so a mixed pool stays attributable ("Branch B mixes Catalog
        # survivors with SerpAPI backfill"), and this trim dropped it, so by the time a product
        # reached a card, a stash or a report, the lane was gone. The only way left to tell a
        # vouched Catalog row from an open-web one was to remember which flags were set and
        # reason about their names — which failed twice in two days, for two different people,
        # on EURA_SHOP_OPENWEB_PRIMARY (board NON-OUTFIT-SCENARIOS-2026-08-26, posts 9 and 10).
        #
        # ADDITIVE AND INVISIBLE TO PRODUCTION: `card_contract.SHOP_CARD_FIELDS` whitelists what
        # crosses either transport and does not include `engine`, so nothing new reaches the
        # phone. It reaches the harness, the stash and the report, which is where the question
        # gets asked.
        "engine": getattr(p, "engine", "") or "",
        # WHO SOLD IT. Same standing as `engine` above and added for the same reason: a brand
        # claim is only worth what the seller behind it is worth, and by the time a product
        # reached a card that fact had been thrown away — which is how five H&M-titled cards from
        # five different resellers shipped as H&M. Also NOT in `card_contract.SHOP_CARD_FIELDS`,
        # so nothing new crosses to the phone; the harness, the stash and the report can see it.
        "seller_domain": getattr(p, "seller_domain", "") or "",
    }


# `_DOMAIN_LIKE`, `_COUNTRY_SUFFIX`, `_GENDER_MARKER`, `_PROPER_SPAN`, `_looks_like_domain`,
# `KNOWN_RETAILERS`, `_is_known_retailer`, `_brand_from_title`, `_brand_from_retailer_title`, and
# `_resolve_brand` moved to services/mart/harness/brands.py (CD R2 Pass D2) and are re-imported at
# the top of this module — one shared definition for the feed and conversational paths.


# R4 P5 — sources a real stylist would clearly avoid recommending from: liquidation/gray-market
# marketplaces (Temu/Shein/Wish/AliExpress/DHgate) and unbranded formalwear discounters (MensUSA,
# Contempo Suits, CALI Clothing, Fashion Nova) that surfaced in Step 16. Products from these are
# DEMOTED below recognized-source products, never dropped (they may be the only results). Kept
# deliberately conservative — legit small brands (Flint and Tinder, Thursday Boot Co.) are NOT
# here. Lowercased, exact/prefix-matched like KNOWN_RETAILERS, never substring (a substring test
# would false-match "wish" inside "Wishlist Boutique").
# CD Pass A: the SET now lives in harness/domains.py (LOW_CREDIBILITY_NAMES) so the feed
# (engine._retailer_rank via classify_source) and the shop (_is_low_credibility below) share ONE
# definition. This module keeps its own exact/prefix matcher; only the source of truth moved.
LOW_CREDIBILITY_SOURCES: frozenset[str] = LOW_CREDIBILITY_NAMES


def _is_low_credibility(source: str) -> bool:
    """True if `source` is a low-credibility retailer to demote (reuses `_is_known_retailer`'s
    exact / prefix-before-" - " matching, so "MensUSA - Formal Wear" -> "mensusa" is caught).
    Case-insensitive, never substring."""
    norm = source.strip().lower()
    if not norm:
        return False
    base = norm.split(" - ", 1)[0].strip()
    return norm in LOW_CREDIBILITY_SOURCES or base in LOW_CREDIBILITY_SOURCES


def _is_major(p: Any) -> bool:
    blob = f"{getattr(p, 'source', '') or ''} {getattr(p, 'domain', '') or ''}".lower()
    return any(r in blob for r in _MAJOR_RETAILERS)


def _pick_winner(a: Any, b: Any) -> Any:
    """Dedup tie-break: a trusted major retailer beats a marketplace; else lower price."""
    a_major, b_major = _is_major(a), _is_major(b)
    if a_major != b_major:
        return a if a_major else b
    pa = a.price_amount if a.price_amount is not None else float("inf")
    pb = b.price_amount if b.price_amount is not None else float("inf")
    return a if pa <= pb else b


def _dedup(products: list[Any]) -> list[Any]:
    """Collapse the same product surfaced by multiple retailers.

    Groups by (resolved_brand, detected_color, first_garment_noun) — looser than full-
    title matching (which is too brittle across retailer title formats), but color keeps
    distinct colorways apart. Two same-color/same-category models of one brand may merge;
    over-dedup beats showing the same boot 3x. First-seen order is preserved.
    """
    winners: dict[tuple[str, str, str], int] = {}
    result: list[Any] = []
    for p in products:
        title = getattr(p, "title", "") or ""
        key = (str(getattr(p, "brand", "") or "").lower(), detected_color(title), first_garment_noun(title))
        if not any(key):  # no signal to group on — keep as-is
            result.append(p)
            continue
        if key in winners:
            idx = winners[key]
            result[idx] = _pick_winner(result[idx], p)
        else:
            winners[key] = len(result)
            result.append(p)
    return result


# --- Fix C (board #25): category inference to re-enable the brand gate ----------
# The voice path never sets `category`, so the gate (which maps category -> graph
# brands) is bypassed -> open-web, off-taste, off-budget. We infer the cell from the
# query and ADOPT it only when the gate has enough coverage to steer.
MIN_STEER_BRANDS = 3

# Garment HEAD noun -> spec-category cell (a brand_gate _CATEGORY_TO_GRAPH key).
# `first_garment_noun` returns the head noun ("navy field jacket" -> "jacket",
# "chelsea boots" -> "chelsea"), so this maps the noun, not the full phrase.
# Ambiguous tokens are intentionally ABSENT -> stay unmapped -> open-web (no
# regression): `oxford` (shirt vs shoe), and any noun not in GARMENT_NOUNS (`chukka`).
_NOUN_TO_CATEGORY: dict[str, str] = {
    "jacket": "outerwear",
    "coat": "outerwear",
    "parka": "outerwear",
    "trench": "outerwear",
    "blazer": "outerwear",
    "vest": "outerwear",
    # Board id 5 P4 — the outerwear words board R4 P1 added to GARMENT_NOUNS so a bare "find me a
    # bomber" would stop being deflected. They were never added HERE, so they passed the guard and
    # then inferred no category: no taxonomy filter, no Catalog tier-2 call, straight to the open
    # web. The noun-less deflect was fixed and the engine bypass was left behind it.
    "bomber": "outerwear",
    "windbreaker": "outerwear",
    "puffer": "outerwear",
    "anorak": "outerwear",
    "peacoat": "outerwear",
    "overcoat": "outerwear",
    "raincoat": "outerwear",
    "gilet": "outerwear",
    "boot": "boots",
    "chelsea": "boots",
    "derby": "boots",
    # "loafer" IS DELIBERATELY UNMAPPED, for exactly the reason the "shoe" note below records —
    # it was simply missed in that pass. It mapped to `boots`, which sends Shopify `aa-8-3`, the
    # node taxonomy.py labels "Boots, NOT Shoes". A loafer is not a boot, so the filter excluded
    # every correct answer. Measured live against Catalog:
    #   "Loro Piana suede loafers" typed=aa-8-3 ->  0/12 loafers, 12/12 ankle boots
    #   "Loro Piana suede loafers" untyped      -> 12/12 loafers
    # taxonomy.py leaves `loafers` unmapped on purpose (the Shoes node has no Oxfords/Derbies
    # child), so pointing here at a `loafers` cell would send no filter anyway — dropping the
    # entry is the same outcome said honestly.
    # "shoe" IS DELIBERATELY UNMAPPED. It used to resolve to `boots` ("the graph's boots cell
    # covers boots_dress_shoes"), which is defensible for a FEED need — the need generator says
    # boots when it means boots. It is wrong for a user, and prod showed it three times in a row:
    # "Find me some Kobe shoes", "Can you find me some Nike shoes" and "Find me some on shoes" all
    # inferred `boots`, which sends Shopify the taxonomy node `aa-8-3` — the one taxonomy.py
    # labels "Boots, NOT Shoes. Shoes (aa-8) re-admits the sneakers this filter exists to
    # exclude." Shopify did exactly as told and returned hiking boots, and Eura had to open three
    # consecutive turns by disowning her own results.
    #
    # Unmapped, the query does the work, which is what a person naming a shoe wants. Measured:
    #   "mens kobe shoes" typed=aa-8-3 -> THE BLACK MAMBA, Bozeman Low Leather, Merrell Moab 3
    #   "mens kobe shoes" untyped      -> Kobe 11 Protro Mamba Day, Kobe I Protro, Kobe AF1
    # `sneaker`/`trainer` keep their mapping: those words name a silhouette, so the filter helps.
    # `boot`/`chelsea`/`derby` keep theirs for the same reason.
    "sneaker": "sneakers",
    "trainer": "sneakers",
    "sweater": "knitwear",
    "knit": "knitwear",
    "cardigan": "knitwear",
    # Board id 5 P4 — same class as the outerwear block above. `_GARMENT_FAMILY` already reads
    # both as sweaters for dedup; the category map never learned them.
    "turtleneck": "knitwear",
    "mockneck": "knitwear",
    "sweatshirt": "sweatshirts",
    # A HOODIE IS NOT A SWEATSHIRT TO SHOPIFY, and that is a retrieval fact, not a taste opinion.
    # This said `sweatshirts`, which sends taxonomy node aa-1-13-14 — a SIBLING of Hoodies
    # (aa-1-13-13), not a parent — so the filter excluded every hoodie in the catalogue and the
    # product was never retrieved at all. No downstream acceptance check can recover an item the
    # search never asked for. Measured live against Catalog:
    #   "Aime Leon Dore hoodie" typed=aa-1-13-14 ->  0/12 titles contain "hoodie"
    #   "Aime Leon Dore hoodie" typed=aa-1-13-13 -> 12/12
    #   raw SerpAPI, no filter                   -> 15/15 (ALD hoodies exist, abundantly)
    # taxonomy.py already carries `hoodies` and guard.py already carries its compat set; this map
    # entry was the only missing link. test_shop_taxonomy_folds.py now audits the whole map for
    # this class of miss.
    "hoodie": "hoodies",
    "crewneck": "sweatshirts",
    "shirt": "shirts",
    "overshirt": "shirts",
    # SAME CLASS AS `hoodie` ABOVE — Polos (aa-1-13-6) is a SIBLING of Shirts (aa-1-13-7), so
    # folding here sent a node that excludes every polo. Measured live against Catalog:
    #   "Todd Snyder pique polo" typed=aa-1-13-7 ->  0/10 titles contain "polo"
    #   "Todd Snyder pique polo" typed=aa-1-13-6 -> 10/10
    "polo": "polos",
    "henley": "shirts",
    "tee": "tees",
    "t-shirt": "tees",
    "tshirt": "tees",
    "jeans": "denim",
    "trousers": "trousers",
    "slacks": "trousers",  # board id 5 P1 — added with the noun, so slacks never search categoryless
    "pant": "trousers",
    "chinos": "chinos",
    # THE SINGULAR IS THE LIVE KEY, and this is the bug the whole commit is named for. `chino`
    # joined GARMENT_NOUNS in board R4 P1, which means `_norm` now folds chinos -> chino — so
    # every "find me some chinos" resolved to a noun this map had no entry for, inferred '',
    # sent no taxonomy filter, skipped Catalog tier 2 and went to SerpAPI. Measured: chinos took
    # `reason=no_catalog_brand need=None` at 2518ms while "navy blazer" took
    # `engine=catalog tier=2 need='outerwear'` at 725ms. Fixed here rather than in `_norm`,
    # which is shared with the intent classifier, `_clean_shop_query` and `_dedup`.
    "chino": "chinos",
    "shorts": "shorts",
    # `dress` and `skirt` are deliberately STILL ABSENT, against the first draft of this commit.
    # garment_vocab.py already ruled on it: mapping `dress -> dresses` "steers a MEN'S dress-shirt
    # query into the dresses cell". `_GARMENT_MODIFIERS` covers the compounds that have a later
    # head noun (dress shirt -> shirt, dress boots -> boot), but not the ones whose head is not in
    # the vocabulary at all — "dress socks" falls back to the modifier and would land a men's sock
    # query in the women's-dress taxonomy node (aa-1-4). The women's lane needs its own pass, not
    # a two-line add here.
    "suit": "suits",
    "belt": "accessories",
    "watch": "accessories",
    "bag": "accessories",
    "scarf": "accessories",
    "hat": "accessories",
    "cap": "accessories",
    "beanie": "accessories",
}

# Cached set of spec-category cells we can confidently steer on (computed once).
_steerable_cells_cache: set[str] | None = None


def _named_shop_brands(query: str) -> list[str]:
    """Brands the user NAMED that we can query first-party, as graph slugs.

    Board id 8 P5. Only brands carrying a Shopify shop GID come back, because the whole point is
    to reach that merchant's own shop instead of the open web — a graph brand without a GID is not
    routable and steering to it would only narrow a SerpAPI query for no gain. A brand we have
    never heard of (SKIMS, today) yields nothing and the query goes open-web, which is measurably
    fine: it returns real SKIMS product.

    Best-effort by construction. Any failure returns [] and the search behaves exactly as it did
    before this function existed.
    """
    try:
        from services.fashion.brand_graph import get_brand_graph
        from services.mart.retrieval.router import FIELD_SELLER_CLASS, FIELD_SHOP_GID, SELLER_CLASS_EXCLUDED

        graph = get_brand_graph()
        named: list[str] = []
        for record in graph.detect_brands_in_text(query or "", max_brands=2):
            if not str(record.get(FIELD_SHOP_GID) or "").strip():
                continue
            if str(record.get(FIELD_SELLER_CLASS) or "").strip().lower() == SELLER_CLASS_EXCLUDED:
                continue
            slug = str(record.get("brand") or "").strip()
            if slug:
                named.append(slug)
        return named
    except Exception as e:  # pragma: no cover - defensive
        logger.debug("named-brand steer unavailable: %s", e)
        return []


def infer_spec_category(query: str) -> str:
    """Infer a spec-category cell from a shop query via the garment HEAD noun, or ''
    when the noun is ambiguous/unknown. '' leaves the caller's category unset -> the
    gate stays in open-web mode (today's behavior, no regression)."""
    return _NOUN_TO_CATEGORY.get(first_garment_noun(query or ""), "")


def _steerable_cells() -> set[str]:
    """Spec-category cells whose graph category has >= MIN_STEER_BRANDS brands listing
    it in best_categories — i.e. where the gate returns a usable allowlist instead of a
    1-brand near-empty steer. Steering a thin cell is WORSE than open-web on the voice
    path, where the engine's empty/thin requery fallback is OFF (allow_requery=False).
    Computed once from the graph (read-only; brand-graph content untouched)."""
    global _steerable_cells_cache
    if _steerable_cells_cache is not None:
        return _steerable_cells_cache
    cells: set[str] = set()
    try:
        from services.fashion.brand_graph import get_brand_graph
        from services.fashion.brand_graph_schema import canonical_categories
        from services.mart.harness.brand_gate import _CATEGORY_TO_GRAPH

        counts: dict[str, int] = {}
        for rec in get_brand_graph().brands.values():
            for gcat in canonical_categories(rec.get("best_categories")):
                counts[gcat] = counts.get(gcat, 0) + 1
        cells = {cell for cell, gcat in _CATEGORY_TO_GRAPH.items() if counts.get(gcat, 0) >= MIN_STEER_BRANDS}
    except Exception:
        cells = set()  # graph unavailable -> steer nothing (safe: today's open-web behavior)
    _steerable_cells_cache = cells
    return cells


# --- Fix D (board #25): drop products that hit a user's stated dislikes ----------
def _cfg_c3() -> Any:
    """Read the C3 flag at CALL TIME, not at import.

    Every other flag in this module is read through the module-level `_cfg` import, and that is
    fine for flags whose default is `on`. This one defaults OFF and a test has to be able to
    flip it, which an import-time binding does not allow.
    """
    import utils.config as _c

    return _c


def _drop_contradicting_silhouettes(products: list[Any], query: str) -> list[Any]:
    """C3 — drop products whose own TITLE argues against the silhouette he asked for.

    A NAMED FUNCTION rather than three lines inline, so a test can call the thing production
    calls. An inline filter is testable only by a test that re-implements it, and a test that
    re-implements the code it is checking is the green-predicate-over-an-unreachable-branch
    shape this round has now paid for three times.

    GUARDED SO IT NEVER EMPTIES, the same convention `_drop_age` carries: an empty result is a
    dead end and a slightly-wrong pick is a conversation. If every product contradicts him, the
    honest move is to show them and let her say so.

    Inert with the flag off, and inert on an utterance with no silhouette language -- which is
    most of them, so retrieval is unchanged unless he actually asked for a shape.
    """
    if not _cfg_c3().EURA_C3_SILHOUETTE_FILTER:
        return products
    try:
        from services.mart.garment_vocab import contradicts_silhouette

        kept = [p for p in products if not contradicts_silhouette(getattr(p, "title", "") or "", query)]
        if not kept:
            if products:
                logger.info("[C3] silhouette_drop would empty the result — kept all %d", len(products))
            return products
        if len(kept) < len(products):
            logger.info("[C3] silhouette_drop kept=%d of %d query=%r", len(kept), len(products), query)
        return kept
    except Exception:  # noqa: BLE001 -- a filter must never cost the search
        return products


def _matches_dislike(title: str, dislikes: list[str]) -> bool:
    """True if any disliked attribute/item appears as a whole token-run in the title.
    Normalizes _/-/space like the taste extractor (anchor.py); whole-token matching
    (not raw substring) keeps it conservative — 'tan' won't nuke 'mountain'."""
    padded = " " + re.sub(r"[\s_-]+", " ", title.lower()).strip() + " "
    for d in dislikes:
        dn = re.sub(r"[\s_-]+", " ", str(d).lower()).strip()
        if dn and f" {dn} " in padded:
            return True
    return False


# --- Fix A (board #25): hard budget cap, no backfill -----------------------------
def _within_budget(p: Any, budget_max: float) -> bool:
    """Drop over-budget items with NO backfill (unlike the engine's min-3 floor). An
    unparseable price (price_amount is None) is KEPT — we don't fail a pick on a missing
    price (matches the grader's convention). Assumes the spec currency (USD default)."""
    amt = getattr(p, "price_amount", None)
    return amt is None or amt <= budget_max


# --- Problem 8 R2, FIX 1: age/kids hard-drop (guarded) ---------------------------
# R4 Pass A (8a): the rule itself moved to `services.mart.audience` so the MART FEED
# (harness/engine.py) enforces the SAME definition — it previously had no age dimension at all,
# which is how a Pre-School boot reached an adult feed. The names below are re-exported so
# existing call sites and tests (`rec._AGE_RE`, `rec._drop_age`) resolve unchanged.
_AGE_RE = AGE_RE
_drop_age = drop_age_items


# --- Fix B (board #25): demote brands not in the curated graph --------------------
def _in_brand_graph(p: Any) -> bool:
    """True if the title matches a curated graph brand (same detection _resolve_brand
    uses). Backs the membership partition — not a filter."""
    title = (getattr(p, "title", "") or "").strip()
    if not title:
        return False
    try:
        from services.fashion.brand_graph import get_brand_graph

        return bool(get_brand_graph().detect_brands_in_text(title, max_brands=1))
    except Exception:
        return False


# The one apparel colour with two accepted spellings. Everything else in COLOR_WORDS is spelled
# one way, so a general synonym table would be four entries of nothing.
_COLOUR_ALIASES: dict[str, tuple[str, ...]] = {"grey": ("grey", "gray"), "gray": ("grey", "gray")}


# --- constraint enforcement: what the user SAID, applied to what came back --------------------
#
# THE PROBLEM THIS SOLVES. The user's words are used to ROUTE the query and then discarded before
# the results are accepted. `_NOUN_TO_CATEGORY` folds the garment onto a coarse cell, `guard.py`
# accepts the whole family back, and nothing re-checks the specific thing that was asked for.
# Measured live, n=5 per query:
#
#   "Drake's lambswool crewneck"    0/4 lambswool, 0/4 crewnecks (cotton sweatshirts + quarter-zips)
#   "Todd Snyder cashmere cardigan" 1/4 cashmere,  0/4 cardigans (crewneck, v-neck, henley)
#   "red pants"                     3/5 red, and all five shipped
#
# THE RULE: **drop only when we have something better; always report.**
# A constraint at least one product satisfies DROPS the ones that don't. A constraint NOTHING
# satisfies keeps everything and records a miss — because a zero-match is at least as likely to be
# a detection failure (merchant titles routinely omit colour; `search_service` notes it often lives
# in `extensions` instead) as a real absence, and emptying the result on a detection failure is the
# worse error.
#
# WHY BRAND DROPS TO ZERO AND COLOUR DOES NOT — the asymmetry is deliberate, see
# `garment_vocab.constraint_modifiers` for the full reasoning. A brand is a binary fact checkable
# against three fields; a colour is a fuzzy match against an unreliable title.
#
# ORDER IS PINNED, NOT INCIDENTAL. Each stage runs on the survivors of the last, and each stage
# independently reverts to keep-everything when nothing matches — so an unpinned order makes the
# surviving set depend on evaluation sequence ("red wool pants" differs depending on whether colour
# or material runs first). Fixed order, most literal first: colour -> material/weight -> subtype.
# BODY SLOT RUNS FIRST (2026-08-26, board Goal 5: "out of category rows never reach her mouth").
# A tee returned for a jacket ask is not an under-specified pick, it is a different garment.
#
# THE GRANULARITY IS THE WHOLE DESIGN AND MY FIRST ATTEMPT GOT IT WRONG. Comparing
# `canonical_garment` keys directly looks obviously right and empties correct results: that key
# is a TYPE, not a family, so "red pants" keys `pant` and a perfectly good "Khaki Chino" keys
# `chino` and gets dropped. Same for a parka under a jacket ask. Caught by
# `test_a_colour_no_product_carries_can_never_empty_the_result`, which is exactly the guard that
# test exists to be.
#
# The slot is the level the user actually means. `slot_of` folds chino/jeans/trousers onto
# `bottom` and parka/blazer/overshirt onto `outer`, so the constraint separates a top from a
# bottom — which is the error the batch found — and stays silent about which kind of bottom.
#
# It reverts to keep-everything when nothing matches, exactly like the others, because a query
# whose own garment will not resolve ("something for the wedding") must not empty the result.
# `_SLOT_FALLBACK` is deliberately NOT treated as a constraint for the same reason: an unmapped
# garment on either side means "I don't know", not "these differ".
_CONSTRAINT_ORDER: tuple[str, ...] = ("slot", "colour", "materials", "subtype")


# Inflections a product title legitimately adds to a stated attribute: "stripe" -> "Striped",
# "wool" -> "Woollen", "knit" -> "Knitted". Bounded on purpose — see `_title_has`. A loose
# `[a-z]{0,3}` was tried and rejected: it re-admits "Tank" for tan and "Sandal" for sand.
_ATTR_SUFFIX = r"(?:s|es|d|ed|ing|en)?"


def _title_has(title: str, word: str) -> bool:
    """Whole-word, case-insensitive test with the colour aliases folded in.

    BOTH BOUNDARIES, and the trailing one is the load-bearing half. The rewrite that replaced
    `_colour_first` dropped it, which turned every attribute test into a PREFIX match:
    "Redwood Canvas Trouser" counted as red, "Blackberry Wool Coat" as black, "Greyhound Tee" as
    grey, "Creamsicle Tee" as cream. Colour and material are DROP constraints, so a false match
    keeps a contradicting product AND suppresses the miss report that would have let Eura mention
    it — both of the failures this change exists to prevent, reintroduced by a missing `\b`.

    A bounded suffix group is allowed because titles inflect ("Knitted", "Striped") and a bare
    boundary-to-boundary match would miss those. An explicit short list rather than a wildcard,
    for the reason above.
    """
    wanted = _COLOUR_ALIASES.get(word, (word,))
    # A DOUBLED FINAL CONSONANT is how English inflects a short word ("knit" -> "knitted",
    # "wool" -> "woollen"), so each alias contributes two alternatives. Enumerated rather than
    # wildcarded because the wildcard is what let "Redwood" through in the first place.
    alts = []
    for w in wanted:
        esc = re.escape(w)
        alts.append(re.escape(w + w[-1]) if w and w[-1].isalpha() else esc)
        alts.append(esc)
    pattern = "|".join(alts)
    return bool(re.search(rf"\b(?:{pattern}){_ATTR_SUFFIX}\b", title or "", re.IGNORECASE))


# Words that name a FAMILY rather than a subtype within one. Constraining on these adds no
# precision — every trouser title is a trouser — and it manufactures FALSE MISSES: "red pants"
# would report "no pants found" against a list of "Straight Trouser" titles, and the narrator
# would lead with a miss that never happened. A subtype constraint only earns its place when the
# word distinguishes one shelf item from another (cardigan vs crewneck, cargo vs pleated).
_GENERIC_HEADS: frozenset[str] = frozenset(
    {
        "pant",
        "pants",
        "trousers",
        "shirt",
        "shoe",
        "jacket",
        "coat",
        "sweater",
        "knit",
        "boot",
        "sneaker",
        "trainer",
        "tee",
        "t-shirt",
        "shorts",
        "suit",
        "dress",
        "skirt",
    }
)


def _lossy_subtype(query: str) -> str:
    """The garment word the CATEGORY fold dropped, or '' when the fold kept it.

    Distinct from `garment_vocab.subtype_token`, which measures the `canonical_garment` FAMILY fold
    (the dedup key). The fold that matters here is `_NOUN_TO_CATEGORY` -> the retrieval cell, and
    the two disagree: `canonical_garment("cashmere cardigan")` is `cardigan` (lossless), but the
    cell is `knitwear`, which `guard.py` lets every crewneck and henley back through.

    Returns '' when the cell is just the noun's plural (`hoodie` -> `hoodies`), because there the
    fold kept the word and the retrieval filter is already precise — constraining again would be
    noise. Returns '' for an unmapped noun for the same reason: no fold, nothing lost.
    """
    noun = first_garment_noun(query or "")
    if not noun or noun in _GENERIC_HEADS:
        return ""
    cell = _NOUN_TO_CATEGORY.get(noun, "")
    if not cell:
        return ""
    plural = noun if noun.endswith("s") else noun + "s"
    return "" if cell == plural else noun


# MEASUREMENTS THE USER SAID OUT LOUD. Prod 2026-08-31: "Can you find me shorts that are five
# inches in seam?" -> retrieval reduced the need to `shorts`, nothing checked an inseam, and she
# answered "Two Champion options worth looking at" with no hedge at all.
#
# The word-number map is REQUIRED, not a nicety: the utterance was "five inches in seam", because
# ASR spells numbers out and splits "inseam" in half.
_SPOKEN_NUMBERS: dict[str, float] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "eighteen": 18,
    "twenty": 20,
}

# Canonical dimension <- the spellings people actually say. "in seam" is the ASR split of
# "inseam" and is the exact form the prod turn arrived in.
_DIMENSIONS: dict[str, str] = {
    "inseam": "inseam",
    "in seam": "inseam",
    "seam": "inseam",
    "sleeve": "sleeve",
    "sleeves": "sleeve",
    "rise": "rise",
    "waist": "waist",
    "chest": "chest",
    "length": "length",
}

_NUM = r"(?:\d+(?:\.\d+)?|" + "|".join(_SPOKEN_NUMBERS) + r")"
_UNIT = r"(?:\s*(?:inch(?:es)?|in\b|\"|''|cm))?"
_DIM = "|".join(sorted(_DIMENSIONS, key=len, reverse=True))
# Both orders, because both are said: "five inches in seam" and "inseam of 5"."
_MEASUREMENT_RES: tuple[re.Pattern[str], ...] = (
    re.compile(rf"({_NUM}){_UNIT}\s*(?:-|\s)?\s*({_DIM})\b", re.I),
    re.compile(rf"({_DIM})\s*(?:of|is|:)?\s*({_NUM}){_UNIT}", re.I),
)


def _as_number(token: str) -> float | None:
    token = token.strip().lower()
    if token in _SPOKEN_NUMBERS:
        return _SPOKEN_NUMBERS[token]
    try:
        return float(token)
    except ValueError:
        return None


def _query_measurements(query: str) -> dict[str, float]:
    """{"inseam": 5.0} from "shorts that are five inches in seam". {} when none was stated."""
    text = (query or "").lower()
    out: dict[str, float] = {}
    for i, pattern in enumerate(_MEASUREMENT_RES):
        for m in pattern.finditer(text):
            raw_num, raw_dim = (m.group(1), m.group(2)) if i == 0 else (m.group(2), m.group(1))
            value = _as_number(raw_num)
            dim = _DIMENSIONS.get(raw_dim.strip().lower())
            if value is not None and dim and dim not in out:
                out[dim] = value
    return out


def _title_states_measurement(title: str, dim: str, value: float) -> bool | None:
    """Does this title state `dim`? True/False when it does, None when it says nothing.

    "Unverifiable by construction" is only about 80% true — short titles routinely carry it
    ("Baggies 5\"", "7-Inch Chino Short"), and exploiting that is the difference between ranking
    a verified match first and shrugging at the whole class.
    """
    found = _query_measurements(title or "")
    if dim not in found:
        # A bare inches number next to nothing ("Chino Short 7\"") still states the dimension the
        # user asked about when only one dimension is in play.
        bare = re.search(r"(\d+(?:\.\d+)?)\s*(?:\"|''|-?\s*inch(?:es)?|in\b)", title or "", re.I)
        if not bare:
            return None
        return abs(float(bare.group(1)) - value) < 0.51
    return abs(found[dim] - value) < 0.51


def _query_constraints(query: str) -> dict[str, Any]:
    """What the user said that a product can CONTRADICT, read off the raw query.

    Only attributes a product either has or does not. Silhouette words (chunky, oversized, boxy)
    are deliberately absent — reference_card measured that requiring them drops real
    recommendations entirely, because no product title contains the word "chunky".
    """
    from services.mart.garment_vocab import MATERIAL_MODIFIERS, WEIGHT_MODIFIERS

    words = [w.lower() for w in re.findall(r"[a-z][a-z\-]*", (query or "").lower())]
    from services.mart.reference_card import _SLOT_FALLBACK, slot_of

    _slot = slot_of(query or "")
    return {
        # Where on the body she was asked for. '' when the garment does not resolve, which
        # `_apply_constraints` reads as "no constraint" rather than as "match nothing".
        "slot": "" if _slot == _SLOT_FALLBACK else _slot,
        "colour": detected_color(query or ""),
        "materials": [w for w in words if w in MATERIAL_MODIFIERS or w in WEIGHT_MODIFIERS],
        "subtype": _lossy_subtype(query),
    }


def _apply_constraints(products: list[Any], cons: dict[str, Any]) -> tuple[list[Any], dict[str, Any]]:
    """Enforce `cons` against `products`. Returns (kept, misses).

    `misses` names each constraint NOTHING satisfied, so the narrator can lead with it instead of
    apologising after the picks. An empty `misses` means every stated constraint was met by at
    least one surviving product.
    """
    misses: dict[str, Any] = {}
    kept = list(products)

    for key in _CONSTRAINT_ORDER:
        wanted = cons.get(key)
        if not wanted:
            continue
        if key == "slot":
            # NOT a title substring test — `slot_of` runs the title through `canonical_garment`
            # and then the body map, so "Field Parka" and "chore jacket" both answer `outer`.
            # A title that resolves to the fallback is UNKNOWN, not different, and is kept.
            from services.mart.reference_card import _SLOT_FALLBACK, slot_of

            matched = [p for p in kept if slot_of(getattr(p, "title", "") or "") in (wanted, _SLOT_FALLBACK)]
        else:
            words = wanted if isinstance(wanted, list) else [wanted]
            matched = [p for p in kept if all(_title_has(getattr(p, "title", "") or "", w) for w in words)]
        if not matched:
            # Nothing satisfies it. Keep the list intact and SAY SO rather than emptying the
            # result on what may well be a title-detection failure.
            misses[key] = wanted
            logger.info("[SHOP] constraint_miss %s=%r kept=%d", key, wanted, len(kept))
            continue
        if key == "subtype":
            # NEVER A DROP, by product decision: a near-miss (an ALD quarter-zip for a hoodie ask)
            # is still worth showing as long as it is LABELLED. Stable-partition so real hits lead
            # and the near-misses sit behind them.
            rest = [p for p in kept if p not in matched]
            kept = matched + rest
            continue
        if len(matched) < len(kept):
            logger.info("[SHOP] constraint_drop %s=%r kept=%d of %d", key, wanted, len(matched), len(kept))
        kept = matched

    return kept, misses


_GRAPH_SELLER_HOSTS: set[str] | None = None


def _graph_seller_hosts() -> set[str]:
    """Every brand's own storefront host, from `brand_graph.jsonl`'s `url` field (152 of 156 rows).

    Memoized like `_steerable_cells`. Read-only: the curated data is never written from here.
    """
    global _GRAPH_SELLER_HOSTS
    if _GRAPH_SELLER_HOSTS is None:
        hosts: set[str] = set()
        try:
            from services.fashion.brand_graph import get_brand_graph
            from services.mart.harness.domains import domain_of

            for record in get_brand_graph().brands.values():
                host = domain_of(str(record.get("url") or ""))
                if host:
                    hosts.add(host)
        except Exception:  # pragma: no cover - defensive
            logger.debug("merchant_trust: brand graph unavailable", exc_info=True)
        _GRAPH_SELLER_HOSTS = hosts
    return _GRAPH_SELLER_HOSTS


def _is_known_merchant(p: Any) -> bool:
    """Has anyone heard of this seller?

    THREE SOURCES, OR'D. `classify_source` returning anything but `unclassified` means some tier
    already recognises the merchant ("known" and "good" are different questions — `_retailer_rank`
    answers the second). The brand-graph host index covers brand-direct stores. And a seller host
    that matches the row's own resolved brand is a brand-direct store BY CONSTRUCTION, which is
    what rescues an off-graph maker like Hanks Belts without anyone authoring a row for it.
    """
    from services.mart.harness.domains import classify_source, domain_of

    source = getattr(p, "source", "") or ""
    seller = domain_of(getattr(p, "seller_domain", "") or "")
    if classify_source(source, getattr(p, "product_url", "") or "", "", "") != "unclassified":
        return True
    if seller and seller in _graph_seller_hosts():
        return True

    # THE BRAND-DIRECT RESCUE. When the seller IS the row's own brand, this is a brand-direct
    # store by construction, off-graph or not — Dixxon Flannel Co., King Ranch Saddle Shop. The
    # locale suffix has to come off first or "Original Penguin US" fails to match its own store,
    # which is how the first run of this instrument reported a brand's own shop as unknown.
    def _slug(text: str) -> str:
        norm = (text or "").strip().lower()
        for suffix in (" us", " usa", " uk", " eu", " official", " store", " online store", " co", " co."):
            if norm.endswith(suffix):
                norm = norm[: -len(suffix)].strip()
        return re.sub(r"[^a-z0-9]", "", norm)

    brand_slug = _slug(getattr(p, "brand", "") or "")
    if not brand_slug:
        return False
    if seller and brand_slug in _slug(seller):
        return True
    # SerpAPI rows have a useless seller_domain, so the display NAME is the only seller signal.
    return brand_slug == _slug(source)


def _log_merchant_trust(products: list[Any], query: str) -> None:
    """COUNT ONLY. No ranking, no drop, no flag — see the note below.

    `domains.py:594` records that an allowlist of this shape was tried and REJECTED, because "not
    first-party and not a known retailer and not on the graph" is the definition of every good
    off-graph brand-direct store. That objection is still live, and there is a second one measured
    nowhere: ~150 allowlisted domains against an ungated ~2M-merchant tier-2 lane may well mean
    most cards on most queries read `unknown`, at which point a demotion is unknown-vs-unknown and
    any floor fires every time — a no-op with a log line attached.

    So the instrument ships and the mechanism does not. Read `merchant_trust` over a real shop
    corpus, then decide whether the rank tier earns its complexity. Instrument before optimizing.
    """
    if not products:
        return
    known = sum(1 for p in products if _is_known_merchant(p))
    logger.info(
        "[SHOP] merchant_trust query=%r known=%d unknown=%d of=%d",
        query,
        known,
        len(products) - known,
        len(products),
    )


def _apply_measurements(products: list[Any], wanted: dict[str, float]) -> tuple[list[Any], dict[str, float]]:
    """Rank by stated measurement; report what could not be verified. Returns (ranked, unverified).

    THREE STATES PER PRODUCT, and the middle one is why this is not just a filter:
      verified match     -> keep, rank first
      verified mismatch  -> drop, but ONLY if a verified match exists (the "drop only when we have
                            something better" rule) — otherwise a 7" short is still the closest
                            thing to a 5" ask that anyone is selling
      unknown            -> keep, ranked behind matches, order otherwise untouched

    `unverified` is deliberately NOT folded into `misses`. `misses["colour"]` means *nothing is
    red*; this means *I cannot tell from the listing*. Two different sentences, so two different
    report keys — see the narration block in chat_handlers.
    """
    unverified: dict[str, float] = {}
    ranked = list(products)
    for dim, value in (wanted or {}).items():
        states = [(p, _title_states_measurement(getattr(p, "title", "") or "", dim, value)) for p in ranked]
        matches = [p for p, v in states if v is True]
        unknown = [p for p, v in states if v is None]
        mismatches = [p for p, v in states if v is False]
        if not matches:
            # Nothing states it. Change nothing and record that we could not confirm it.
            unverified[dim] = value
            logger.info("[SHOP] measurement_unverified %s=%s of %d", dim, value, len(ranked))
            continue
        ranked = matches + unknown if mismatches else matches + unknown + mismatches
        logger.info(
            "[SHOP] measurement %s=%s verified=%d unknown=%d dropped=%d",
            dim,
            value,
            len(matches),
            len(unknown),
            len(mismatches),
        )
    return ranked, unverified


# --- brand fidelity: did we actually reach the brand they NAMED? ------------------------------
#
# `_named_shop_brands` above answers a different question — "can we query this brand first-party"
# — so it only returns graph brands carrying a Shopify shop GID. That makes it useless as a
# VERIFICATION list: Kapital and BODE are in neither the graph nor the GID set, and both are
# brands a user really names.
#
# THE FALLBACK IS GATED ON BRAND POSITION, NOT ON PROPER-NOUN-NESS. An earlier draft took "any
# capitalised span that isn't a garment/colour/material word", which fires on "a hoodie for
# Coachella", "something for Thanksgiving" and "a jacket like Ronnie wears" — and under the
# zero-cards rule below, each of those would kill a working commerce turn with a confident "I
# can't reach that brand". That is the worst failure available here, so a span only counts when it
# sits where a brand actually sits.
_BRAND_POSITION_RES: tuple[re.Pattern[str], ...] = (
    # "Drake's lambswool crewneck" — a possessive immediately before the rest of the ask.
    re.compile(r"\b([A-Z][\w&.\u00c0-\u024f]*(?:\s+[A-Z][\w&.\u00c0-\u024f]*){0,2})['\u2019]s\b"),
    # "a jacket from Our Legacy", "trousers by Drake's"
    re.compile(r"\b(?:from|by)\s+([A-Z][\w&.\u00c0-\u024f]*(?:\s+[A-Z][\w&.\u00c0-\u024f]*){0,2})"),
)


# Capitalised words that are never a brand. Measured against a 41-utterance corpus of realistic
# shop asks that name no brand: without this the detector fired on 15% of them, and under the
# zero-cards rule each hit converts a working commerce turn into "I can't reach that brand" for a
# brand nobody named.
#
# Two classes, and both are English facts rather than fashion ones:
#   * "I" is capitalised in English, so "I need a belt" resolved to the brand `I` — and that string
#     is spoken back verbatim: "I can't get you I right now."
#   * A DEMONYM in front of a garment describes a style, not a maker. "some Japanese denim" and
#     "a French workwear jacket" are the two that surfaced; the rest are here so the next one does
#     not have to be found in prod.
_NOT_A_BRAND: frozenset[str] = frozenset(
    {
        "i",
        "japanese",
        "french",
        "italian",
        "british",
        "english",
        "american",
        "scandinavian",
        "swedish",
        "danish",
        "norwegian",
        "german",
        "spanish",
        "portuguese",
        "korean",
        "chinese",
        "swiss",
        "belgian",
        "dutch",
        "irish",
        "scottish",
        "canadian",
        "australian",
        "peruvian",
        "turkish",
        "mongolian",
        "egyptian",
        "vintage",
        "classic",
        "modern",
        "casual",
        "formal",
        "smart",
        # Sentence furniture. These matter because ASR does not capitalise consistently: on a
        # TITLE-CASED transcript every one of them is capitalised, and without them the span scan
        # read "Find Me A Kapital Bandana Denim" as a brand called "Find Me A Kapital Bandana" —
        # which is then spoken back to the user verbatim.
        "find",
        "me",
        "a",
        "an",
        "the",
        "some",
        "need",
        "want",
        "get",
        "got",
        "show",
        "pull",
        "looking",
        "look",
        "for",
        "my",
        "you",
        "can",
        "could",
        "would",
        "please",
        "help",
        "recommend",
        "buy",
        "new",
    }
)

# How many tokens a brand name may span. Three covers "Anderson & Sheppard" and "Aimé Leon Dore";
# past that the scan is reading a sentence, not a name.
_MAX_BRAND_SPAN_TOKENS = 3


def _casing_carries_no_signal(query: str) -> bool:
    """True when the query's capitalisation says nothing about which word is a brand.

    ASR output is not reliably sentence-cased. On an ALL-CAPS or TITLE-CASED transcript every word
    looks like a proper noun, so the position scan — whose whole premise is that capitalisation
    marks a name — has no signal left to read and will confidently invent one. The graph lookup is
    case-insensitive and still runs; only the heuristic fallback is suppressed, which fails toward
    showing products rather than toward a wrong "I can't reach that brand".
    """
    alpha = [t for t in re.findall(r"[A-Za-z][A-Za-z'\u2019-]*", query or "") if len(t) > 1]
    if len(alpha) < 3:
        return False
    return all(t[:1].isupper() for t in alpha)


def _fold(text: str) -> str:
    """Accent- and case-folded, for brand comparison.

    Load-bearing: the graph and the merchant both write "Aime Leon Dore", the retailer writes
    "Aimé Leon Dore", and an unfolded comparison silently calls a genuine match a miss.
    """
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


def _named_query_brands(query: str) -> list[str]:
    """Brand terms the user NAMED, for verifying what came back. [] when they named none.

    Graph first (any brand, GID or not — canonical name plus the aliases the graph carries), then
    the position-gated fallback so an off-graph brand still verifies. `[]` means no brand was
    named, which disables verification entirely — never a zero-card turn.
    """
    terms: list[str] = []
    try:
        from services.fashion.brand_graph import get_brand_graph

        graph = get_brand_graph()
        for record in graph.detect_brands_in_text(query or "", max_brands=2):
            for field in ("full_name", "brand"):
                val = str(record.get(field) or "").strip()
                if val:
                    terms.append(val.replace("_", " "))
    except Exception as e:  # pragma: no cover - defensive
        logger.debug("brand verification: graph unavailable: %s", e)

    if terms:
        return list(dict.fromkeys(terms))

    from services.mart.garment_vocab import COLOR_WORDS, GARMENT_NOUNS, MATERIAL_MODIFIERS

    if _casing_carries_no_signal(query):
        return []

    stop = set(GARMENT_NOUNS) | set(COLOR_WORDS) | set(MATERIAL_MODIFIERS) | _NOT_A_BRAND
    for pattern in _BRAND_POSITION_RES:
        for m in pattern.finditer(query or ""):
            span = m.group(1).strip()
            if span and len(span) > 1 and not all(w.lower() in stop for w in span.split()):
                terms.append(span)
    if terms:
        return list(dict.fromkeys(terms))

    # LAST POSITION: a capitalised span that LEADS the ask ("Kapital bandana denim", "Bode
    # patchwork shirt"). Only accepted when a garment noun or a material word follows within three
    # tokens — that is what keeps the occasion cases out, because there the capitalised span
    # TRAILS the garment and is followed by nothing ("a hoodie for Coachella", "something for
    # Thanksgiving") or by a verb ("a jacket like Ronnie wears").
    tokens = re.findall(r"[\w&.'\u2019\u00c0-\u024f\-]+", query or "")

    def _is_garment_tok(t: str) -> bool:
        return t in GARMENT_NOUNS or (t.endswith("s") and t[:-1] in GARMENT_NOUNS)

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        # A single character is never a brand — and "I" is the one that matters, since English
        # capitalises it and it sits in front of half of all shop utterances.
        if len(tok) < 2 or tok.lower() in stop or not tok[:1].isupper():
            i += 1
            continue
        # THE WHOLE NAME, NOT ITS LAST WORD. Greedily extend over adjacent capitalised tokens and
        # `&` joiners. Taking a single token made "Anderson & Sheppard chore coat" resolve to
        # `Sheppard` — which is both a worse matcher and, since this string is spoken back verbatim
        # in the unreachable line, Eura telling the user she cannot get them "Sheppard". A wrong
        # brand name said out loud is worse than the miss it is reporting.
        j = i
        span = [tok]
        while (
            j + 1 < len(tokens)
            and len(span) < _MAX_BRAND_SPAN_TOKENS
            and (tokens[j + 1] == "&" or tokens[j + 1][:1].isupper())
        ):
            nxt = tokens[j + 1]
            if nxt.lower() in stop or _is_garment_tok(nxt.lower()):
                break
            # A bare "&" only extends the span when a capitalised token follows it.
            if nxt == "&" and not (j + 2 < len(tokens) and tokens[j + 2][:1].isupper()):
                break
            span.append(nxt)
            j += 1
        following = [t.lower() for t in tokens[j + 1 : j + 4]]
        if any(_is_garment_tok(t) or t in MATERIAL_MODIFIERS for t in following):
            terms.append(" ".join(span))
            break
        i = j + 1
    return list(dict.fromkeys(terms))


def _brand_match(p: Any, terms: list[str]) -> bool:
    """True when `p` can be attributed to one of `terms`.

    Checks `brand` + `source` + `title`, NOT the title alone. Load-bearing and measured: the
    genuine ALD product "Crest Quarter Zip Pullover" carries no brand in its title at all
    (`detect_brands_in_text` returns [] for it) and would be dropped by a title-only test, while
    its `brand`/`source` both read "Aimé Leon Dore".
    """
    haystack = _fold(" ".join(str(getattr(p, f, "") or "") for f in ("brand", "source", "title")))
    # WORD-BOUNDED, not a substring test. `in` accepted "Bodega" for a Bode ask, "Kithara" for
    # Kith and "Amiri" for Ami — all three real, different labels. A false ACCEPT here is the quiet
    # failure: it keeps a wrong-brand product AND suppresses the unreachable verdict that would
    # have told the user the truth.
    return any(re.search(rf"\b{re.escape(_fold(t))}\b", haystack) for t in terms if t)


def _partition_by_graph(products: list[Any]) -> list[Any]:
    """Stable binary partition: curated graph brands first, everything else after,
    search order preserved WITHIN each group. Not weighted scoring (the gate already
    taste-ranks steered brands) — a backstop that demotes off-graph junk on open-web /
    thin-coverage results. Drops nothing."""
    tagged = [(p, _in_brand_graph(p)) for p in products]
    return [p for p, ok in tagged if ok] + [p for p, ok in tagged if not ok]


# --- R4 P5: demote low-credibility sources -----------------------------------------
def _demote_low_credibility(products: list[Any]) -> list[Any]:
    """Stable binary partition: recognized-source products first, `LOW_CREDIBILITY_SOURCES`
    after, original order preserved WITHIN each group. A demote, never a drop (a lone
    low-credibility result is still shown), so this can never empty the list. Runs LAST in the
    reorder chain — after the taste reorder — so a low-credibility product can never be
    re-lifted above a recognized one on taste score."""
    tagged = [(p, _is_low_credibility(getattr(p, "source", "") or "")) for p in products]
    return [p for p, low in tagged if not low] + [p for p, low in tagged if low]


# --- Commerce R2 P1: open-web-primary shop path ----------------------------------
# The steered query appends a brand OR-list ("BrandA" OR "BrandB" ...), and Google Shopping
# ranks hard on that disjunction — drowning the user's style terms. When EURA_SHOP_OPENWEB_
# PRIMARY is on, fire the style query open-web (no OR-list) so the adjectives lead the
# ranking. The results are SOFT-RANKED by the shared post-processing (vouched/graph brands
# first), not hard-filtered to the allowlist — a hard drop discarded every good on-style
# result on mainstream queries (mass-market open-web brands vs a 6-brand taste allowlist).
# Fall back to the steered query only when the open web comes back essentially empty.
def _openweb_config(num: int, *, fit_query_hint: bool = True) -> Any:
    """The ship config MINUS the brand gate, PLUS a wider fetch. brand_gate off ->
    _build_query returns the query untouched (no brand OR-list to dilute the style terms),
    while gender construction, knowledge-layer fit rules and the post-fetch constraint
    filter still run. brands is None, so the engine's internal vouched-thin requery can't
    fire — exactly one SerpAPI call."""
    from services.mart.harness.engine import EngineConfig

    return EngineConfig(
        name="shop_openweb",
        max_results=num,
        constraint_filter=True,
        knowledge_rules=True,
        budget_substitution=True,
        fit_query_hint=fit_query_hint,
        # CONSTRAIN AT THE SOURCE. `_within_budget` drops an over-budget pick with no backfill, so
        # an uncapped search spends itself on product the user cannot be shown and the ask comes
        # back thin. Both engines take the ceiling (SerpAPI `max_price`, Catalog `price.max`); the
        # post-fetch filter stays as the backstop for a source that ignores it.
        budget_cap=True,
    )


def _ship_config(*, fit_query_hint: bool = True) -> Any:
    """`_SHIP_CONFIG` plus the source-level budget cap, and minus the fit hint on a named-brand
    query (see EngineConfig). Wrapped rather than flipped on the registered config: that name is a
    frozen A/B arm and the recorded baselines must not move."""
    from dataclasses import replace

    from services.mart.harness.engine import resolve_config

    return replace(resolve_config(_SHIP_CONFIG), fit_query_hint=fit_query_hint, budget_cap=True)


def _allowlist(spec: Any) -> list[str] | None:
    """The brand slugs the steered path would enforce for this spec (the same select_brands
    output), or None for open/thin categories with no graph coverage. Pure graph lookup —
    no network call."""
    from services.mart.harness.brand_gate import plan_brand_gate_query

    try:
        _, brands, _ = plan_brand_gate_query(spec)
    except Exception:
        return None
    return brands


def _filter_to_allowlist(products: list[Any], allow: list[str]) -> list[Any]:
    """The subset of products whose brand — detected in the title by the curated graph — is
    in the allowlist. Used to COUNT how many vouched brands the open web surfaced (the
    coverage signal logged as `vouched=`), no longer to drop results. Uses detect_brands_in_
    text (word-boundary matching, the same detector _resolve_brand/_in_brand_graph use), NOT
    the engine's substring _brand_match, which false-matches short brand tokens (a 'gap' slug
    hitting 'Megapixel Camera Bag') on the broad open-web result set."""
    if not allow:
        return products
    allowset = {str(s).strip().lower() for s in allow}
    try:
        from services.fashion.brand_graph import get_brand_graph

        graph = get_brand_graph()
    except Exception:
        return products
    kept: list[Any] = []
    for p in products:
        title = (getattr(p, "title", "") or "").strip()
        hits = graph.detect_brands_in_text(title, max_brands=1) if title else []
        slug = str(hits[0].get("brand", "")).strip().lower() if hits else ""
        if slug and slug in allowset:
            kept.append(p)
    return kept


async def recommend_products(
    query: str,
    *,
    taste_identity: str = "",
    gender: str = "men",
    budget_max: float | None = None,
    currency: str = "USD",
    category: str = "",
    dislikes: list[str] | None = None,
    away_terms: list[str] | None = None,
    top_n: int = 5,
    resolve_links: bool = True,
    link_resolver: Any = None,
    report: dict[str, Any] | None = None,
    audience: str = "adult",
) -> list[dict[str, Any]]:
    """Find on-taste, in-budget, gender-correct products for a conversational ask.

    Builds a VOUCHED ProductSpec from the live user model and runs it through the
    locked shipping engine. Returns up to `top_n` normalized product dicts
    (title, brand, price, source, image_url, product_url). Vouched intent so the
    brand gate steers toward brands Eura vouches for (open intent would bypass it
    to raw results). `gender` defaults to "men" for the men-first launch — the
    live user model has no gender column yet.

    The engine's search call is synchronous (requests/SerpAPI); it's offloaded to
    a thread so the coaching event loop stays free — mirrors runner.run_spec.

    `report` (optional, filled IN PLACE) carries what the search could NOT satisfy, so the caller
    can tell Eura to lead with the miss instead of apologising after the picks:
    `{"misses": {...}, "brand_unreachable": <brand or None>}`. Optional and defaulted so every
    existing caller — feed, harness, sim, frozen fixtures — is byte-identical.

    `resolve_links` (board #133, default ON) repoints each surfaced item's URL from
    Google's intermediate page to the real retailer via the Immersive Product API,
    and swaps in a side-profile thumbnail for footwear. It is token-gated and
    graceful: items without a token (mock/test data) or on any failure keep the
    existing Google link, so it's a safe no-op offline. Pass `link_resolver` to
    inject a fake in tests.
    """
    from services.mart.harness.engine import run_spec_through_engine
    from services.mart.harness.specs import ProductSpec

    user_context: dict[str, Any] = {}
    if taste_identity:
        user_context["taste_identity"] = taste_identity
    # Canonicalize at the funnel too (defense in depth): any caller passing "male"/"female" is
    # mapped to the engine's "men"/"women" so the mens/womens SerpAPI prefix is never dropped.
    gender = normalize_gender(gender) or gender
    if gender in ("men", "women"):
        user_context["gender"] = gender

    constraints: dict[str, Any] = {}
    if budget_max:
        constraints["budget_max"] = budget_max
        constraints["currency"] = currency

    # Fix C (board #25): re-enable the brand gate, which is bypassed when category is
    # unset (the voice path never set it). Infer the cell from the query and adopt it
    # ONLY when the gate can steer (>= MIN_STEER_BRANDS graph brands); thin cells
    # (boots, suits) stay open-web rather than trade 5 off-taste picks for a 1-brand
    # near-empty steer. A category the caller passed explicitly is respected as-is.
    if not category:
        inferred = infer_spec_category(query)
        if inferred and inferred in _steerable_cells():
            category = inferred

    spec = ProductSpec(
        spec_id="conversational",
        query=query,
        intent="vouched",
        constraints=constraints,
        user_context=user_context,
        category=category,
    )

    # Open-web requery on a THIN gated result (board commerce P2/P6): when the brand
    # gate steers to graph brands and Google returns <3 of them, backfill off-graph
    # rather than narrate 1-2 picks (or none). EURA_SHOP_REQUERY_ENABLED is the on/off
    # gate (allow_requery); requery_below=3 is the threshold for HOW thin triggers it.
    # The 2nd SerpAPI call fires ONLY on a thin result, and the shop path is async by
    # default (EURA_SHOP_ASYNC, 25s background ceiling), so it never blocks the spoken
    # turn. The engine default (requery_below=1, allow_requery=True) is unchanged, so
    # feed/eval/frozen fixtures stay byte-identical.
    import utils.config as _cfg
    from utils.config import EURA_SHOP_REQUERY_ENABLED

    # CD board id 52: mix local_products into the CONVERSATIONAL shop pool, gated by the SEPARATE
    # SHOPIFY_SHOP_LOCAL_ENABLED flag (feed flips first, voice path second). SERP_LEADS is explicit —
    # local competes on merit with no positional advantage (consistent with the looks verdict), never
    # relying on the "conversational" spec_id having no trailing index. Local flows through the SAME
    # engine below (gender / budget / source-quality / taste-reorder + the lane gate / _card), so it
    # exits as a _card matching SerpAPI — no handler merge, no shape mismatch. OFF -> byte-identical.
    _search_fn = _get_search_fn()
    if getattr(_cfg, "SHOPIFY_SHOP_LOCAL_ENABLED", False):
        from services.shopify.feed_hook import SERP_LEADS, augment_search_fn

        _search_fn = augment_search_fn(_search_fn, spec, policy=SERP_LEADS)

    # Board id 8 P5 — WHEN THE USER NAMES A BRAND WE OWN A SHOP GID FOR, ASK THAT SHOP.
    #
    # The brand steer is derived from the CATEGORY (`plan_brand_gate_query` reads the graph cell),
    # never from a brand the user actually said. So "find me some Sporty and Rich items" reached
    # the retriever with brands=None, routed `no_catalog_brand`, and spent 7657ms on the open web
    # — for a first_party brand whose Shopify shop GID is sitting in our own graph. Measured
    # against 400-900ms for a Catalog-served query.
    #
    # Applied at the SEARCH-FN BOUNDARY rather than in the brand gate, and only when the engine
    # passes brands=None: the gate's category steer is a different decision made for different
    # reasons, and it keeps whatever it chose. This is the same seam `augment_search_fn` above
    # already uses, so the composition is one the module knows how to reason about.
    _named = _named_shop_brands(query)
    if _named:
        _inner_fn = _search_fn

        def _brand_steered(q, brands, max_results, start=0, **kw):
            # OVERRIDES the gate's list rather than only filling an empty one, and the scenario
            # matrix is why: "find me some ALD shirts" came back five Taylor Stitch shirts. The
            # open-web call was thin, the engine fell back to the CATEGORY steer for `shirts`, and
            # that steer knows nothing about the brand the user said out loud. The category gate
            # is a guess about taste; a named brand is a statement of intent, and intent wins.
            return _inner_fn(q, _named, max_results, start, **kw)

        # The retriever asks the CLOSURE what kwargs it accepts, so the markers have to survive
        # the wrap or `need_category` / `gender` / `widening` silently stop being forwarded.
        for _flag in ("accepts_need_category", "accepts_widening", "accepts_gender", "engine_name"):
            if hasattr(_inner_fn, _flag):
                setattr(_brand_steered, _flag, getattr(_inner_fn, _flag))
        _search_fn = _brand_steered
        logger.info("[SHOP] named_brand_steer brands=%s query=%r", _named, query)

    # Any named brand — graph or off-graph, GID or not (Zara has no GID, so `_named` misses it).
    _fit_hint = not (_named or _named_query_brands(query))

    async def _steered() -> list[Any]:
        # Today's brand-steered call (the OR-list path). Kept intact as the fallback.
        return await asyncio.to_thread(
            run_spec_through_engine,
            spec,
            _ship_config(fit_query_hint=_fit_hint),
            _search_fn,
            allow_requery=EURA_SHOP_REQUERY_ENABLED,
            requery_below=3,
        )

    # Commerce R2 P1: fire the style query open-web (no brand OR-list) so the adjectives
    # LEAD the ranking instead of being drowned by the brand disjunction. We SOFT-RANK, not
    # hard-filter: keep the on-style open-web results and let the shared post-processing
    # below surface vouched/graph brands first (taste reorder / graph partition). A hard drop
    # to the vouched allowlist was tried and discarded — on mainstream queries the open web
    # returns mass-market brands with ~0 overlap with the 6-brand taste allowlist, so it
    # threw away every good on-style result and reinstated the very brand gate we route
    # around. We fall back to the steered query ONLY when the open web comes back essentially
    # empty (fewer than EURA_SHOP_OPENWEB_MIN distinct items). `vouched` is logged (how many
    # allowlist brands the open web surfaced) as the coverage signal for tuning, not a filter.
    # OFF -> the single steered call above, byte-identical to today.
    _shop_path, _open_raw, _vouched = "steered", 0, 0
    if _cfg.EURA_SHOP_OPENWEB_PRIMARY:
        open_products = await asyncio.to_thread(
            run_spec_through_engine,
            spec,
            _openweb_config(_cfg.EURA_SHOP_OPENWEB_NUM, fit_query_hint=_fit_hint),
            _search_fn,
            allow_requery=False,
        )
        primary = list(open_products)
        for p in primary:
            p.brand = _resolve_brand(p)
        primary = _dedup(primary)
        allow = _allowlist(spec)
        _open_raw = len(open_products)
        _vouched = len(_filter_to_allowlist(primary, allow)) if allow else 0
        # A NAMED BRAND CHANGES WHAT "TOO THIN" MEANS. The min exists so a near-empty open-web
        # pull falls back to the brand-steered call rather than narrating one pick — sound when
        # the query is a garment. When the user named a brand, the fallback re-steers on CATEGORY
        # and answers with other brands entirely: three ALD shirts became five Taylor Stitch
        # shirts, which is a different question answered confidently. Three on-brand picks beat
        # five off-brand ones, so with a named brand only an EMPTY pull falls back.
        _too_thin = (not primary) if _named else (len(primary) < _cfg.EURA_SHOP_OPENWEB_MIN)
        if _too_thin:
            products = await _steered()
            _shop_path = "fallback"
        else:
            products = primary
            _shop_path = "primary"
    else:
        products = await _steered()
    # Problem 2/3: fix retailer-as-brand, then collapse cross-retailer duplicates —
    # BOTH before the top_n slice so we don't slice a list full of dups. Product is a
    # non-frozen dataclass, so brand is enriched in place.
    for p in products:
        p.brand = _resolve_brand(p)
    products = _dedup(products)
    # WHERE THE POOL GOES. One survivor count per stage, logged on EVERY search: a stage that
    # cuts 12 to 0 is a zero-card turn with no line naming the culprit, and one that cuts 20 to 2
    # is a thin turn nobody can explain (commerce probe 2026-09-15: open_raw=12 -> final=0 three
    # times, no trace).
    _stages: dict[str, int] = {"raw": len(products)}
    # Fix D: drop stated dislikes. Fix A: hard budget cap (no backfill). Fix B: demote
    # off-graph brands. All BEFORE the top_n slice so we slice the cleaned, ranked list.
    if dislikes:
        products = [p for p in products if not _matches_dislike(getattr(p, "title", "") or "", dislikes)]
    _stages["dislikes"] = len(products)
    # C3 (board #171/#172): drop products whose own TITLE argues against the silhouette he asked
    # for. `find_me_pieces` reproduced 3 of 3 with "slim profile, leather sole, NOTHING CHUNKY
    # about it", and two runs failed the output gate on `contradicted_rationale` for exactly it.
    # The predicate was built, tested and never wired; this is the wire.
    #
    # GUARDED SO IT NEVER EMPTIES, the same convention `_drop_age` carries: an empty result is a
    # dead end and a slightly-wrong pick is a conversation. If every product contradicts him, the
    # honest move is to show them and let her say so, which is what the rationale gate is for.
    products = _drop_contradicting_silhouettes(products, query)
    _stages["silhouette"] = len(products)
    if budget_max:
        products = [p for p in products if _within_budget(p, budget_max)]
    _stages["budget"] = len(products)
    # Problem 8 R2, FIX 1: age/kids hard-drop (the only NEW set-size step). Gender is already
    # filtered upstream by the engine; this fills the age gap. Runs after budget, before the
    # source-quality stage. Guarded so it never empties the result.
    # A search FOR A CHILD must not drop kids' products (search planner audience="kids").
    if _cfg.EURA_SHOP_AGE_FILTER and audience != "kids":
        products = _drop_age(products)
    _stages["age"] = len(products)
    # CD #233 item 1: source quality — DROP of pure-P2P resale (Poshmark/eBay/Grailed listings
    # of a real brand — wrong provenance, no affiliate attribution) plus a retailer-rank demote
    # of factory/outlet + mixed marketplaces. Applied UNCONDITIONALLY of the taste-reorder flag
    # (build req 2): source quality is a legitimacy concern, not a taste one. HARD DROP, no junk
    # backfill (board #36 Plan C): a junk-resale-only result returns empty rather than refilling
    # with resale — the caller's "loosen it up" branch handles the empty case ("no pick beats a
    # junk pick", matching the look path, which already ships allow_backfill=False). This also
    # covers unmapped watch/jewelry queries (board #31 item 3b / Plan B — folded in here). Runs
    # before the taste reorder / graph partition below (which re-sorts stably on top).
    if _cfg.EURA_SHOP_SOURCE_QUALITY:
        from services.mart.harness.engine import _apply_source_quality

        products = _apply_source_quality(products, allow_backfill=False)
    _stages["source_quality"] = len(products)
    # Problem 7: taste-order the surviving products, not just graph-first. The brand gate
    # only ranks WHICH brands to search; an off-taste in-budget product from an on-graph
    # brand (a dressy Bonobos trouser for a streetwear "pants" ask) can still lead. Port the
    # feed's _apply_taste_sourcing with toward=[taste_identity] (the same free-text identity
    # the brand gate parses via _parse_taste): on-taste graph brands score +1, off-taste 0,
    # so on-taste sorts above (a soft demotion). toward-only => no away/drop => nothing is
    # removed, so the return never empties. _apply_taste_sourcing is graph-first as its
    # primary key, so it SUBSUMES _partition_by_graph (Fix B is preserved). Behind its own
    # flag, independent of the feed's graph_prefer. The spec is function-local and never
    # returned, so the mart_signals mutation cannot leak to a caller.
    import utils.config as _cfg

    if _cfg.EURA_SHOP_TASTE_REORDER and (taste_identity or away_terms):
        from services.mart.harness.engine import _apply_taste_sourcing, _safe_graph

        # TOWARD-ONLY WAS HALF A SIGNAL. `_apply_taste_sourcing` reads both keys and the engine's
        # whole rejection apparatus hangs off `away` — `_names_a_brand` (a rejection naming a
        # brand hard-drops; one resolving only to taste tags demotes) plus `_drop_trace` for the
        # audit. This path never populated it, so from the conversational door nothing was ever
        # dropped or demoted for being off-aesthetic, however plainly the user said so.
        #
        # Prod 2026-09-01: "This isn't really streetwear anymore" and then "I just want streetwear
        # hoodies" changed nothing about what came back, because there was no wire for the
        # correction to travel down. This is that wire; no new scoring code.
        _signals: dict[str, list[str]] = {}
        if taste_identity:
            _signals["toward"] = [taste_identity]
        if away_terms:
            _signals["away"] = list(away_terms)
        spec.user_context["mart_signals"] = _signals
        products = _apply_taste_sourcing(products, spec, _safe_graph())
    else:
        products = _partition_by_graph(products)
    _stages["taste"] = len(products)
    # R4 P5: credibility demote runs LAST — after the taste reorder — so low-credibility
    # sources (MensUSA, Temu, ...) always sink below recognized-source products regardless of
    # taste score, while taste order is preserved WITHIN the recognized group. A stable
    # partition, never a drop, so it can't empty the result before the slice.
    products = _demote_low_credibility(products)
    # A STATED COLOUR OUTRANKS TASTE. Runs last, after the taste reorder and the credibility
    # demote, because it is the only ordering signal here the user said out loud.
    #
    # Prod, two turns: "Find me red pants" -> "None of these are actually red", and "blue
    # trousers" -> khaki. Shopify was not the problem — it returned four red pants in the first
    # seven rows. `_apply_taste_sourcing` then ranked on the taste anchor ("rugged workwear"),
    # which knows nothing about the word the user typed, and pushed the red pair off the top;
    # the slice finished the job. Taste is an inference about what they like. A colour in the
    # query is a fact about what they asked for, and inference does not outrank fact.
    #
    # A STABLE PARTITION, NEVER A FILTER: the off-colour items keep their relative order behind
    # the matches, so a query whose colour nothing matches returns exactly what it returns today.
    # WHAT THE USER SAID, ENFORCED — runs LAST, after the taste reorder and the credibility
    # demote, for the reason the colour partition it replaces ran here: taste is an inference about
    # what they like, and a word in the query is a fact about what they asked for. Inference does
    # not outrank fact.
    _misses: dict[str, Any] = {}
    _unreachable: str | None = None

    # Brand fidelity first — it is the most literal thing they said and the only one verifiable
    # against a field rather than guessed from a title.
    _verify = _named_query_brands(query)
    if _verify:
        _on_brand = [p for p in products if _brand_match(p, _verify)]
        if not _on_brand and products:
            # RELAX BEFORE DECLARING A MISS. The span we captured can carry more than the brand —
            # "Zegna Oasi cashmere hoodie" names a Zegna product LINE, and requiring "Zegna Oasi"
            # in the title would call a shelf full of Zegna unreachable. Retry on the individual
            # words of each span (four characters or more, so initials and "&" cannot match half
            # the catalogue) before concluding anything. A false unreachable kills a working
            # commerce turn, so the relaxation only ever runs in the direction of keeping products.
            _loose = [w for term in _verify for w in re.split(r"[\s&]+", term) if len(w) >= 4]
            if _loose:
                _on_brand = [p for p in products if _brand_match(p, _loose)]
                if _on_brand:
                    logger.info("[SHOP] brand_match_relaxed from=%s to=%s", _verify, _loose)
        if _on_brand:
            if len(_on_brand) < len(products):
                logger.info("[SHOP] brand_filter brands=%s kept=%d of %d", _verify, len(_on_brand), len(products))
            products = _on_brand
        elif products:
            # NOT ONE returned product can be attributed to the brand they named.
            #
            # CLOSEST PICKS, LABELLED — one behaviour, no flag. Two earlier shapes both failed:
            #   - shipping the pool unlabelled produced "none of these are actually Kapital pieces,
            #     but they're solid alternatives", a disclaimer stapled to cards presented as Kapital;
            #   - dropping the pool (EURA_SHOP_BRAND_UNREACHABLE) produced "I can't get you Zara
            #     right now — want the closest thing?" and then had nothing to show for a yes
            #     (commerce probe 2026-09-15, five turns).
            # So the pool ships, every card carries `closest_to_brand`, and the narrator is made to
            # say so FIRST — deterministically, not by prompt alone (chat_handlers._ensure_brand_lead).
            _unreachable = _verify[0]
            logger.info(
                "[SHOP] brand_unreachable brand=%r query=%r closest_picks=%d", _unreachable, query, len(products)
            )

        # SELLER IDENTITY — the second half of the brand question, and the half that was missing.
        #
        # `_brand_match` above searches brand + source + TITLE, so a Goodwill listing titled "H&M
        # Men's Origami Print Shirt" reads as on-brand. Prod 2026-08-31 shipped five such cards,
        # every one branded H&M and every one sold by somebody else: Leigh's Locker, Bundl
        # Clothing, The Consignery, My Magic Marketplace, Wear Forward Resale.
        #
        # A STABLE PARTITION, AND A DROP ONLY WHEN THERE IS SOMETHING BETTER. The order is
        # brand-direct, then authorised retailers (SSENSE, END., Nordstrom — a stylist links to
        # these constantly and a boolean "seller must BE the brand" would have suppressed all of
        # them), then unknown, then resale. Resale is dropped only if the pool still has picks
        # without it, so a brand that genuinely only exists secondhand still returns something.
        if products and not _unreachable and getattr(_cfg, "EURA_SHOP_SELLER_FIDELITY", False):
            products = _rank_by_seller_tier(products, query)

    _stages["brand"] = len(products)
    _unverified: dict[str, float] = {}
    if products and getattr(_cfg, "EURA_SHOP_CONSTRAINT_ENFORCEMENT", False):
        products, _misses = _apply_constraints(products, _query_constraints(query))
    _stages["constraints"] = len(products)

    # MEASUREMENTS ARE READ ON THEIR OWN, NOT OFF `_query_constraints`.
    #
    # An earlier cut hoisted the whole `_query_constraints` call above this flag so both could
    # share it — which quietly put slot_of / detected_color / _lossy_subtype on the hot path of
    # every shop turn. That is the exact thing the note below warns about: those have never
    # executed against live traffic, and a raise in any of them would kill a working commerce
    # turn to compute a constraint we were not going to enforce. `_query_measurements` is a
    # self-contained regex pass over the query string, so it carries none of that.
    #
    # SEPARATE FLAG, AND DEFAULT ON, because this pass cannot make a result worse: it ranks and
    # reports, and only drops a mismatch when a verified match exists to drop toward.
    # EURA_SHOP_CONSTRAINT_ENFORCEMENT is default-OFF *and unset in prod*, so reaching
    # measurements through it would switch on colour, material and slot DROPS in the same flip.
    if products and getattr(_cfg, "EURA_SHOP_MEASUREMENT_REPORT", True):
        _wanted = _query_measurements(query)
        if _wanted:
            products, _unverified = _apply_measurements(products, _wanted)

    _log_merchant_trust(products, query)

    cards = [_card(p) for p in products[: max(1, top_n)]]
    _stages["final"] = len(cards)
    logger.info("[SHOP] stages query=%r %s", query, " ".join(f"{k}={v}" for k, v in _stages.items()))
    if _unreachable:
        # On the CARD, not only the report: the voice delivery, the next-turn narration and the
        # harness all narrate from the products alone, and each must still lead with the miss.
        for c in cards:
            c["closest_to_brand"] = _unreachable
    if report is not None:
        report["unverified"] = _unverified
        report["misses"] = _misses
        report["brand_unreachable"] = _unreachable
        report["closest_picks"] = bool(_unreachable and cards)
        report["named_brands"] = _verify
        report["stage_counts"] = dict(_stages)
    # Observability (board commerce R2 P1): measure the primary/fallback split and how many
    # on-brand items the open web actually returns, so EURA_SHOP_OPENWEB_NUM can be tuned.
    logger.info(
        "[SHOP] path=%s category=%s open_raw=%d vouched=%d final=%d",
        _shop_path,
        category or "-",
        _open_raw,
        _vouched,
        len(cards),
    )
    # Items carry the spec category for the footwear thumbnail heuristic.
    for c in cards:
        if not c.get("category"):
            c["category"] = category
    # LINK RESOLUTION IS ~2.3s OF A 10.6s SEARCH, and all it changes is where a TAP goes.
    #
    # `resolve_retailer_links` makes one extra SerpAPI call PER CARD to rewrite Google's
    # interstitial into the real retailer URL. Narration reads brand, title and price — none of
    # which it touches — so under EURA_SHOP_DEFER_LINKS the cards are returned unresolved and the
    # caller resolves them afterwards, putting them on screen ~2.3s sooner. The cost is a brief
    # window where a tap lands on the interstitial; Marcus took that trade over 2.3s on every
    # branded shop turn.
    #
    # `immersive_token` is deliberately LEFT ON the cards when deferring — it is the input
    # resolution needs. The caller strips it after resolving (see `resolve_cards_in_place`).
    if resolve_links and not _should_defer_links():
        await resolve_cards_in_place(cards, link_resolver)
    elif not resolve_links:
        # RESOLUTION NEVER RUNS ON THIS PATH — the caller asked for cards without it. That is a
        # deliberate latency trade, but it was completely unlogged, so a card shipped on a Google
        # interstitial here left no trace at all. Report wrappability before the token is dropped;
        # the outcome split would be meaningless (nothing was attempted).
        from services.mart.retailer_links import is_affiliate_wrappable

        _wrappable = sum(1 for c in cards if is_affiliate_wrappable(c.get("product_url") or c.get("url")))
        if cards:
            logger.info(
                "[SHOP] link_outcomes total=%d | resolution=skipped (resolve_links=False) | wrappable=%d of %d",
                len(cards),
                _wrappable,
                len(cards),
            )
        for c in cards:
            c.pop("immersive_token", None)
    return cards


def _should_defer_links() -> bool:
    """Return the cards before resolving their retailer links?

    DEFERRING REQUIRES SOMEONE TO DEFER *TO*, and since 2026-09-01 that is unconditional on the
    async path: `_fire_shop_search`'s done-callback starts the resolve the moment the search
    lands, concurrently with the coaching LLM, and whoever reveals the cards awaits it under a
    deadline. So deferral no longer depends on which delivery flag is set — an earlier version
    coupled this to EURA_SHOP_PUSH_ON_COMPLETE because the pusher was the only resolver, and that
    is no longer true.

    The sync path is unaffected: it passes `resolve_links=False` and pops the token itself.
    """
    import utils.config as _cfg2

    return bool(getattr(_cfg2, "EURA_SHOP_DEFER_LINKS", False))


async def resolve_cards_in_place(cards: list[dict[str, Any]], link_resolver: Any = None) -> None:
    """Repoint each card's URL from Google's interstitial to the real retailer. Never raises.

    Extracted so the deferred path can run exactly what the inline path runs — a second
    implementation would drift, and the difference between them would be invisible until someone
    tapped a card.
    """
    if not cards:
        return
    from services.mart.retailer_links import default_link_resolver, log_link_outcomes, resolve_retailer_links

    _resolver = link_resolver or default_link_resolver()
    try:
        await resolve_retailer_links(cards, resolver=_resolver)
    except Exception:  # noqa: BLE001 — a card with a Google link beats no card
        logger.warning("[SHOP] link_resolution_failed cards=%d", len(cards), exc_info=True)
    finally:
        # `resolver_available` is what separates "Google had no store link for this product"
        # from "there is no SERPAPI_KEY in this environment and the whole pass was a no-op".
        # Both left `resolved=0` in the old counter and they have completely different fixes.
        log_link_outcomes(cards, resolver_available=bool(_resolver))
        for c in cards:
            c.pop("immersive_token", None)
