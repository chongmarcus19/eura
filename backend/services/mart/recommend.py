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
from typing import Any

from services.mart.garment_vocab import detected_color, first_garment_noun, has_garment_noun, normalize_gender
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


def _get_search_fn() -> Any:
    global _search_fn
    if _search_fn is None:
        from services.mart.harness.engine import default_search_fn
        from utils.config import EURA_SHOP_SERPAPI_MAX_RETRIES, EURA_SHOP_SERPAPI_TIMEOUT

        # Voice-scoped budget: fail fast (5s/1 by default) so a slow SerpAPI call
        # can't blow the spoken-response cap. The feed/fixture paths build their own
        # SearchService at the global 15s/2 default — untouched.
        _search_fn = default_search_fn(timeout=EURA_SHOP_SERPAPI_TIMEOUT, max_retries=EURA_SHOP_SERPAPI_MAX_RETRIES)
    return _search_fn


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
    """
    return {
        "title": p.title,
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
    }


# Problem 8 R2 FIX 3 — a source that is a bare domain ("nordstrom.com", "LUISAVIAROMA.COM")
# is worse in narration than a rough title guess. `_looks_like_domain` fires ONLY on that
# domain-shaped case (a known TLD, no spaces), so "J.Crew" (a dotted brand name) and plain
# names are left untouched. Kept deliberately narrow — board #19 dropped the unconditional
# title-prefix heuristic because it produced garbage; this only substitutes when the
# alternative is already a URL.
_DOMAIN_LIKE = re.compile(r"^\S+\.(?:com|net|org|co|io|us|uk|store|shop|fashion|nyc|de|fr|it|jp|ca|eu|co\.uk)$", re.I)
# R4 P4-C — a trailing country/region tag ("2tall.com US", "asos.com UK") breaks the bare-domain
# match (the space fails `^\S+...$` and the `" " not in s` guard), so the raw URL surfaces as the
# brand. Strip the suffix BEFORE the domain check so the fallback title-guess path fires instead.
_COUNTRY_SUFFIX = re.compile(r"\s+(?:US|USA|UK|EU|CA|AU|DE|FR|IT|JP)$", re.I)
# Gender marker that ends the brand span; and the leading proper-noun run (up to 3 Cap tokens).
_GENDER_MARKER = re.compile(r"\b(?:men'?s|women'?s|mens|womens)\b", re.I)
_PROPER_SPAN = re.compile(r"[A-Z][A-Za-z&.\-]*(?:\s+[A-Z0-9][A-Za-z0-9&.\-]*){0,2}")


def _looks_like_domain(s: str) -> bool:
    """True if `s` is a bare retailer domain (known TLD, no whitespace), not a brand name. A
    trailing country tag ("2tall.com US") is stripped first so region-suffixed domains still
    match — the country regex only fires on a genuine `<domain> <2-3 letter tag>` shape."""
    base = _COUNTRY_SUFFIX.sub("", s.strip())
    return bool(_DOMAIN_LIKE.match(base)) and " " not in base


# R3 P4 — plain retailer DISPLAY-NAMES ("Kohls", "REI", "Target") that P8 FIX 3's domain gate
# misses: they aren't domain-shaped, so `_looks_like_domain` never fires and the retailer name
# lands as the brand on ~40% of cards (board Step 19). This is the exact board list, LOWERCASED.
# Matched exact / prefix-before-" - " (see `_is_known_retailer`), never substring — a substring
# test would false-match "rei" inside "Reiss", "target" inside product words, etc. SEPARATE from
# `_MAJOR_RETAILERS` (a substring dedup tie-break) on purpose: different concern, unsafe to merge.
KNOWN_RETAILERS: frozenset[str] = frozenset(
    {
        "nordstrom",
        "nordstrom rack",
        "kohls",
        "rei",
        "target",
        "dicks sporting goods",
        "tractor supply company",
        "walmart",
        "macys",
        "jcpenney",
        "tj maxx",
        "marshalls",
        "dsw",
        "zappos",
        "amazon.com",
        "scheels",
        "academy sports",
        "famous footwear",
        "6pm.com",
        "saks fifth avenue",
        "neiman marcus",
        "bloomingdales",
        "shopbop",
        "rack room shoes",
        "usa work uniforms",
        "dtlr",
        "urban outfitters",
        "anthropologie",
        "steep and cheap",
        # R4 P4-A — retailers that branded their name onto product cards in Step 16
        # (Frye->"Dillards", Kenneth Cole->"Mens Wearhouse"). Same lowercased, exact/
        # prefix-matched convention as the rest of the set.
        "dillards",
        "mens wearhouse",
        "men's wearhouse",  # `_is_known_retailer` doesn't strip apostrophes — cover both forms
        "jos. a. bank",
        "jos a bank",  # SerpAPI may omit the periods — cover the punctuation-less form too
        "sierra",
        "belk",
        "burlington",
        "costco",
        "sams club",
        "sam's club",
        "overstock",
        # explicit Walmart sub-store variants (also caught by the prefix-before-" - " rule)
        "walmart - affordable family clothing",
        "walmart - digital aboard",
    }
)


def _is_known_retailer(source: str) -> bool:
    """True if `source` is a known multi-brand retailer display-name (so the brand must be
    recovered from the title). Exact match, or the segment before a " - " sub-store suffix
    ("Walmart - Affordable Family Clothing" -> "walmart"). Case-insensitive, never substring."""
    norm = source.strip().lower()
    if not norm:
        return False
    base = norm.split(" - ", 1)[0].strip()
    return norm in KNOWN_RETAILERS or base in KNOWN_RETAILERS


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


def _brand_from_title(title: str) -> str:
    """Rough brand guess from the leading proper-noun span of the title (display-only). '' when
    there's no trustworthy guess, so the caller falls back to the source.

    Two guards keep it from over-extracting a product line as the brand (P8 polish — the
    'Rick Owens Beatle' / 'Mega Bumper Geobasket' cases):
      - GARMENT-NOUN gate: with no garment noun in the title (a bare sneaker model line like
        'Mega Bumper Geobasket'), there's no brand/product boundary to trust -> '' (source).
      - 2-WORD CAP: a designer brand that reaches this fallback (the graph missed it) is
        near-always a 1-2 word name (Rick Owens, Todd Snyder); words past that are the product
        line (Temple, Beatle) and are dropped. A wider net re-introduces the board #19 garbage.
      - FULL-TITLE belt: if even the 2-word guess is ~the whole title, we probably grabbed the
        product name itself -> '' (source).
    """
    head = _GENDER_MARKER.split(title, 1)[0].strip() or title
    m = _PROPER_SPAN.match(head)
    if not m or not has_garment_noun(title):
        return ""
    guess = " ".join(m.group(0).split()[:2]).strip()
    if not guess or len(guess) >= 0.8 * len(title.strip()):
        return ""
    return guess


def _brand_from_retailer_title(title: str) -> str:
    """Brand guess for a KNOWN-RETAILER source (display-only). Distinct from `_brand_from_title`
    (the bare-domain path) — that one is deliberately conservative for arbitrary domains, which
    misfires on the retailer population: its garment-noun gate rejects bag/accessory titles
    ("YETI Camino 20 Carryall", "Longchamp Le Pliage") and its 2-word cap over-extracts
    single-word brands ("KUHL Renegade Recon Pants" -> "KUHL Renegade").

    Because we already KNOW `source` is a retailer (never the brand), the leading proper-noun
    token is a trustworthy brand guess without a garment noun. The gender marker sets the word
    count: a marked title has a clean pre-marker brand span (2-word cap -> "Topo Designs"); an
    unmarked title yields the single leading proper token ("YETI", "KUHL", "Longchamp"). The
    full-title belt (guess ~= whole title -> '') is retained so a brand-less product-model line
    falls back to the retailer name rather than surfacing a product word as the brand.
    """
    parts = _GENDER_MARKER.split(title, 1)
    has_gender = len(parts) > 1
    head = parts[0].strip()
    # A gender marker at the START of the title means no brand precedes it — mass-retailer
    # white-label titles like "Men's Slim Fit Dress Shirt" or "Womens Quilted Puffer Jacket".
    # Extracting the leading descriptor here would surface "Men" / "Womens Quilted" as the
    # brand, WORSE than the retailer name, so bail and let the caller keep the source (board
    # criterion C: no worse than today).
    if has_gender and not head:
        return ""
    head = head or title
    m = _PROPER_SPAN.match(head)
    if not m:
        return ""
    tokens = m.group(0).split()
    guess = " ".join(tokens[:2]).strip() if has_gender else tokens[0].strip()
    if not guess or len(guess) >= 0.8 * len(title.strip()):
        return ""
    return guess


def _brand_field(p: Any, name: str) -> str:
    """Read `name` off a product that may be a harness engine `Product` (attributes) OR a feed
    entry dict — so `_resolve_brand` works on both the shop path (objects) and the feed's
    post-select product dicts. A bare `getattr` on a dict returns the default and silently
    blanks the brand, so the isinstance branch is load-bearing."""
    v = p.get(name) if isinstance(p, dict) else getattr(p, name, "")
    return v or ""


def _resolve_brand(p: Any) -> str:
    """Replace the retailer-as-brand with the real brand. Accepts a `Product` object (shop path)
    or a feed product dict (feed post-select pass) — see `_brand_field`.

    (a) brand-graph match on the title -> canonical full_name; (b) else, when the raw source is
    a KNOWN RETAILER (R3 P4) or a bare DOMAIN (FIX 3), a title proper-noun guess (display-only);
    (c) else the raw source (retailer) — at least a real entity name.
    """
    title = _brand_field(p, "title").strip()
    if title:
        try:
            from services.fashion.brand_graph import get_brand_graph

            hits = get_brand_graph().detect_brands_in_text(title, max_brands=1)
            if hits:
                name = str(hits[0].get("full_name") or hits[0].get("brand") or "").strip()
                if name:
                    return name
        except Exception:
            pass  # brand graph is best-effort enrichment, never fatal
    source = _brand_field(p, "source").strip()
    # Recover the real brand from the title when the fallback would otherwise be a retailer:
    # R3 P4 known-retailer display-name FIRST (its own single-token-aware extractor), then the
    # narrower P8 FIX 3 bare-domain path (unchanged). Either miss -> raw source (no worse today).
    if title:
        if _is_known_retailer(source):
            guess = _brand_from_retailer_title(title)
            if guess:
                return guess
        elif _looks_like_domain(source):
            guess = _brand_from_title(title)
            if guess:
                return guess
    return source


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
    "boot": "boots",
    "chelsea": "boots",
    "derby": "boots",
    "loafer": "boots",
    "shoe": "boots",  # graph 'boots' cell covers boots_dress_shoes
    "sneaker": "sneakers",
    "trainer": "sneakers",
    "sweater": "knitwear",
    "knit": "knitwear",
    "cardigan": "knitwear",
    "sweatshirt": "sweatshirts",
    "hoodie": "sweatshirts",
    "crewneck": "sweatshirts",
    "shirt": "shirts",
    "overshirt": "shirts",
    "polo": "shirts",
    "henley": "shirts",
    "tee": "tees",
    "t-shirt": "tees",
    "tshirt": "tees",
    "jeans": "denim",
    "trousers": "trousers",
    "pant": "trousers",
    "chinos": "chinos",
    "shorts": "shorts",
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
# Whole-word age markers, matched only in their PLURAL/possessive kids-apparel forms. Two
# deliberate exclusions:
#   - GENDER cross-terms (womens/ladies/mens) are absent — the engine's _apply_gender_filter
#     already drops wrong-gender items on the resolved query gender (word-bounded, floor-
#     backed) BEFORE products reach here, so duplicating them is dead work.
#   - The SINGULAR "boy"/"girl"/"kid" are absent on purpose: kids listings say "Boys"/"Girls"/
#     "Kids", while the singular is a false-positive trap — "Boy Smells", "Girlfriend
#     Collective", "kid leather". "baby" (baby blue) and "junior" (juniors = women's sizing)
#     are excluded for the same reason. boys/girls belong here because the engine's men's
#     gender pattern drops "girls" but never "boys".
_AGE_RE = re.compile(r"\b(?:kids'?|children'?s?|toddlers?|infants?|youth|boys'?|girls'?)\b", re.I)


def _drop_age(products: list[Any], *, floor: int = 2) -> list[Any]:
    """Drop kids/children's items by whole-word TITLE match. Keys off the title only (not the
    source) so a retailer named e.g. "Kids Foot Locker" doesn't nuke its adult listings.
    Never-empty guard: if the drop would leave fewer than `floor` products, keep the original
    set and log — a thin drop signals the match is noise, not a reason to starve narration."""
    keep = [p for p in products if not _AGE_RE.search(getattr(p, "title", "") or "")]
    if len(keep) < floor:
        logger.info("[SHOP] age-drop skipped (would leave %d < %d)", len(keep), floor)
        return products
    return keep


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
def _openweb_config(num: int) -> Any:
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
    )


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
    top_n: int = 5,
    resolve_links: bool = True,
    link_resolver: Any = None,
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

    async def _steered() -> list[Any]:
        # Today's brand-steered call (the OR-list path). Kept intact as the fallback.
        return await asyncio.to_thread(
            run_spec_through_engine,
            spec,
            _SHIP_CONFIG,
            _get_search_fn(),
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
            _openweb_config(_cfg.EURA_SHOP_OPENWEB_NUM),
            _get_search_fn(),
            allow_requery=False,
        )
        primary = list(open_products)
        for p in primary:
            p.brand = _resolve_brand(p)
        primary = _dedup(primary)
        allow = _allowlist(spec)
        _open_raw = len(open_products)
        _vouched = len(_filter_to_allowlist(primary, allow)) if allow else 0
        if len(primary) < _cfg.EURA_SHOP_OPENWEB_MIN:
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
    # Fix D: drop stated dislikes. Fix A: hard budget cap (no backfill). Fix B: demote
    # off-graph brands. All BEFORE the top_n slice so we slice the cleaned, ranked list.
    if dislikes:
        products = [p for p in products if not _matches_dislike(getattr(p, "title", "") or "", dislikes)]
    if budget_max:
        products = [p for p in products if _within_budget(p, budget_max)]
    # Problem 8 R2, FIX 1: age/kids hard-drop (the only NEW set-size step). Gender is already
    # filtered upstream by the engine; this fills the age gap. Runs after budget, before the
    # source-quality stage. Guarded so it never empties the result.
    if _cfg.EURA_SHOP_AGE_FILTER:
        products = _drop_age(products)
    # CD #233 item 1: source quality — floor-backed DROP of pure-P2P resale (Poshmark/eBay/
    # Grailed listings of a real brand — wrong provenance, no affiliate attribution) plus a
    # retailer-rank demote of factory/outlet + mixed marketplaces. Applied UNCONDITIONALLY of
    # the taste-reorder flag (build req 2): source quality is a legitimacy concern, not a taste
    # one. Floor-backed so a slot is never emptied when resale is the only source. Runs before
    # the taste reorder / graph partition below (which re-sorts stably on top).
    if _cfg.EURA_SHOP_SOURCE_QUALITY:
        from services.mart.harness.engine import _apply_source_quality

        products = _apply_source_quality(products)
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

    if _cfg.EURA_SHOP_TASTE_REORDER and taste_identity:
        from services.mart.harness.engine import _apply_taste_sourcing, _safe_graph

        spec.user_context["mart_signals"] = {"toward": [taste_identity]}
        products = _apply_taste_sourcing(products, spec, _safe_graph())
    else:
        products = _partition_by_graph(products)
    # R4 P5: credibility demote runs LAST — after the taste reorder — so low-credibility
    # sources (MensUSA, Temu, ...) always sink below recognized-source products regardless of
    # taste score, while taste order is preserved WITHIN the recognized group. A stable
    # partition, never a drop, so it can't empty the result before the slice.
    products = _demote_low_credibility(products)
    cards = [_card(p) for p in products[: max(1, top_n)]]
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
    if resolve_links:
        from services.mart.retailer_links import default_link_resolver, resolve_retailer_links

        await resolve_retailer_links(cards, resolver=link_resolver or default_link_resolver())
    for c in cards:
        c.pop("immersive_token", None)
    return cards
