"""Shared brand resolution — the ONE place a retailer-as-brand becomes the real brand.

Promoted out of `recommend.py` (CD R2 Pass D2) so BOTH surfaces share one definition:
  - the conversational shop path (`recommend._resolve_brand`, a thin re-export of `resolve_brand`)
  - the proactive FEED path (`runner.run_spec(..., resolve_brands=True)`, called by `build_feed`)

Before this, only the shop path resolved brand; the feed path carried `search_service._extract_brand`'s
crude value (a 20-name hardcoded stub, else the retailer `source`) straight into `max_per_brand` and
dedup — so a Taylor Stitch listing via Huckberry counted as "Huckberry", letting the same brand exceed
its cap via two different retailers (board Problem 6). Same for END/SSENSE/Mr Porter/Nordstrom/Farfetch.

`resolve_brand` fallback order (highest-confidence first):
  1. brand-graph match on the TITLE -> canonical full_name (Eura's curated vouch);
  2. else, when the source is a KNOWN multi-brand RETAILER or a bare DOMAIN, a title proper-noun
     guess (display-only) — recovers off-graph brands (Flint and Tinder, mainline Carhartt) the
     graph can't vouch for, without ever attributing the retailer name as the brand;
  3. else the raw source — at least a real entity name (board #19 discipline: no garbage guesses).

The brand graph (`brand_graph.jsonl`) is Marcus's curated data and is NOT edited here — off-graph
brands are handled entirely by step 2's title guess.
"""

from __future__ import annotations

import re
from typing import Any

from services.mart.garment_vocab import has_garment_noun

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
# recommend._MAJOR_RETAILERS (a substring dedup tie-break) on purpose: different concern, unsafe
# to merge (substring vs exact/prefix matching semantics differ).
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
        # R2 Pass D2 (board #14) — the six multi-brand retailers that dominate rugged-casual /
        # elevated-menswear feeds by counting against the RETAILER name instead of the product
        # brand for max_per_brand. Previously only in recommend._MAJOR_RETAILERS (dedup tie-break),
        # which never drove brand recovery, so e.g. a Flint and Tinder jacket via Huckberry
        # surfaced brand="Huckberry". Now recovered from the title like every other known retailer.
        "huckberry",
        "ssense",
        "mr porter",
        "mr. porter",
        "mrporter",
        "end.",
        "end. clothing",
        "end clothing",
        "farfetch",
        # KITH IS BOTH A CURATED BRAND AND A MULTI-BRAND RETAILER, and it is the only routable one
        # today. Unlike every other name in this set, Kith is a `brand_graph` row with its own
        # `shopify_gid` — so it reaches the tier-1 Catalog exemption above, which the other
        # retailers here never do. It belongs on this list for the ordinary reason as well: a Nike
        # Dunk sold by Kith must not count against Kith's `max_per_brand`.
        #
        # NOT a statement that Kith is not a brand. Its OWN products still resolve to Kith — the
        # title carries the name, so the graph match returns it before any retailer logic runs
        # (verified: "Kith Adrian Tee" -> Kith). This only changes what happens when the title
        # names somebody else.
        "kith",
    }
)


# Source tiers that are BY DEFINITION a retailer rather than a brand. Derived from
# `classify_source` instead of copied into KNOWN_RETAILERS, because two hand-maintained lists of
# "this name is a merchant" drift — and they had: Grailed sat in `CURATED_RESALE_NAMES` and NOT in
# KNOWN_RETAILERS, so a Koio sneaker sold through Grailed resolved to brand="Grailed" (CD board #9,
# defect 3). Deriving it means every merchant added to a tier is covered here for free.
#
# `value` / `low_credibility` / `junk` are deliberately EXCLUDED: Shein, Romwe and Temu are the
# brand as well as the seller, so the source IS the right answer there.
_RETAILER_TIERS: frozenset[str] = frozenset(
    {"junk_resale", "curated_resale", "marketplace", "off_price", "mass", "outlet"}
)


def _is_known_retailer(source: str) -> bool:
    """True if `source` is a multi-brand retailer display-name (so the brand must be recovered from
    the title). Exact match against KNOWN_RETAILERS, or the segment before a " - " sub-store suffix
    ("Walmart - Affordable Family Clothing" -> "walmart"). Case-insensitive, never substring.

    Falls back to the shared source-tier classification, so a merchant the tier system already
    recognizes (Grailed, StockX, Nordstrom Rack, Kohl's...) counts as a retailer without needing a
    second entry here."""
    norm = source.strip().lower()
    if not norm:
        return False
    base = norm.split(" - ", 1)[0].strip()
    if norm in KNOWN_RETAILERS or base in KNOWN_RETAILERS:
        return True
    from services.mart.harness.domains import classify_source

    # Source-only classification — brand/title are deliberately not passed, or a product title
    # containing a merchant word could label the source a retailer.
    return classify_source(source, "", "", "") in _RETAILER_TIERS


