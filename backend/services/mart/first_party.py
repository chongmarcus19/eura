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


def named_brands(query: str) -> list[str]:
    """Brands the user NAMED, as matchable name fragments. [] when none was named.

    Detection is `BrandGraph.detect_brands_in_text` — the resolver the rest of the system shares,
    matching slug, full name and every authored alias on a word boundary. Both the slug and the
    display name are returned, because a seller domain may echo either.

    Never raises: a graph failure yields no candidates, and no candidates means today's behaviour.
    """
    try:
        from services.fashion.brand_graph import get_brand_graph

        records = get_brand_graph().detect_brands_in_text(query or "", max_brands=2)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("first_party: brand detection unavailable: %s", exc)
        return []

    out: list[str] = []
    for record in records:
        for key in ("brand", "full_name"):
            value = _slug(str(record.get(key) or ""))
            if len(value) >= 3 and value not in out:
                out.append(value)
    return out


def first_party_rows(rows: list[dict], brands: list[str]) -> list[dict]:
    """Rows whose SELLER is one of the named brands.

    Matched on `seller_domain`, not on the product's brand field: a reseller's listing says
    "Uniqlo" in its title AND its brand, which is exactly the pair we are trying to tell apart.
    Who is selling it is the fact that separates them.
    """
    if not brands:
        return []
    return [r for r in rows if any(b in _slug(str(r.get("seller_domain") or "")) for b in brands)]


def needs_open_web(query: str, rows: list[dict]) -> bool:
    """True when the user named a brand and Shopify returned NO first-party row for it.

    The floor is ZERO on purpose, and it is the cheap end of a real trade. Firing whenever the
    first-party SHARE was low would also catch a brand Shopify carries thinly (Patagonia: 2 rows
    of 12) — but every widening is another paid SerpAPI call, and cutting SerpAPI volume is the
    reason the mart moved to Shopify at all. Zero first-party is the one unarguable line: Shopify
    did not reach the brand.

    False when no brand was named, which is most needs — those keep today's behaviour exactly.
    """
    brands = named_brands(query)
    if not brands or not rows:
        return False
    if first_party_rows(rows, brands):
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
    brands = named_brands(query)
    if not brands:
        return rows

    def _is_first_party(r: dict) -> int:
        return 0 if any(b in _slug(str(r.get("seller_domain") or "")) for b in brands) else 1

    return sorted(rows, key=_is_first_party)
