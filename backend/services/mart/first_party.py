"""Did Shopify actually reach the brand the user named, or just people reselling it?

Shopify Catalog is a catalog of Shopify MERCHANTS, not of retail. Measured on the brand graph,
57% of brands (90 of 156) are not on it at all — Uniqlo, H&M, Zara, Gap, J.Crew, Nike, Adidas,
Levi's, Patagonia, Arc'teryx, Ralph Lauren, Supreme. Ask for one by name and an ungated Catalog
search still returns plenty; it just returns other people's storefronts selling it. Measured live:

    "uniqlo pants"         12 rows,  7 sellers,  0 first-party   (shop-lindas-stuff, ydezbx-cm...)
    "nike sneakers"        12 rows,  8 sellers,  0 first-party
    "zara trousers"        12 rows,  8 sellers,  0 first-party
    "taylor stitch shirt"  12 rows,  1 seller,  12 first-party   (taylor-stitch.myshopify.com)

THE THINNESS CHECK CANNOT SEE THIS. Branch B falls back when the surviving pool is too small, and
an ungated Shopify search is never small — there are always more trousers. The need fails
CONFIDENTLY, which is why reseller listings shipped instead of a fallback firing.

TWO QUESTIONS, TWO SOURCES, and keeping them apart is the whole design:

    "Was a brand named?"    -> the brand graph. Precise; wrong only by omission.
    "Did Shopify reach it?" -> the LIVE seller domain on the rows that came back.

The graph must not answer the second. It carries `retrievable_via`, and on a sample of eight that
field is wrong in both directions: SKIMS is absent from the graph entirely yet is first-party on
Shopify (11 of 12 rows), and Patagonia is marked `none` yet returns first-party rows. Both errors
under-credit Shopify, so deciding the fallback from authored data would push real first-party
brands to Google — the opposite of the priority. The seller domain is on every row, is current by
construction, and needs no authoring.

The graph IS the right answer to the first question, where a word-list is not: "mens pleated wool
trousers" contains `pleated`, which no stopword list reliably excludes, and treating it as a brand
buys a paid SerpAPI call for an ordinary need. The graph reads nothing there, and reads `uniqlo`,
`nike`, `zara` where a brand really was named.

THE RESIDUAL GAP, stated rather than discovered later: a brand both absent from the graph AND
absent from Shopify gets no fallback. It is self-limiting — the graph's known misses (SKIMS) turn
out to be first-party on Shopify, which never needed the fallback. The fix when one appears is a
line of brand-graph data, not a code change.

WHAT THIS IS FOR: not replacing the Catalog result, SUPPLEMENTING it. Uniqlo pants from a third
party beat no Uniqlo pants, so the resellers are kept and the open web is added beside them. The
only thing decided here is whether that second, paid call is worth making.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def brand_records(query: str) -> list[dict]:
    """The graph rows for brands the user NAMED. [] when none was named.

    `BrandGraph.detect_brands_in_text` is the resolver the rest of the system shares, matching
    slug, full name and every authored alias on a word boundary. Never raises: a graph failure
    yields no candidates, which means today's behaviour.
    """
    try:
        from services.fashion.brand_graph import get_brand_graph

        return list(get_brand_graph().detect_brands_in_text(query or "", max_brands=2))
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("first_party: brand detection unavailable: %s", exc)
        return []


def named_brands(query: str) -> list[str]:
    """Brands the user NAMED, as matchable name fragments. [] when none was named.

    THE 3-CHARACTER FLOOR IS GONE, and it was load-bearing in the wrong direction. It existed so
    "&" and initials could not match half the catalogue — a real hazard: `_slug("richmondgoods.com")`
    contains "hm", so a bare substring test would read a random storefront as H&M's own. But H&M
    slugs to "hm" in BOTH `brand` and `full_name`, so the floor did not make that brand safe, it
    made it INVISIBLE:

        named_brands("H&M shirts")   -> []      (before)
        needs_open_web(...)          -> False   -> the open-web widening never fired

    Every brand of two characters or fewer had the same hole, and H&M is one of the largest
    retailers on earth. The substring hazard is now handled where it belongs — `seller_tier`
    compares HOSTS by equality, not slugs by containment — so the length test has nothing left
    to defend and is a straight loss.
    """
    out: list[str] = []
    for record in brand_records(query):
        for key in ("brand", "full_name"):
            value = _slug(str(record.get(key) or ""))
            if value and value not in out:
                out.append(value)
    return out


def brand_hosts(record: dict) -> set[str]:
    """The hosts that ARE this brand. Empty when the graph row carries no usable url.

    `brand_graph.jsonl` stores full locale URLs ("https://www2.hm.com/en_us"), so the host is
    normalised through `domains.domain_of` and also reduced to its registrable tail — `www2.hm.com`
    and `shop.hm.com` are both H&M, and a seller on either is first-party.
    """
    from services.mart.harness.domains import domain_of

    host = domain_of(str(record.get("url") or ""))
    if not host:
        return set()
    hosts = {host}
    labels = host.split(".")
    if len(labels) > 2:
        hosts.add(".".join(labels[-2:]))
    return hosts


def brand_name_forms(record: dict) -> set[str]:
    """Display-name spellings of this brand, folded for comparison against a `source` field."""
    forms = set()
    for key in ("brand", "full_name"):
        value = str(record.get(key) or "").strip().lower()
        if value:
            forms.add(value)
    for alias in record.get("aliases") or []:
        if isinstance(alias, str) and alias.strip():
            forms.add(alias.strip().lower())
    return forms


def _host_matches(seller_host: str, hosts: set[str]) -> bool:
    """Registrable-domain equality or a subdomain of one. NEVER a substring test.

    This is the whole reason the length floor above could be removed. "hm" is a substring of
    "richmondgoods.com" and of a dozen other real merchants; "hm.com" is not equal to any of them
    and "richmondgoods.com" does not end in ".hm.com".
    """
    if not seller_host:
        return False
    return any(seller_host == h or seller_host.endswith("." + h) for h in hosts)


# Below this length a slug is too small to be a safe substring: "hm" occurs inside
# "richmondgoods.com". Short brands are matched by HOST EQUALITY only (see `_row_is_first_party`).
_SLUG_SUBSTRING_MIN = 3


def _row_is_first_party(row: dict, brands: list[str], hosts: set[str]) -> bool:
    """Is this row sold by the brand itself?

    TWO TESTS, OR'D, AND THE ORDER OF THAT OR IS THE SAFETY PROPERTY. The host test is new and
    precise; the slug-substring test is exactly what shipped before. Adding a test with OR can
    only find MORE first-party rows, and finding more first-party rows makes `needs_open_web`
    fire LESS. That matters because this module sits on the FEED path as well as the shop path,
    where every widening is a paid SerpAPI call: a change here that fired the widening more often
    would raise the feed's bill without anyone deciding to.

    So the only net increase in widening from this change is the short-brand population — brands
    the old floor made invisible — which is the population the change is for.
    """
    seller_host = str(row.get("seller_domain") or "").lower().strip()
    if seller_host.startswith("www."):
        seller_host = seller_host[4:]
    if _host_matches(seller_host, hosts):
        return True
    slug = _slug(seller_host)
    return any(len(b) >= _SLUG_SUBSTRING_MIN and b in slug for b in brands)


def first_party_rows(rows: list[dict], brands: list[str], records: list[dict] | None = None) -> list[dict]:
    """Rows whose SELLER is one of the named brands.

    Matched on `seller_domain`, not on the product's brand field: a reseller's listing says
    "Uniqlo" in its title AND its brand, which is exactly the pair we are trying to tell apart.
    Who is selling it is the fact that separates them.

    `records` (the graph rows, optional) supplies the brand's own hosts. Without it only the
    legacy slug test runs, which is byte-identical to the behaviour before host matching existed.
    """
    if not brands:
        return []
    hosts: set[str] = set()
    for record in records or []:
        hosts |= brand_hosts(record)
    return [r for r in rows if _row_is_first_party(r, brands, hosts)]


def needs_open_web(query: str, rows: list[dict]) -> bool:
    """True when the user named a brand and Shopify returned NO first-party row for it.

    The floor is ZERO on purpose, and it is the cheap end of a real trade. Firing whenever the
    first-party SHARE was low would also catch a brand Shopify carries thinly (Patagonia: 2 rows
    of 12) — but every widening is another paid SerpAPI call, and cutting SerpAPI volume is the
    reason the mart moved to Shopify at all. Zero first-party is the one unarguable line: Shopify
    did not reach the brand.

    False when no brand was named, which is most needs — those keep today's behaviour exactly.
    """
    records = brand_records(query)
    brands = named_brands(query)
    if not brands or not rows:
        return False
    if first_party_rows(rows, brands, records):
        return False
    logger.info(
        "first_party: %s sells nothing first-party on Shopify (%d rows, %d sellers) — widening to open web",
        brands,
        len(rows),
        len({str(r.get("seller_domain") or "") for r in rows}),
    )
    return True


def rank_first_party_first(rows: list[dict], query: str) -> list[dict]:
    """Stable reorder putting the named brand's own storefront above everyone reselling it.

    A rank, not a filter — the resellers stay. Uniqlo pants from a third party beat no Uniqlo
    pants, and dropping them to make room for an open-web result would trade a real product for a
    possibly worse one.
    """
    records = brand_records(query)
    brands = named_brands(query)
    if not brands:
        return rows
    hosts: set[str] = set()
    for record in records:
        hosts |= brand_hosts(record)

    def _is_first_party(r: dict) -> int:
        return 0 if _row_is_first_party(r, brands, hosts) else 1

    return sorted(rows, key=_is_first_party)


# ---------------------------------------------------------------------------
# WHO IS SELLING THIS? (the three-tier answer)
# ---------------------------------------------------------------------------
#
# Prod 2026-08-31: "find me some H and M items" returned five cards, every one branded H&M and
# every one sold by somebody else — Leigh's Locker, Bundl Clothing, The Consignery, My Magic
# Marketplace, Wear Forward Resale. `recommend._brand_match` had already been asked whether these
# were H&M and had said yes, because it searches `brand + source + title` and the TITLE says H&M.
# A resale listing acquires a first-party-looking brand claim for free.
#
# THREE TIERS, NOT A BOOLEAN, and this is the part worth being careful about. "The seller must BE
# the brand" is the obvious rule and it is wrong: `harness/brands.KNOWN_RETAILERS` contains ssense,
# end., mr porter, farfetch, nordstrom, huckberry. A boolean would reject an SSENSE-sold Our Legacy
# shirt to stop Goodwill — suppressing authorised multi-brand retail, which is most of what a
# stylist actually links to. Only the THIRD tier changes anything about how Eura speaks.
BRAND_DIRECT = "brand_direct"
AUTHORIZED_RETAILER = "authorized_retailer"
UNVERIFIED = "unverified_or_resale"


def _norm_host(value: str) -> str:
    host = str(value or "").lower().strip()
    return host[4:] if host.startswith("www.") else host


def _display_name_matches(source: str, forms: set[str]) -> bool:
    """Exact, or the segment before a " - " sub-store suffix. NEVER a substring.

    Mirrors `harness/brands._is_known_retailer`, deliberately: live SerpAPI renders `source` as a
    display name ("Uniqlo", "Uniqlo - Official"), and substring matching is how "Uniqlo Deals
    Outlet" would come back as Uniqlo itself.
    """
    norm = str(source or "").strip().lower()
    if not norm:
        return False
    base = norm.split(" - ", 1)[0].strip()
    for suffix in (" us", " usa", " official", " official store", " online store", " store"):
        if base.endswith(suffix):
            base = base[: -len(suffix)].strip()
    return norm in forms or base in forms


# TIERS THAT MEAN "A REAL RETAILER, JUST NOT THE BRAND". Enumerated here rather than reusing
# `harness/brands._RETAILER_TIERS`, which INCLUDES junk_resale and curated_resale — that set
# answers a different question ("is the brand in the title rather than the source?"), and reusing
# it read Poshmark as an authorised retailer. Two sets, two questions.
_AUTHORIZED_TIERS = frozenset({"marketplace", "off_price", "mass", "outlet"})

# Tiers that are a POSITIVE identification of somebody other than the brand. `value` (Shein,
# Romwe) and `unclassified` are deliberately in neither set: the first is a brand as well as a
# seller, and the second is the honest "we do not know" that must stay None.
_NOT_THE_BRAND_TIERS = frozenset({"junk_resale", "curated_resale", "junk", "low_credibility"})


def _authorized_by_name(source: str) -> bool:
    """A multi-brand retailer we recognise by name — SSENSE, END., Nordstrom, MR PORTER."""
    from services.mart.harness.brands import KNOWN_RETAILERS

    norm = str(source or "").strip().lower()
    if not norm:
        return False
    return norm in KNOWN_RETAILERS or norm.split(" - ", 1)[0].strip() in KNOWN_RETAILERS


def seller_tier(row: dict, records: list[dict]) -> str | None:
    """Which tier is this row's SELLER, relative to the brand the user named?

    Returns `BRAND_DIRECT` / `AUTHORIZED_RETAILER` / `UNVERIFIED`, or None when the row carries no
    usable seller signal at all. **None may only rank; it may never reject** — the caller must not
    turn "I cannot tell" into "this is a reseller".

    THE ENGINES ARE ASYMMETRIC AND THE ANSWER HAS TO RESPECT IT:

      Catalog (tier 1 and 2) — `seller_domain` is the real public merchant host
        (retrieval/catalog_mapper.py). Authoritative in both directions. A Goodwill tier-2 row
        against hm.com is UNVERIFIED, and this branch alone fixes the reported defect.

      SerpAPI — `seller_domain` is the Google interstitial's host and is worthless
        (services/mart/garment_vocab.py says so outright). `source` is the retailer display name,
        so that is what gets read, and a `classify_source` tier resolves the rest: a recognised
        retailer tier means AUTHORIZED_RETAILER, a resale or marketplace tier means UNVERIFIED,
        and `unclassified` means we genuinely do not know.
    """
    from services.mart.harness.domains import classify_source

    hosts: set[str] = set()
    forms: set[str] = set()
    for record in records or []:
        hosts |= brand_hosts(record)
        forms |= brand_name_forms(record)

    source = str(row.get("source") or "")
    seller_host = _norm_host(row.get("seller_domain"))
    is_catalog = row.get("engine") == "catalog" or row.get("catalog_tier")

    if is_catalog and seller_host:
        if _host_matches(seller_host, hosts):
            return BRAND_DIRECT
        if _authorized_by_name(source) or classify_source(source, seller_host, "", "") in _AUTHORIZED_TIERS:
            return AUTHORIZED_RETAILER
        # Authoritative in BOTH directions on a Catalog row: we have the real merchant host, it is
        # not the brand's, and it is nobody we recognise. That is the Goodwill case.
        return UNVERIFIED

    if not source:
        return None
    if _display_name_matches(source, forms):
        return BRAND_DIRECT
    if _authorized_by_name(source):
        return AUTHORIZED_RETAILER
    # Source-only classification — brand and title are deliberately not passed, or a product title
    # containing a merchant word would label the source a retailer.
    cls = classify_source(source, "", "", "")
    if cls in _AUTHORIZED_TIERS:
        return AUTHORIZED_RETAILER
    if cls in _NOT_THE_BRAND_TIERS:
        return UNVERIFIED
    # An unrecognised display name on an open-web row is the honest unknown. It must NOT read as
    # a reseller: the caller may rank it down, and may not reject it.
    return None