def _brand_from_domain(source: str) -> str:
    """A brand-direct host IS the brand: bonobos.com -> "Bonobos". Resolved through the curated
    graph so the canonical `full_name` comes back, and '' when no label matches.

    This runs BEFORE the title guess on the bare-domain path, because the title guess is a
    heuristic over product copy and the host is a fact. Without it, "The Original Chino - Straight
    Fit" from bonobos.com resolved to "The Original" — a product line read as a brand (CD board #9,
    defect 3). Each label is tried so subdomain hosts (us.puma.com, int.bape.com, www2.hm.com)
    resolve to the brand rather than to "us"/"int"/"www2".
    """
    from services.fashion.brand_graph import _normalize_lookup_key, get_brand_graph

    try:
        g = get_brand_graph()
    except Exception:  # graph optional; caller falls through to the title guess
        return ""
    host = _COUNTRY_SUFFIX.sub("", source.strip().lower())
    for label in host.split("."):
        key = _normalize_lookup_key(label)
        if not key or key in ("www", "shop", "store", "com", "co", "net", "org", "us", "uk"):
            continue
        rec = g.brands.get(key) or g.brands.get(g.aliases.get(key, ""))
        if rec:
            return str(rec.get("full_name") or rec.get("brand") or "").strip()
    return ""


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
    """Read `name` off a harness engine `Product` (attributes) OR a feed entry dict — so
    `resolve_brand` works on both the shop/feed object path AND a feed post-select product dict.
    A bare `getattr` on a dict returns the default and silently blanks the brand, so the
    isinstance branch is load-bearing."""
    v = p.get(name) if isinstance(p, dict) else getattr(p, name, "")
    return v or ""


# R5 Pass B (B3, CD board id 5 ruling A2). Region tags a MERCHANT DISPLAY NAME carries that its
# brand does not: "Sunspel US", "Drakes US", "Kith Canada". Deliberately a SEPARATE regex from
# `_COUNTRY_SUFFIX` above rather than a widening of it — that one is read by `_looks_like_domain`
# and `_brand_from_domain`, both of which are about hosts, and neither should change behaviour on
# the strength of a display-name fix.
_REGION_TAG = re.compile(
    r"\s+(?:US|USA|U\.S\.?A?\.?|UK|EU|CA|CAN|CANADA|AU|NZ|DE|FR|IT|JP|INTL|INTERNATIONAL|GLOBAL|"
    r"NORTH\s+AMERICA|EUROPE)$",
    re.I,
)


def canonical_brand_name(name: str) -> str:
    """Fold a merchant/seller DISPLAY NAME onto its graph brand when the two differ only by a
    region tag or by punctuation. Returns `name` unchanged when nothing better is found.

    THE DEFECT (R5 Pass B step 7). `catalog_mapper` writes the seller's display name to `brand`,
    and the seller display name carries the storefront's region: measured over the 60 feed reports
    in `evals/`, `Sunspel US` appears 43 times and `Sunspel` once. `brand_slug("Sunspel US")` is
    '' and `brand_slug("Sunspel")` is 'sunspel', so the SAME BRAND was two ledger keys and the
    43-count one wrote nothing at all — every like on a Sunspel card was silently dropped by
    `_score_targets(brand_only=True)`.

    A MECHANISM, NOT AN ALIAS LIST, and that distinction is the whole reach of the fix. The gated
    Catalog set is closed (30 vouched shop GIDs) and an alias list would have covered it; the open
    SerpAPI side is not, and the same harvest contains `COS US` and `Zara USA`, which no Catalog
    alias list could ever reach. Measured over the ten observed region variants: 7 resolve. The
    three that do not are two domain forms (`us.bape.com`, `stussy.com`) and one genuinely
    off-graph brand (`Dents US`) — none of them fixable by an alias list either.

    A NAME THAT ALREADY RESOLVES IS RETURNED UNTOUCHED, before any stripping is attempted. This
    can only turn an unresolvable name into a resolvable one; it can never rewrite a brand the
    graph already agrees with.
    """
    raw = (name or "").strip()
    if not raw:
        return ""
    from services.fashion.brand_graph import brand_slug, get_brand_graph

    if brand_slug(raw):
        return raw
    stripped = _REGION_TAG.sub("", raw).strip()
    # Punctuation fold catches the other observed shape, `Schott N.Y.C.` against `Schott NYC`.
    # Applied to both the region-stripped and the raw form so the two are independent.
    candidates = [stripped, re.sub(r"[.]", "", stripped).strip(), re.sub(r"[.]", "", raw).strip()]
    for cand in candidates:
        if not cand or cand == raw:
            continue
        slug = brand_slug(cand)
        if not slug:
            continue
        try:
            rec = get_brand_graph().brands.get(slug) or {}
        except Exception:  # graph optional, same discipline as everywhere else in this module
            rec = {}
        return str(rec.get("full_name") or rec.get("brand") or cand).strip()
    return raw


