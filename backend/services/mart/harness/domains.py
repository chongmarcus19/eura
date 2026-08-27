"""Deterministic helpers for the junk + link axes: domain classification,
affiliate-link detection, price parsing, and token normalization.

Junk classification is intentionally PLUGGABLE and starts loose. Per the build
decision ("decide from baseline data"), v1 ships a minimal marketplace blocklist
and the runner records the full domain histogram of every run — so the rule gets
tuned against the domains real SerpAPI traffic actually returns, not guesses.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

# Open marketplace aggregators with high scam-seller risk (item not as pictured,
# counterfeits, no real returns). Distinct from VALUE_* below: these mix unknown
# third-party sellers, so provenance is genuinely unsafe. SHEIN deliberately is NOT
# here — it's branded fast-fashion that ships the real (cheap) thing (see VALUE_*).
JUNK_DOMAINS: frozenset[str] = frozenset(
    {
        "aliexpress.com",
        "alibaba.com",
        "temu.com",
        "dhgate.com",
        "wish.com",
        "lightinthebox.com",
        "banggood.com",
        "joom.com",
        "made-in-china.com",
        "ioffer.com",
        # R4 Pass A (7b) — the host belt for the junk rulings above, for the case where the real
        # host IS visible (it usually is not; SerpAPI hands back a Google redirect).
        "sithimy.us",
    }
)

# Known SCAM storefronts that masquerade as real brands: stock photos, you get
# something other than pictured, no real returns. The wedding-suit dropship sites
# the LLM taste judge scored 0.9 (Pomuyoo/Cicinia). NARROW by design — this is the
# hard-defend list, ONLY genuine scams. Cheap-but-real fast-fashion (SHEIN, etc.)
# is NOT a scam and lives in VALUE_BRANDS, not here. Matched by normalized name
# fragment against source / brand / domain / title (SerpAPI surfaces them as
# source="Pomuyoo" behind a Google Shopping redirect). Lowercase, punctuation-free.
KNOWN_DROPSHIP: frozenset[str] = frozenset(
    {
        "pomuyoo",
        "cicinia",
        "suits outlets",
        "suitsoutlets",
        # Grey-market storefront surfacing hype items (Bape) at implausible prices — CD Pass A.
        "winniemodo",
        # R4 Pass A (7b), Marcus's junk rulings. Same class as winniemodo, and routed here rather
        # than to a new set because THIS is the list whose contract is already "never surfaced,
        # ever" (`_is_scam`). All three are single tokens or contiguous phrases that cannot occur
        # in menswear copy.
        "unity puremax",  # Chinese-manufactured elevator boots, SEO-heavy copy
        "tokyocanvas",  # Chinese dropship meme-tee store, +86 phone, 14k SKUs
        "sithimy",  # Vietnamese cross-border grey-market reseller of US brands
    }
)

# Cheap-but-real "value" / fast-fashion brands: low quality + low ethics, but they
# ship the actual (if flimsy) item, so they're NOT scams. Eura SHOULD know them and
# may recommend them — ONLY when the user signals budget / fast-fashion preference /
# low-stakes function — with an honest caveat (see brand_graph_research caveat text),
# never as a taste vouch. Formerly mis-listed as dropship/junk; reclassified per the
# 2026-06-11 brand-safety policy. Matched like the scam list (name fragment).
# NOTE (CD Pass A): SHEIN was moved OUT of value -> LOW_CREDIBILITY_* below. Eura should
# never surface it (a stylist wouldn't recommend Shein), so it demotes, not caveats.
VALUE_BRANDS: frozenset[str] = frozenset(
    {
        "romwe",
        "zaful",
        "cider",
        "dresslily",
        "rosewe",
        "rotita",
        "newchic",
        "milanoo",
        "ericdress",
        "yesstyle",
    }
)

# Value-brand hosts (so a product URL host also classifies as value, not junk).
VALUE_DOMAINS: frozenset[str] = frozenset(
    {
        "romwe.com",
        "zaful.com",
        "shopcider.com",
        "yesstyle.com",
    }
)

# LOW-CREDIBILITY sources (CD Pass A): the shared tier promoted from recommend.py so BOTH
# the feed (engine._retailer_rank) and the shop (recommend._is_low_credibility) use ONE
# definition. DEMOTED below any recognized retailer, NEVER dropped (they may be the only
# result). Distinct from VALUE_BRANDS (cheap-but-real, caveat-recommendable) and from
# KNOWN_DROPSHIP (outright scams, floor-dropped): these are real-but-untrusted retailers a
# stylist wouldn't vouch. SHEIN lives here now, not in value. Matched by name fragment on
# the feed (_matches_name_set) and by exact/prefix on the shop (recommend._is_low_credibility)
# — one set, each surface keeps its own matcher.
LOW_CREDIBILITY_NAMES: frozenset[str] = frozenset(
    {
        "mensusa",
        "mensusa products",
        "contempo suits",
        "cali clothing",
        "fashion nova",
        "temu",
        "shein",
        "wish",
        "aliexpress",
        "dhgate",
        # R4 Pass A (7b), Marcus's rulings. Real storefronts with real product intent, but not
        # sources a stylist vouches — which is what this tier means. Single tokens, each verified
        # unable to occur in menswear copy. "ananke" is NOT here: see _SOURCE_ONLY_LOW_CREDIBILITY.
        "pillarsusa",  # small Chicago streetwear label
        "indigo1995",  # real selvedge product, Chinese fulfilment, not vouchable
        "shihiko",  # small US anime-inspired streetwear
        "overnightonsat",  # tiny designer label, sub-1K following, unverifiable
        # ---------------------------------------------------------------------------------
        # R6 C5 — the R5-validation merchant sweep (board id 2, mapping ratified at board id 6
        # ruling 3). Forty names, four groups, one tier.
        #
        # READ THE TIER'S CONSEQUENCE BEFORE ADDING TO THIS LIST. `low_credibility` is DROPPED
        # under the ship config, not demoted: `engine.SHIP` sets drop_low_credibility=True and
        # `_apply_source_quality` applies it WITHOUT a floor, deliberately — "a floor here would
        # re-admit SHEIN in the only situation the ruling was written about". So every name below
        # is removed from the pool in production rather than sunk in it.
        # ---------------------------------------------------------------------------------
        # GROUP A — blank/wholesale/promotional. Real goods, real storefronts, not a source a
        # stylist vouches, which is exactly what this tier means.
        "aviva wholesale",
        "independent trading company",
        "tfashion mart",
        "ai fashion mart",
        "2nd to none",
        "league outfitters",
        "all american clothing co",
        "shaka wear",
        # BGX Step 0 §3 — THE BRAND, NOT ANOTHER MERCHANT. C5 swept the merchants and the blanks
        # kept shipping: three of the four storefronts serving Pro Club on disk (2nd To None,
        # TFashion Mart, AI Fashion Mart) are ALREADY in this list, and the fourth — "BROTHERS" —
        # is not, because each new merchant is a new row. Naming the brand catches it from all
        # four and from the fifth nobody has seen yet, which is the whack-a-mole break.
        #
        # MEASURED against all 528 distinct cards on disk: "pro club" hits 6, every one of them a
        # genuine Pro Club blank, zero title collisions. "proclub" hits 0 and is spelling
        # insurance — it cannot occur in menswear copy.
        #
        # "brothers" WAS CONSIDERED AND REJECTED, and this is the reason, recorded so nobody adds
        # the merchant later: it hits 2 cards, and one is "Brooks Brothers Men's Braided Cotton
        # Belt" from source "Brooks Brothers". `_matches_name_set` whole-word matches a single
        # token and this tier DROPS, so adding the storefront that served the blank would have
        # silently deleted Brooks Brothers from every feed. Guarded by a test.
        "pro club",
        "proclub",
        # "gildan" is the definitional blank. It is on disk once, served BY Aviva Wholesale, which
        # is already caught one row up — and that is exactly the argument for the brand-level
        # entry rather than against it: the merchant catch does not survive a new merchant.
        # 0 of 528 title collisions. "hanes" is NOT here — see `_SOURCE_ONLY_LOW_CREDIBILITY`.
        "gildan",
        # "the hat pros inc." NORMALISED. `_matches_name_set` runs `_alnum_phrase` over the FIELD
        # and not over the NAME, so a name carrying punctuation can never match anything. Verified
        # against the matcher: 'the hat pros inc.' -> False, 'the hat pros' -> True.
        "the hat pros",
        "east american sports llc",
        "valetpress",
        "superline",
        "ridge and river",
        # GROUP C — no-name / marketplace-tier / dropship. "red ribbon" is NOT here: it is a
        # plausible garment-title phrase ("Wool Overcoat with Red Ribbon Trim") and lives in
        # `_SOURCE_ONLY_LOW_CREDIBILITY` below.
        "dubinik",
        "india ethnicity",
        "fioboc",
        "talentless",
        "renova fashion",
        "atorie",
        "martin valen",
        "aldridge and hart",
        "babylon leather",
        "cove usa",
        "monvaline",
        "justfab",
        # GROUP E — western/workwear retailers. "nrs" is NOT here for the same reason as
        # "red ribbon": a three-letter whole-word token that fires on "NRS Ranch Work Shirt".
        "work world",
        "workwear warehouse",
        "boot country",
        "country view western store",
        "irvine tack and western wear",
        "prineville mens wear",
        # GROUP E — unverifiable unknowns.
        "the cabot shop",
        "the bear mountain",
        "coontail",
        "archery close",
        "superette",
        "less 17",
        "108warehouse",
        "uniforum",
        "transports llc",
    }
)
# Low-credibility hosts (so a product URL host also classifies as low_credibility). temu/
# wish/aliexpress/dhgate already resolve to "junk" via JUNK_DOMAINS (a stronger penalty),
# so only shein.com — moved off VALUE_DOMAINS — needs a host entry here.
# R4 Pass A (7b): the merchants Marcus ruled low_credibility are named by their domains, so they
# get the host belt as well as the name token above.
# R6 C5: three of the swept merchants are named by CD as bare DOMAINS. They belong here rather than
# in the NAME set above for a mechanical reason, not a stylistic one — a name containing dots can
# never match a field that `_alnum_phrase` has already stripped them from, so 'fas-bee.com' as a
# NAME entry would be dead on arrival while looking perfectly applied.
LOW_CREDIBILITY_DOMAINS: frozenset[str] = frozenset(
    {
        "shein.com",
        "pillarsusa.com",
        "indigo1995.com",
        "overnightonsat.com",
        "bigtopshirtshop.com",  # Group A
        "fas-bee.com",  # Group C
        "outbacktrading.com",  # Group E western
    }
)

# Low-credibility merchants matched ONLY on the source field — the `_SOURCE_ONLY_*` treatment the
# GOAT / sierra / target / reversible entries already document. "Ananke" is a Greek word (necessity,
# and a moon of Jupiter); as a NAME-set token it would whole-word match any product copy that used
# it, and unlike those precedents this tier now DROPS under the shipping config, so a false match
# removes the product outright instead of merely demoting it.
#
# R6 C5 adds two on the same reasoning, and the reasoning is sharper here than for "ananke" because
# both were measured firing on constructed menswear copy rather than merely being suspected:
#
#     'red ribbon' vs "Wool Overcoat with Red Ribbon Trim"   -> would have matched
#     'nrs'        vs "NRS Ranch Work Shirt"                 -> would have matched
#
# Across the 520 distinct cards on disk neither fires on a title today, so this is a guard against
# a hazard rather than a fix for an observed break — cheap insurance on a tier that DROPS.
#
# NOTE ON `nrs`: board id 6 ruling 3 states in passing that "true classic, steel city, and nrs are
# in the deferred DTC set". The first two are; `nrs` is in the western/workwear group, which the
# same ruling sends to `low_credibility`. So it ships, and it needs this treatment.
#
# BGX Step 0 — `hanes` lands HERE rather than in the NAME set, and the collision is a corporate
# one rather than a linguistic one. HANES OWNS CHAMPION, and `champion` is one of the 28 routable
# GID brands in the graph — so the tier-1 fix in this same branch promotes it to a Catalog-served
# brand. A NAME-set entry matches over source, brand, domain AND title, so a product titled
# "Champion Powerblend Fleece by Hanes" would classify low_credibility and DROP: the graph brand
# deleted from the feed in order to catch the blank. Source-only keeps the blank-tee merchant
# tiered and leaves the licensed product alone.
# MEASURED: "hanes" hits 0 of 528 cards on disk, so this is prospective, same standing as the two
# above. The hole it leaves is deliberate — a Hanes product sold through a merchant whose source
# field does not say Hanes stays in the pool. That is the price of not dropping Champion.
_SOURCE_ONLY_LOW_CREDIBILITY: frozenset[str] = frozenset({"ananke", "red ribbon", "nrs", "hanes"})

# RESALE splits into two tiers (CD #240). JUNK resale = random-reseller P2P: no
# authentication, variable quality, no affiliate path — floor-backed DROPPED (the #216/#237
# junk, e.g. Todd Snyder via eBay). CURATED resale = authenticated / quality-controlled
# marketplaces — DEMOTED below authorized retailers but KEPT: this is where Eura's target
# user actually shops (Grailed, The RealReal); blanket-dropping conflicts with taste≠budget
# (schema rule #18). Each tier has a DOMAIN set (host match) AND a NAME set (merchant display
# name), because live SerpAPI gives `source` as a display name ("eBay - discount-gifts") and
# `product_url` as a Google-Shopping redirect — the real host is never visible, so a
# domain-only check misses everything (the #237 looks bug). Name-matching mirrors the
# is_value_brand / is_known_dropship machinery.
# whatnot / reversible / loopi added R2 Pass A — all three shipped into R1 validation feeds as
# `unclassified` (live-selling auction, resale marketplace, UK secondhand consignment respectively).
# messinahembry (vintage/used — a $4.96 "Puma" in Dev's R1 feed) and arvadasurplus (military
# surplus, not a fashion source) added on CD's tiering call.
JUNK_RESALE_DOMAINS: frozenset[str] = frozenset(
    {
        "ebay.com",
        "ebay.co.uk",
        "poshmark.com",
        "mercari.com",
        "depop.com",
        "vinted.com",
        "whatnot.com",
        "reversible.com",
        "loopi.com",
        "messinahembry.com",
        "arvadasurplus.com",
        # R6 C5 (board id 6 ruling 3) — GREY-MARKET WATCH DEALERS. Ruling 4 of board id 2: demote
        # the merchants; the category question (investment pieces read as literal investment goods)
        # is a need-gen fix and is NOT addressed here. Domains rather than names because CD names
        # them as domains and a dotted NAME entry cannot match — see LOW_CREDIBILITY_DOMAINS.
        "jomashop.com",
        "reussprivate.li",
    }
)
# "reversible" is deliberately ABSENT here — see _SOURCE_ONLY_JUNK_RESALE below. "whatnot" and
# "loopi" are safe as NAME tokens: neither occurs as a whole word in a garment title or brand.
# ("whatnot" is an English word — a small shelf — but not menswear vocabulary.)
#
# "arvada" is the single token, not the phrase "arvada surplus": R1 renders this merchant's brand
# as "Arvada Army Navy Surplus", and multi-word entries match as a CONTIGUOUS phrase, so
# "arvada surplus" would miss it. The bare town name cannot occur in a garment title.
# "messina hembry" stays a PHRASE — "messina" alone is an Italian city and a plausible brand.
JUNK_RESALE_NAMES: frozenset[str] = frozenset(
    {
        "ebay",
        "poshmark",
        "mercari",
        "depop",
        "vinted",
        "whatnot",
        "loopi",
        "arvada",
        "messina hembry",
        # R6 C5 — GROUP B, the half of it that is random-reseller P2P rather than authenticated
        # marketplace. Board id 2's policy rulings 1 and 2 are what put these here rather than in
        # CURATED_RESALE: marked-up resale of IN-PRODUCTION goods is a trust violation ("a $145
        # Uniqlo AIRism tee"), and factory seconds are worse than resale. Both are floor-dropped.
        #
        # `kon nichiwa mart` and `fantasia moda` are the two merchants behind R6 C4's unreadable
        # titles — the Japanese Patagonia chino and the Italian Timberland listing. Tiering them
        # out reduces that class at the source; it does not replace C4, because a new merchant of
        # the same kind will surface and the display rule is what catches it then.
        "shop lindas stuff",
        "snagged and bagged",
        "walk into fashion",
        "kmluxury",
        "rubbersoled",
        "kon nichiwa mart",
        "fantasia moda",
        # `berkeley supply` MOVED HERE from CURATED_RESALE (board id 10, ruling 2). Board id 6 first
        # tiered it as authenticated resale; its actual inventory settled the question. All three of
        # its cards across the R5 arcs are FACTORY SECONDS —
        #     "Red Wing Seconds - Heritage - 875D-WIDTH - CLASSIC MOC MEN'S 6-INCH BOOT"
        #     "Red Wing Seconds - IRON RANGER MEN'S 6-INCH BOOT IN COPPER ROUGH & TOUGH"
        # — which is precisely what policy ruling 2 of board id 2 was written about: "B-grade stock
        # as a recommendation is worse than resale." Worse than resale cannot also mean the
        # authenticated-resale treatment, which KEEPS the merchant in the feed.
        "berkeley supply",
    }
)

# Junk-resale merchants matched ONLY on the source field — never via the (source, brand, title)
# name matcher — because the token is a common garment DESCRIPTOR. "Reversible" (the resale
# marketplace) vs "Reversible Bomber Jacket" / "Reversible Leather Belt" / "Reversible Down Vest",
# all real R1 products from Huckberry, Todd Snyder and Uniqlo. A NAME-set entry would whole-word
# match those titles and HARD-DROP them from the feed. Same hazard as GOAT, opposite tier.
#
# Unlike _SOURCE_ONLY_CURATED_RESALE this matches NORMALIZED (lowercase + " - " prefix), reusing
# the shape of recommend._is_low_credibility, so "reversible" / "REVERSIBLE" / "Reversible - Seller"
# all land. Still source-field-only, so product titles remain untouched.
_SOURCE_ONLY_JUNK_RESALE: frozenset[str] = frozenset({"reversible"})

# StockX + GOAT added Problem 8 R2 (authenticated sneaker/streetwear consignment — curated,
# not junk). GOAT is kept OUT of CURATED_RESALE_NAMES: a bare "goat" merchant-name token would
# false-match product titles ("Goat Suede Chelsea Boot", "GOAT Edition"). goat.com stays here as
# a belt (in case SerpAPI ever exposes the real host), but recognition actually happens via the
# exact source-field override (`_SOURCE_ONLY_CURATED_RESALE`) — live SerpAPI only ever gives
# source="GOAT" behind a Google redirect. Social Status is NOT here — it sells new releases at
# retail, so flagging it as resale would mislabel new stock.
# snkrdunk (SNKRDUNK — authenticated JP sneaker/streetwear marketplace) added CD Pass A, the
# sibling of the StockX/GOAT gap. Unlike "goat", the "snkrdunk" token can't collide with a
# product title, so it's safe in the NAME set (no _SOURCE_ONLY override needed).
# marrkt (curated pre-owned menswear) added R2 Pass A on CD's call — same class as Grailed /
# Vestiaire. R1 renders its brand field as "Marrkt", so the NAME token is what actually fires;
# the token can't collide with a garment title.
CURATED_RESALE_DOMAINS: frozenset[str] = frozenset(
    {
        "grailed.com",
        "therealreal.com",
        "vestiairecollective.com",
        "thredup.com",
        "stockx.com",
        "goat.com",
        "snkrdunk.com",
        "marrkt.com",
        "sneakinpeace.com",
    }
)
# "sneak in peace" added R4 Pass A (7b) — authenticated sneaker consignment, the StockX / GOAT /
# SNKRDUNK sibling, not P2P junk. A contiguous three-word phrase, so it cannot over-match.
CURATED_RESALE_NAMES: frozenset[str] = frozenset(
    {
        "grailed",
        "realreal",
        "vestiaire",
        "thredup",
        "stockx",
        "snkrdunk",
        "marrkt",
        "sneak in peace",
        # R6 C5 — GROUP B, the AUTHENTICATED half. Demoted below an authorised retailer and KEPT,
        # which is the distinction CD #240 created this tier to hold. `stockx` and `marrkt` were
        # already here and ruling 3 says leave them as-is; that they were already classified this
        # way is a small independent confirmation that the split is drawn in the right place.
        #
        # `berkeley supply` was here in the first draft and MOVED to JUNK_RESALE at board id 10 —
        # its inventory is factory seconds, not authenticated pre-owned. The distinction this tier
        # holds is about what the merchant SELLS, not how well it sells it.
        "hypeselection",
    }
)
# Curated-resale merchants matched ONLY as an exact, case-sensitive source-field value — never
# via the (source, brand, title) name matcher — because the token collides with product-title
# words. "GOAT" (the sneaker marketplace) vs "goat" (leather/animal in a title). See P8 polish.
_SOURCE_ONLY_CURATED_RESALE: frozenset[str] = frozenset({"GOAT"})

# OFF-PRICE and MASS/DEPARTMENT (R3 Pass B, Step 15 / Problem 10). Neither had ANY representation
# before this: `classify_source` returned `unclassified` for Nordstrom Rack, Kohl's, Macy's and Old
# Navy, and `unclassified` is rank 0 — the same rank as taylorstitch.com. That is the whole of
# Problem 10. Outlet had a
# half-representation: a `\b(factory|outlet)\b` regex applied to the SOURCE string inside
# `_retailer_rank`, which caught "Gap Factory" and nothing else ("Rack" is not "outlet").
#
# Three separate tiers, not one bucket, because they are different merchant classes and the
# validation protocol's `tier_share_<tier>` metric reads `classify_source` directly — folding them
# together would make the demote unmeasurable at exactly the granularity the protocol asks for.
#
# DEMOTED, never dropped (Marcus D1): a stylist doesn't LEAD with Kohl's, but a budget-constrained
# user must still be able to reach quality product. The demotion LIFTS when the user's ceiling sits
# below the brand's entry price — see `engine._retailer_rank`.
#
# NOTE: `walmart` deliberately stays in MARKETPLACE_NAMES. It already classifies there, and
# silently moving a shipped classification is a separate call for Marcus, not a fold-in here.
OFF_PRICE_NAMES: frozenset[str] = frozenset(
    {
        "nordstrom rack",
        "tj maxx",
        "tjmaxx",
        "marshalls",
        "saks off 5th",
        "saks off fifth",
        "rue la la",
        "nordstromrack",
    }
)
# "sierra" is SOURCE-FIELD ONLY — Sierra Designs is a real outdoor brand, so a NAME-set entry would
# whole-word match "Sierra Designs Tent" and file a legitimate product as off-price. Same hazard and
# same remedy as `_SOURCE_ONLY_CURATED_RESALE` ("GOAT" vs "goat").
_SOURCE_ONLY_OFF_PRICE: frozenset[str] = frozenset({"sierra"})
OFF_PRICE_DOMAINS: frozenset[str] = frozenset(
    {
        "nordstromrack.com",
        "tjmaxx.com",
        "marshalls.com",
        "sierra.com",
        "saksoff5th.com",
        "ruelala.com",
    }
)

# Mass / department. BOTH spellings of every possessive name are listed, and that is not
# redundancy: `_alnum_phrase` collapses non-alphanumerics to a SPACE, so "Kohl's" normalizes to
# "kohl s" — two tokens — while a source rendered "Kohls" normalizes to one. An entry for only the
# apostrophe-free form silently misses every SerpAPI row that spells it with the apostrophe, which
# is most of them. The two-token forms match as contiguous phrases, so they cannot over-match.
MASS_NAMES: frozenset[str] = frozenset(
    {
        "kohls",
        "kohl s",
        "macys",
        "macy s",
        "old navy",
        "dillards",
        "dillard s",
        "dicks sporting goods",
        "dick s sporting goods",
        "sams club",
        "sam s club",
        "jcpenney",
        "costco",
        "belk",
        # --- R4 Pass A (7b), Marcus's mass rulings ------------------------------------------
        # Department stores. NORDSTROM IS A LIVE BEHAVIOUR CHANGE: it classified `unclassified` (rank 0,
        # level with taylorstitch.com) and appears six times across the reports on disk. It moves
        # because Bloomingdale's sits at the same altitude and tiering one without the other is an
        # inconsistency nobody would be able to explain later. "Nordstrom Rack" is unaffected —
        # OFF_PRICE is checked before MASS in both classify_domain and classify_source.
        "nordstrom",
        "bloomingdales",
        "bloomingdale s",
        # Big-box sporting goods — the dicks-sporting-goods class already above.
        # "academy sports" and NOT "academy sports and outdoors": the live source string renders as
        # "Academy Sports + Outdoors", which `_alnum_phrase` reduces to "academy sports outdoors",
        # so the longer phrase would never match the merchant it names.
        "academy sports",
        "scheels",
        "dressinn",
        # Non-fashion and trade supply. They carry apparel; they are not a stylist source.
        "tractor supply",
        "midwayusa",
        "the workwear store",
        "purpose built home of the trades",
        # Brand-direct, at mass altitude.
        "duluth trading",
        "florsheim",
    }
)
# "target" is SOURCE-FIELD ONLY, for the same reason as "sierra": it is an ordinary English word
# that appears in product copy, and the brand graph carries `target_goodfellow` whose full name
# contains it. A NAME-set entry would file Goodfellow & Co product as mass on the BRAND field.
# "aldo" joins it R4 Pass A (7b) for the identical reason: ALDO is a mall footwear chain AND a
# common given name (Aldo Gucci, Aldo Rossi), so a NAME-set token would file a legitimate product
# as mass on the brand or title field.
_SOURCE_ONLY_MASS: frozenset[str] = frozenset({"target", "aldo", "aldo shoes"})
MASS_DOMAINS: frozenset[str] = frozenset(
    {
        "aldoshoes.com",
        "nordstrom.com",
        "bloomingdales.com",
        "academy.com",
        "scheels.com",
        "dressinn.com",
        "tractorsupply.com",
        "midwayusa.com",
        "duluthtrading.com",
        "florsheim.com",
        "kohls.com",
        "macys.com",
        "oldnavy.gap.com",
        "oldnavy.com",
        "dillards.com",
        "dickssportinggoods.com",
        "samsclub.com",
        "target.com",
        "jcpenney.com",
        "costco.com",
        "belk.com",
    }
)

# Outlet / factory lines. Promoted from the rank-time regex to a real tier so it is visible to
# `tier_share_<tier>` like everything else; `_OUTLET_RE` survives in the engine as the fallback for
# the arbitrary "<Brand> Factory" strings no name set can enumerate.
OUTLET_NAMES: frozenset[str] = frozenset(
    {
        "gap factory",
        "banana republic factory",
        "j crew factory",
        "jcrew factory",
        "nike factory store",
        "adidas outlet",
    }
)
OUTLET_DOMAINS: frozenset[str] = frozenset(
    {
        "gapfactory.com",
        "bananarepublicfactory.gapfactory.com",
        "factory.jcrew.com",
    }
)

# Marketplaces that are not junk per se but mix first- and third-party sellers, so a hit
# there is "uncertain provenance" rather than clean — DEMOTED, not dropped. Pure P2P resale
# lives in the JUNK/CURATED_RESALE sets above; what remains is mixed 1st/3rd-party where the
# brand-direct or a legit retailer is common. NAME set added (CD #240 Q2) for the same
# display-name blind spot.
# lyst + simon added R2 Pass A: aggregators, not retailers — the user lands on an interstitial,
# not the store. `simon.com` covers shop.simon.com via classify_domain's parent-suffix walk, and
# is domain-ONLY: a bare "simon" name token would whole-word match the brand Simon Miller.
MARKETPLACE_DOMAINS: frozenset[str] = frozenset(
    {
        "etsy.com",
        "amazon.com",
        "amazon.co.uk",
        "walmart.com",
        "lyst.com",
        "simon.com",
        "editorialist.com",
    }
)
# "editorialist" added R4 Pass A (board id 37) — the 38th merchant, ruled after the other 37: an
# editorial / affiliate interstitial, so the user lands on a write-up rather than the store. Same
# class as lyst. A safe NAME token: it cannot occur as a whole word in a garment title or brand.
MARKETPLACE_NAMES: frozenset[str] = frozenset({"amazon", "walmart", "etsy", "lyst", "editorialist"})

# THIN STOREFRONTS — a demote tier, not a junk tier, and the distinction is the whole point.
#
# These are real merchants selling real product. They are not scams, not dropshippers, not
# resale: `827 Outpost` ships an actual work boot and a buyer who orders one receives one. What
# they are is SHALLOW — a handful of SKUs, no editorial position, no reason for a stylist to
# lead with them over the brand's own store or a real retailer. "Eura is a friend who went to
# fashion school"; a friend who went to fashion school does not open with 827 Outpost.
#
# WHY THIS SET EXISTS AT ALL. The brand-provenance audit (2026-08-27) measured what actually
# leaks through the gaps in the brand gate today, and it has its own concentration: `827 Outpost`
# appeared in 3 of 6 personas and is 12.5% of LOOK cards — tied for the most-shown brand on the
# half of the feed that has no brand cap at all. So widening retrieval without this makes the
# visible result MORE 827 Outpost rather than more Schott. It ships with the widening, not after.
#
# WHY AN AUTHORED SET AND NOT A HEURISTIC, stated because the heuristics were tried and rejected:
#   - "seller name != product brand" demotes Hanks Belts (title "The Canyon", source
#     "Hanks Belts") — a legitimate first-party US leather maker. False flag.
#   - "not first-party and not a known retailer and not on the graph" is the definition of every
#     good off-graph brand-direct store, which is exactly the population the widening exists to
#     admit. It would cancel the change it ships alongside.
# There is no catalogue-depth signal on a single product row, and `guard.py`'s calibration
# discipline applies with full force: a false flag silently sinks a good product and nothing
# downstream can tell it from a brand having no stock. So this stays an authored, human-vouched
# name set — the same shape as every other classification in this file — seeded from measured
# offenders. The MECHANISM is the deliverable; the list grows one vouched row at a time.
THIN_STOREFRONT_NAMES: frozenset[str] = frozenset(
    {
        # Measured in the 2026-08-27 audit, six live drops across six personas.
        "827 outpost",
        "boot country",
        "boot country work",
        "king welt",
        "renova fashion",
        "the bear mountain",
        "milwaukee boot company",
        "bellvari leather inc",
        "hidden white",
        "martin valen",
    }
)


def is_thin_storefront(*fields: str) -> bool:
    """True when this listing's seller is an authored thin storefront.

    Separate from `classify_source` ON PURPOSE. That function answers "is this source
    trustworthy" and feeds `junk_rate` and `legitimacy`; folding shallowness into it would
    degrade two axes that are load-bearing for scam and P2P handling to express a merchandising
    preference. Thin is a RANK question, so it gets its own predicate and its own tier in
    `engine._retailer_rank`.
    """
    return _matches_name_set(tuple(f or "" for f in fields), THIN_STOREFRONT_NAMES)


# Substrings that signal an affiliate-wrapped / tracked link. Used by the link
# axis to check whether monetization is in place. Phase 1 (pre-wrapper) expects
# most links to be UNwrapped — that gap is exactly what the axis surfaces.
_AFFILIATE_SIGNALS: tuple[str, ...] = (
    "go.skimresources.com",
    "redirect.viglink.com",
    "go.sovrn.com",
    "prf.hn",  # Impact / Partnerize
    "awin1.com",
    "shareasale.com",
    "click.linksynergy.com",  # Rakuten
    "anrdoezrs.net",  # CJ
    "dpbolvw.net",  # CJ
    "/aff",
    "utm_medium=affiliate",
    "irclickid=",
    "ranmid=",
    "tag=",  # Amazon associates style
)

_CURRENCY_SYMBOLS: dict[str, str] = {
    "$": "USD",
    "£": "GBP",
    "€": "EUR",
    "¥": "JPY",
}

_PRICE_RE = re.compile(r"([£$€¥])?\s*([\d,]+(?:\.\d{1,2})?)")


def domain_of(url: str) -> str:
    """Return the registrable-ish host of a URL, lowercased, www-stripped.
    Best-effort: returns '' for blank/garbage input."""
    if not isinstance(url, str) or not url.strip():
        return ""
    parsed = urlparse(url if "://" in url else f"http://{url}")
    host = (parsed.netloc or "").lower().strip()
    if host.startswith("www."):
        host = host[4:]
    # Drop a port if present.
    return host.split(":", 1)[0]


def classify_domain(domain_or_url: str) -> str:
    """Classify a result's source by DOMAIN as 'junk', 'low_credibility', 'value',
    'junk_resale', 'curated_resale', 'outlet', 'off_price', 'mass', 'marketplace', or
    'unclassified'.

    'value' = cheap-but-real fast-fashion (Romwe/Zaful): real goods, low quality —
    recommendable with a caveat, NOT junk. 'low_credibility' = real-but-untrusted retailer
    (MensUSA/SHEIN): demoted below any recognized source, never dropped. 'junk_resale' =
    random-reseller P2P (eBay/Poshmark): floor-dropped. 'curated_resale' = authenticated
    marketplace (Grailed/The RealReal): demoted, kept.

    'unclassified' means "NOTHING RECOGNISED THIS MERCHANT" — not "vetted retailer", and not
    "fine". It was called `ok` until board 102, and that name was actively misleading: it is the
    FALLTHROUGH, so a shop nobody has ever heard of reads identically to Taylor Stitch. Measured on
    the women's ungated counterfactual (board 97): 30 of 30 results were `ok`, including VICI,
    ShopPromesa and Impressions Online Boutique. The rename is load-bearing rather than cosmetic —
    a source-quality-filtered fallback cannot be built while the quality signal's default answer
    reads as approval.

    Domain-only; use `classify_source` to also catch display names.
    """
    host = domain_of(domain_or_url) or (domain_or_url or "").lower().strip()
    if not host:
        return "unclassified"
    # Match on the host and any parent domain (sub.aliexpress.com -> aliexpress.com).
    parts = host.split(".")
    for i in range(len(parts) - 1):
        candidate = ".".join(parts[i:])
        if candidate in JUNK_DOMAINS:
            return "junk"
        # low_credibility BEFORE value so a low-cred host never escapes via a value match
        # (kept consistent with classify_source's name ordering — CD Pass A).
        if candidate in LOW_CREDIBILITY_DOMAINS:
            return "low_credibility"
        if candidate in VALUE_DOMAINS:
            return "value"
        if candidate in JUNK_RESALE_DOMAINS:
            return "junk_resale"
        if candidate in CURATED_RESALE_DOMAINS:
            return "curated_resale"
        # R3 Pass B (Step 15). Before MARKETPLACE so a discount host that is also a marketplace
        # host resolves to the more specific tier; after the resale/junk checks, which are stronger
        # signals about provenance than a price posture is.
        if candidate in OUTLET_DOMAINS:
            return "outlet"
        if candidate in OFF_PRICE_DOMAINS:
            return "off_price"
        if candidate in MASS_DOMAINS:
            return "mass"
        if candidate in MARKETPLACE_DOMAINS:
            return "marketplace"
    return "unclassified"


def classify_source(source: str = "", product_url: str = "", brand: str = "", title: str = "") -> str:
    """The authoritative source tier, combining DOMAIN and merchant-NAME signals (CD #240).

    Live SerpAPI gives `source` as a merchant display name and `product_url` as a Google
    redirect, so a domain-only check misses resale/marketplace entirely (#237). This checks
    the source host, then the URL host, then falls back to display-name matching over
    (source, brand, title) — the same `_matches_name_set` machinery `is_value_brand` uses.
    Returns one of: 'junk', 'junk_resale', 'curated_resale', 'low_credibility', 'value',
    'outlet', 'off_price', 'mass', 'marketplace', 'unclassified'.
    Known-scam storefronts stay a separate hard override (`is_known_dropship`), not here.
    """
    # Source-field-ONLY overrides. Some resale merchants can't go in the NAME set because the
    # token also appears in product titles — "GOAT" the marketplace vs "goat" leather;
    # "Reversible" the marketplace vs a reversible jacket. Live SerpAPI never exposes their real
    # host (the product_url is a Google-Shopping redirect), so the domain belt below never fires;
    # these source-field matches are what actually recognize such a listing, with no title risk.
    #
    # JUNK is checked FIRST: the two sets are disjoint today, so ordering can't change any
    # verdict, but a hard DROP must outrank a mere DEMOTE if they ever overlap.
    # R4 Pass A (7b) — a KNOWN_DROPSHIP storefront now reports its tier instead of `unclassified`.
    # It was always hard-dropped by `_is_scam`, but `classify_source` is what `tier_share_<tier>`
    # and `_retailer_rank` read, so a scam storefront ranked level with taylorstitch.com in any
    # config where the legitimacy filter did not run, and never appeared in a tier histogram. The
    # drop behaviour is unchanged; only its visibility is.
    if is_known_dropship(source, brand, title):
        return "junk"
    if _matches_source_only(source, _SOURCE_ONLY_JUNK_RESALE):
        return "junk_resale"
    # R4 Pass A (7b) — before the demoting source-only checks below, because low_credibility DROPS
    # under the shipping config (7a) and a dropping tier must outrank a demoting one where both
    # could match. The sets are disjoint today; the ordering is for the day they are not.
    if _matches_source_only(source, _SOURCE_ONLY_LOW_CREDIBILITY):
        return "low_credibility"
    if (source or "").strip() in _SOURCE_ONLY_CURATED_RESALE:
        return "curated_resale"
    # R3 Pass B (Step 15) — "Sierra"/"Target" as MERCHANTS, never as words in a brand or title.
    if _matches_source_only(source, _SOURCE_ONLY_OFF_PRICE):
        return "off_price"
    if _matches_source_only(source, _SOURCE_ONLY_MASS):
        return "mass"
    verdict = classify_domain(source)
    if verdict == "unclassified":
        verdict = classify_domain(product_url)
    if verdict != "unclassified":
        return verdict
    # Domain gave nothing (display-name source + redirect URL) — match the merchant name.
    fields = (source, brand, title)
    if _matches_name_set(fields, JUNK_RESALE_NAMES):
        return "junk_resale"
    if _matches_name_set(fields, CURATED_RESALE_NAMES):
        return "curated_resale"
    # low_credibility BEFORE value (a low-cred merchant must never read as caveat-recommendable
    # value) — mirrors the classify_domain ordering above (CD Pass A).
    if _matches_name_set(fields, LOW_CREDIBILITY_NAMES):
        return "low_credibility"
    if is_value_brand(*fields):
        return "value"
    # R3 Pass B (Step 15) — before marketplace, mirroring the classify_domain ordering above.
    if _matches_name_set(fields, OUTLET_NAMES):
        return "outlet"
    if _matches_name_set(fields, OFF_PRICE_NAMES):
        return "off_price"
    if _matches_name_set(fields, MASS_NAMES):
        return "mass"
    if _matches_name_set(fields, MARKETPLACE_NAMES):
        return "marketplace"
    return "unclassified"


def _alnum_phrase(text: str) -> str:
    """Lowercase, collapse non-alphanumerics to single spaces: 'Suits-Outlets!'
    and 'suits outlets' both reduce to 'suits outlets'. Used for blocklist match."""
    if not isinstance(text, str):
        return ""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _matches_name_set(fields: tuple[str, ...], names: frozenset[str]) -> bool:
    """True if any field (source/brand/domain/title) contains a name from `names`.
    Single-token entries match whole-word (avoid accidental substrings); multi-word
    entries match as a contiguous phrase."""
    for raw in fields:
        phrase = _alnum_phrase(raw)
        if not phrase:
            continue
        tokens = set(phrase.split())
        for name in names:
            if " " in name:
                if name in phrase:
                    return True
            elif name in tokens:
                return True
    return False


# R4 Pass C (C0). Names that are ORDINARY ENGLISH WORDS in product copy, and so must never be
# matched against a TITLE however they were authored.
#
# `rejection_lexicon` documents this class and names `gap` as the reason its `source_only` mode
# exists — "Brand names that are ordinary English words — gap, cos, next — are whole words in real
# product copy ('Anti-Gap Waistband Chino')". The mode is nevertheless a per-ROW flag, and the one
# authored row (`fast fashion`) is `match: "any"` and lists `gap` among sixteen names. Measured on
# real product copy, Richard's fast-fashion rejection was deleting:
#
#     Bonobos    "Anti-Gap Waistband Stretch Chino"     <- brand_gate:701 names Bonobos the best
#     Lululemon  "ABC Pant No-Gap Waistband"               trouser fit for exactly his lane
#     Everlane   "The Gap-Free Oxford Shirt"
#
# The row cannot be authored out of this: one flag governs sixteen names, and flipping the whole row
# to `source_only` was measured LOSING the two shapes that matter most — "H&M Regular Fit Cotton Tee"
# sourced from Nordstrom and "Primark Essential Crew" from Google Shopping, where the brand field is
# empty and the name exists ONLY in the title. That is the hole `engine._apply_taste_sourcing`
# already records ("H&M was the ONLY item to survive a feed that rejected fast fashion").
#
# So the guard is per-NAME and lives in code, not in the founder-authored data: these names fall back
# to source+brand matching whatever the row says, and the other fifteen keep full matching. Same
# escape hatch, one level finer. The per-name `match` SCHEMA is the structural version and is
# Marcus's to rule on.
#
# DELIBERATELY SMALL. Only names measured to collide, not everything that could: an over-wide set
# silently under-enforces an authored rejection, which is the failure this whole pass exists to stop.
ORDINARY_ENGLISH_NAMES: frozenset[str] = frozenset({"gap", "cos", "next", "express", "everyday"})

# R4 Pass C (C1). Declared terms whose PLURAL and SINGULAR are different words in product copy, so
# the number-agreement widening below must not apply to them. They keep exact-form matching.
#
# This is a NARROWER guard than "never match a title", and the difference is the whole design. The
# terms below already enforce correctly on their exact form — `tight` drops "Tight Fit Jean" and is
# pinned doing so by R3 Pass B — so disabling them outright would REMOVE working enforcement to
# avoid a false positive that only the widening introduces. Fix the widening, keep the enforcement.
#
#     "Elevated Basics Merino Crew"  <- widening `basic` -> `basics` deletes this. And "elevated
#     "Premium Basics Oxford"           basics" is RICHARD'S STATED PREFERENCE: the same string is
#                                       a positive on one roster profile and, widened, a deletion
#                                       trigger on another. Un-widened, `basic` still drops
#                                       "The Basic Crew Tee" exactly as it does today.
#     "Never Boring Statement Coat"  <- caught by the negation guard, not by this set.
#
# `tight` is here for the same reason and one more: "tight knit" is a density claim, i.e. a quality
# signal, where Cole's rejection means CUT. That collision is PRE-EXISTING and unchanged by this
# pass — recorded so the next reader knows it was seen and left alone, not missed.
NO_NUMBER_WIDENING: frozenset[str] = frozenset({"basic", "boring", "tight"})

# Tokens that INVERT the attribute they sit next to. `_alnum_phrase` collapses hyphens to spaces, so
# "No-Gap", "Logo-Free" and "Non-Tight" all arrive as two tokens and are caught by position.
_NEGATION_BEFORE: frozenset[str] = frozenset(
    {"no", "non", "not", "never", "anti", "without", "zero", "beyond", "minus"}
)
_NEGATION_AFTER: frozenset[str] = frozenset({"free", "less"})


def matches_attribute(fields: tuple[str, ...], term: str, *, widen: bool = True) -> bool:
    """True if `term` names an attribute the product actually claims — declared-rejection matching.

    Two things `_matches_name_set` cannot do, and both were measured breaking real rejections.

    NUMBER AGREEMENT. Users declare the plural because that is how the sentence goes ("no logos",
    "no slim fits"); product copy uses the singular attributive ("Logo Hoodie", "Slim Fit Chino").
    Under exact-phrase matching the two never meet, so `engine._apply_taste_sourcing`'s literal
    attribute lane was a no-op on every form product titles actually use — the reason five of the
    roster's thirteen rejection terms enforced nothing while reporting themselves word-bounded.
    Measured before: `logos` missed "Box Logo Tee" and hit only "Big Logos Sweatshirt".

    NEGATION. Widening the match without this reproduces the `gap` trap one lane over: 7 of 8
    negation/compound cases false-dropped when number agreement was tried alone —
    "No-Logo Crew Neck", "Logo-Free Pima Tee", "Never Boring Statement Coat", "Non-Tight Relaxed
    Trouser". A product that advertises the ABSENCE of the thing is the single best match for
    someone who rejected it, and deleting it is the worst possible failure.

    Stemming is deliberately naive — strip one trailing `s`/`es`, accept either form back. It is not
    a lemmatizer and must not become one: the terms are user-declared attribute words, and an
    aggressive stem starts colliding across unrelated words with no way to see it happen.
    Multi-word terms match as a contiguous phrase, so "slim fits" needs "slim fit" adjacent and
    "fit" alone never fires.

    `widen=False` keeps the exact form and applies only the negation guard — for the handful of
    terms in `NO_NUMBER_WIDENING` whose plural is a different word in product copy. Negation
    handling is never optional: it is a strict improvement on every term.
    """
    phrase = _alnum_phrase(term)
    if not phrase:
        return False
    words = phrase.split()
    head, last = words[:-1], words[-1]
    if widen:
        stem = re.sub(r"(?:es|s)$", "", last) or last
        variants = {stem, stem + "s", stem + "es"}
    else:
        variants = {last}
    for raw in fields:
        tokens = _alnum_phrase(raw).split()
        for i, tok in enumerate(tokens):
            if tok not in variants:
                continue
            start = i - len(head)
            if head and (start < 0 or tokens[start:i] != head):
                continue
            if start > 0 and tokens[start - 1] in _NEGATION_BEFORE:
                continue
            if i + 1 < len(tokens) and tokens[i + 1] in _NEGATION_AFTER:
                continue
            return True
    return False


def _matches_source_only(source: str, names: frozenset[str]) -> bool:
    """True if the SOURCE field alone names a merchant in `names`. Case-insensitive, and
    tolerant of the seller suffix SerpAPI appends ("Reversible - discount-gifts" -> "reversible").
    Never looks at brand or title, so a merchant token that doubles as a garment descriptor
    ("reversible") can be blocked without touching legitimate products. Mirrors the exact/
    prefix-before-" - " matching in recommend._is_low_credibility. Never a substring match."""
    if not isinstance(source, str):
        return False
    norm = source.strip().lower()
    if not norm:
        return False
    return norm in names or norm.split(" - ", 1)[0].strip() in names


def is_known_dropship(*fields: str) -> bool:
    """True if any field names a KNOWN_DROPSHIP scam. Deterministic; the one hard
    legitimacy override (independent of the taste judge / LLM)."""
    return _matches_name_set(fields, KNOWN_DROPSHIP)


def is_value_brand(*fields: str) -> bool:
    """True if any field names a cheap-but-real VALUE / fast-fashion brand. Real
    goods, low quality — recommendable with a caveat, never a scam."""
    return _matches_name_set(fields, VALUE_BRANDS)


def is_low_credibility_brand(*fields: str) -> bool:
    """True if any field names a LOW-CREDIBILITY merchant (SHEIN, Fashion Nova,
    Temu...). Real-but-untrusted: a stylist wouldn't vouch. Sibling of
    is_value_brand / is_known_dropship, over LOW_CREDIBILITY_NAMES rather than a
    fourth set — one classification, three name matchers, same machinery.

    Name-set membership only; the feed's source-field matcher
    (recommend._is_low_credibility) is a separate surface with its own matcher, as
    the LOW_CREDIBILITY_NAMES comment notes. This one exists so the brand-intake
    judge can honour the same classification the feed already does."""
    return _matches_name_set(fields, LOW_CREDIBILITY_NAMES)


def is_affiliate_link(url: str) -> bool:
    """True if the URL looks affiliate-wrapped or carries tracking params."""
    if not isinstance(url, str) or not url:
        return False
    low = url.lower()
    return any(sig in low for sig in _AFFILIATE_SIGNALS)


def parse_price(raw: Any) -> tuple[float | None, str | None]:
    """Parse a price string ('$29.99', '£150', '1,299') into (amount, currency).

    Returns (None, None) when nothing numeric is found. Currency is inferred
    from a leading symbol only — SerpAPI rarely carries an ISO code inline.
    """
    if raw is None:
        return None, None
    if isinstance(raw, (int, float)):
        return float(raw), None
    if not isinstance(raw, str):
        return None, None
    m = _PRICE_RE.search(raw)
    if not m:
        return None, None
    symbol, number = m.group(1), m.group(2)
    try:
        amount = float(number.replace(",", ""))
    except ValueError:
        return None, None
    currency = _CURRENCY_SYMBOLS.get(symbol) if symbol else None
    return amount, currency


def normalize_tokens(text: str) -> str:
    """Lowercase + collapse whitespace for substring token checks."""
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text.lower()).strip()