# Gate 1.9 — graph names that are ALSO colour words, and therefore cannot be claimed from a
# title alone. Not a general stop-list: every entry is a real brand in brand_graph.jsonl whose
# name is a live token in this system's OWN colour vocabulary (`color_vocab`, `product_tokens`).
#
# Measured: three cards in the 2026-09-04 run resolved their brand to "Off-White" — Virgil
# Abloh's label — from titles sold by Baltic Born, FARM Rio and Opa's Vintage Gal. Hyphen is a
# non-word character, so `detect_brands_in_text`'s word-boundary guard does not block
# "off-white" the colour from matching "Off-White" the brand.
_COLOUR_BRAND_NAMES: frozenset[str] = frozenset({"off-white", "off white", "lady white"})


def _colour_masquerading_as_brand(name: str, product: Any) -> bool:
    """True when a graph hit on the TITLE is more likely the colour than the label.

    SOURCE CORROBORATION IS THE TEST, and it is the same shape as the two escape hatches this
    codebase already has for exactly this problem — `domains._SOURCE_ONLY_CURATED_RESALE`
    ("GOAT" the marketplace vs "goat" leather) and `engine.ORDINARY_ENGLISH_NAMES` (so an
    "Anti-Gap Waistband Chino" survives a Gap rejection). If the seller or the product's own
    brand field says the label, the title match is real; if only the title says it, it is a
    colour.

    UNCONDITIONAL (CD, board id 15). A colour matching a label is a BUG, not a feature, and
    a correction does not need an off switch.

    Why it matters beyond one wrong card: `mart_sim._item_dirs` builds its haystack from the
    REWRITTEN brand, so a colour-as-brand card counts `in_graph` twice over — once via the
    brand it was given and once via the title token that gave it. The metric moves, not just
    the feed. That is why this sits in Gate 1 with the measurement fixes.
    """
    if name.strip().lower() not in _COLOUR_BRAND_NAMES:
        return False
    low = name.strip().lower()
    corroboration = f"{_brand_field(product, 'source')} {_brand_field(product, 'brand')}".lower()
    return low not in corroboration


def resolve_brand(p: Any) -> str:
    """Replace the retailer-as-brand with the real brand. Accepts a `Product` object OR a feed
    product dict (see `_brand_field`).

    (a) brand-graph match on the title -> canonical full_name; (b) else, when the raw source is
    a KNOWN RETAILER (R3 P4) or a bare DOMAIN (FIX 3), a title proper-noun guess (display-only);
    (c) else the raw source (retailer) — at least a real entity name.

    Every branch that returns a SOURCE-DERIVED name passes it through `canonical_brand_name`
    first (R5 Pass B, B3), so a storefront's region tag cannot open a second ledger key for a
    brand the graph already knows. The title-derived branches are untouched: they already come
    back as the graph's canonical `full_name`.

    Pure + side-effect free given `p` (reads `.title`/`.source`). Callers assign the result back
    onto `p.brand` (Product is a non-frozen dataclass) BEFORE dedup / max_per_brand read it.

    GATED CATALOG ROWS ARE EXEMPT (Marcus ruling, validation run). This whole function exists
    because SerpAPI's `source` is a RETAILER, so the brand has to be recovered from the title. On a
    GID-gated Catalog row the seller IS the brand — the router only gates to vouched shop GIDs, so
    the merchant is structurally known and already on `brand`. Re-deriving it from title tokens
    can therefore only make it worse, and it did: an Alex Mill sweater whose STYLE NAME is
    "Jordan" came back branded Jordan Brand, because `detect_brands_in_text` matched the style
    name. That misfeeds dedup, max_per_brand and every brand-share metric.

    R5 PASS E (Marcus, board id 74) — NARROWED TO TIER 1, because R4 Pass B removed the premise the
    exemption rests on. The sentence above says "the router only gates to vouched shop GIDs". Tier 2
    is the UNGATED call — "the same query against 2M+ Shopify merchants, with NO brand filter" — so
    on a tier-2 row the seller is whoever happens to stock the item, and the exemption was handing
    back a RETAILER as the brand.

    THE COST WAS NOT COSMETIC. `_resolve_card` uses the entry's `brand` as the gesture term, so a
    card dislike wrote `_score("Work N Gear", brand_only=True)` -> `brand_slug` "" -> off-graph ->
    DROPPED. The whole accumulation channel was dead for any tier-2 card served by a retailer,
    at every magnitude, and the ledger line that would have shown it was empty because there was
    nothing in it. OBSERVED on CD's r5e_curve27_cole arc, where tier 2 served 8 of 7 needs.

    MARCUS ACCEPTS THE HEURISTIC RISK EXPLICITLY: a wrong brand on a card is a quality bug, a
    silently dead accumulation channel is a correctness one. The Jordan case returns for tier-2
    rows and is a known, accepted cost; if it recurs at rate it is a title-heuristic problem to fix
    on its own terms, not an argument for restoring the exemption.

    KEYED ON A STAMPED FIELD, NOT AN INFERENCE (CD's condition). `catalog_tier` is written where the
    row is built — 1 gated, 2 ungated — because an inference about which tier served a row is the
    kind of thing that goes wrong later with nothing to catch it. A Catalog row with NO tier stamp
    keeps the exemption, so every pre-existing caller and fixture is byte-identical.
    """
    from services.mart.retrieval.base import ENGINE_CATALOG

    _tier = _brand_field(p, "catalog_tier")
    _gated_catalog = _brand_field(p, "engine").strip().lower() == ENGINE_CATALOG and _tier != 2
    # A MULTI-BRAND RETAILER BREAKS THE EXEMPTION'S PREMISE (2026-08-28). Evaluated as part of the
    # exemption CONDITION, not inside its body: a shop that sells other people's brands must fall
    # through to the title heuristic below, and returning the seller from inside the block — which
    # is what the body does on every path — would land on the same wrong answer by a longer route.
    _retailer_shop = _is_known_retailer(_brand_field(p, "brand").strip()) or _is_known_retailer(
        _brand_field(p, "source").strip()
    )
    if _gated_catalog and not _retailer_shop:
        existing = _brand_field(p, "brand").strip()
        # THE PREMISE, AND WHY IT FAILS FOR A RETAILER.
        #
        # The exemption above rests on "the router only gates to vouched shop GIDs, so the
        # merchant is structurally known" — which silently reads "known to be the MAKER". Kith is
        # a curated graph row with its own `shopify_gid` and `seller_class=first_party`, so the
        # router gates to Kith's shop and stamps tier 1, and the exemption fires. Kith's shop
        # legitimately sells Nike, Vans, Arc'teryx and by Parra.
        #
        # MEASURED on a dev drop: a "Nike Dunk Low Retro SE" served from Kith's gated shop shipped
        # branded `Kith`. Every downstream reader took it at face value — graph share counted it,
        # `max_per_brand` counted it against Kith, and the score ledger keyed a Nike gesture onto
        # Kith. The card was wrong in four places at once and nothing could see it, because a
        # gated row is the one case this function does not examine.
        #
        # NARROWED, NOT REMOVED. The exemption exists to stop `detect_brands_in_text` matching a
        # STYLE NAME — an Alex Mill sweater called "Jordan" resolving to Jordan Brand — and that
        # hazard is real for every single-brand maker, which is nearly all of them. Only a shop
        # whose business IS selling other people's brands needs the title heuristic, and
        # `KNOWN_RETAILERS` is already the list of those. Today `kith` is the only routable one;
        # ssense, end. and mr porter are on the list and would break identically the day any of
        # them gets a GID, so this is keyed on the list rather than special-cased on Kith.
        if existing:
            return canonical_brand_name(existing)
        # No brand on a Catalog row should be impossible (the mapper sets it from the seller),
        # but falling through to the title heuristic is a worse answer than the seller name.
        return canonical_brand_name(_brand_field(p, "source").strip())

    title = _brand_field(p, "title").strip()
    if title:
        try:
            from services.fashion.brand_graph import get_brand_graph

            hits = get_brand_graph().detect_brands_in_text(title, max_brands=1)
            if hits:
                name = str(hits[0].get("full_name") or hits[0].get("brand") or "").strip()
                if name and not _colour_masquerading_as_brand(name, p):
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
            # The HOST first — it is a fact about who sells this, where the title guess is a
            # heuristic over marketing copy (CD board #9, defect 3).
            from_host = _brand_from_domain(source)
            if from_host:
                return from_host
            guess = _brand_from_title(title)
            if guess:
                return guess
    # The SerpAPI-side counterpart of the Catalog fold above. `COS US` and `Zara USA` arrive here,
    # not through the Catalog branch, and an alias list scoped to the gated shop set would never
    # have reached them.
    return canonical_brand_name(source)
