"""Should an OFF-GRAPH product be allowed into a reserved feed slot?

WHY THIS EXISTS. The brand-diversity work widened retrieval past the curated brand graph, and the
first admission bar was `_retailer_rank == 0` plus a real price — which means "not on a
blocklist". A blocklist cannot gate an open population: it admits every storefront nobody has got
round to naming, and the measured result was Drew's Boots, andorwith, Valmont Wear, Dressmezee and
Bareline arriving together. Adding names to the blocklist chases whichever distribution that drop
returned.

So this asks a POSITIVE question instead: what must a brand we have never vouched for demonstrate
before Eura will put it in front of someone? A quality-and-fit bar that a good off-graph brand can
CLEAR, rather than a membership test it can only fail.

THE CASE THAT CALIBRATED IT (CD's labelling round, 2026-08-27). Valmont Wear cleared first-party,
price band and silhouette guard — three for three — and should not have shipped: a Netherlands
entity selling suits, watches, bamboo socks, travel bags, sandals and penny loafers across 15
unrelated categories, EU-only, no reviews, placed as the footwear in a US persona's look. What
separates it from Drew's Boots (a Pacific Northwest bootmaker since 1918, Goodyear welt,
rebuildable) is not any of the three signals we had. It is breadth, geography and review presence.

HARD GATES vs SCORE. Geography and silhouette are IMPOSSIBILITIES, not quality judgments — a
product that cannot be bought or is the wrong garment is not a close call, so they gate. Breadth,
first-party status and reviews are evidence, and evidence accumulates: they score. This split is
deliberate and it is the reason a good brand with no reviews yet (Bareline had 27; a newer one may
have none) is not auto-rejected.

WHAT WE CANNOT MEASURE, stated so nobody assumes it is in here. CD approved product IMAGE COUNT as
a score component. We carry a single `image_url` string on every row — Catalog's mapper takes one
url, and `Product` has one field — so image COUNT and image RESOLUTION are not available at this
seam. Presence is, and that is what is scored. Getting the real signal means a mapper change to
carry the image array, which is its own pass.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from typing import Any

from services.mart.garment_vocab import canonical_garment

logger = logging.getLogger(__name__)

# A seller appearing under this many DISTINCT garment families in one drop's retrieval pool is
# selling a catalogue, not a craft. Valmont Wear spans 15 unrelated categories; Drew's Boots
# sells boots.
#
# THE MEASUREMENT IS PARTIAL AND THE THRESHOLD IS SET FOR THAT. One drop runs ~8 needs across
# roughly 5-6 garment families, so 6 is the practical ceiling on what is observable and a
# merchant's true breadth is always UNDER-counted here. 4 is therefore a strong signal rather
# than a mild one: it means the seller turned up under two thirds of everything this user was
# shopping for, which no specialist does. Raising it would make the gate unreachable; lowering it
# would catch a legitimate brand with a wide-but-coherent line (Faherty sells shirts, shorts and
# knitwear).
_BREADTH_LIMIT = 4

# Non-US TLDs that indicate a merchant selling into another market. Deliberately a SHORT list of
# unambiguous country codes — `.co` is Colombia and also a common vanity TLD, `.io` and `.shop`
# are generic, so none of those appear.
_FOREIGN_TLDS = frozenset({"nl", "de", "fr", "it", "es", "se", "dk", "no", "fi", "pl", "cz", "at", "be", "pt", "gr"})
_TLD_RE = re.compile(r"\.([a-z]{2,3})(?::\d+)?$", re.I)

# Score needed to admit, and the weights are set so that FIRST-PARTY ALONE IS NOT ENOUGH.
#
# That constraint is the whole reason there is a score rather than a gate. A thin white-label
# storefront selling its own branded goods is first-party by construction — `dressmezee.com`
# selling "Dressmezee" trousers passes the domain-echo test exactly as `bareline.com` selling
# Bareline denim does. The first cut weighted first-party at 2 against a threshold of 2, which
# admitted the white-label case while the docstring claimed it would not; the suite caught it.
#
# So first-party is worth 1, and a candidate needs one more piece of evidence that a real
# business is behind it: reviews, a rating, or a product photograph. Bareline clears it four
# ways over. A storefront with its own domain and nothing else does not clear it at all.
_ADMIT_SCORE = 2


def merchant_breadth(pools: list[list[Any]]) -> dict[str, set[str]]:
    """seller -> the distinct garment families it appeared under across the WHOLE drop.

    Computed once over every need's retrieval pool, because breadth is a fact about a MERCHANT and
    a single product row cannot show it. This is the only signal here that needs cross-need
    context, and it is why the map is built in `build_feed` after the gather rather than inside
    the per-need loop.

    Costs nothing: these candidates are already fetched and in memory.
    """
    out: dict[str, set[str]] = defaultdict(set)
    for pool in pools:
        for p in pool or []:
            seller = _seller_key(p)
            fam = canonical_garment(str(_get(p, "title") or ""))
            if seller and fam:
                out[seller].add(fam)
    return dict(out)


def _get(p: Any, key: str) -> Any:
    return p.get(key) if isinstance(p, dict) else getattr(p, key, None)


def _slug(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def _seller_key(p: Any) -> str:
    return _slug(_get(p, "seller_domain") or _get(p, "source") or _get(p, "domain"))


def _is_first_party(p: Any) -> bool:
    """Is the seller the maker? Matched on the seller DOMAIN against the brand name, which is the
    same discrimination `first_party.py` makes for the same reason: a reseller's listing says the
    brand in its title AND its brand field, and who is SELLING it is the fact that separates them.

    MATCHED IN BOTH DIRECTIONS, against the domain's registrable NAME rather than the whole host.
    A plain `brand in host` test looked right and failed on the common case: `resolve_brand`
    returns a proper-noun RUN from the title, so an Ostrya overshirt resolves to "Ostrya Alpine",
    and `ostryaalpine` is not a substring of `ostryacom`. That rejected a genuine first-party
    brand on the one signal it most clearly has. Comparing `ostrya` against `ostryaalpine` gets
    it right in the direction the data actually varies — the brand name grows a product-line word,
    the domain does not.

    Still narrow: the name part must be at least 4 characters, so a two-letter domain cannot
    match its way into a brand. Note this correctly returns True for Valmont Wear, which IS
    first-party — that case is caught by merchant breadth, not here, and conflating the two would
    have made both signals worse.
    """
    brand = _slug(_get(p, "brand"))
    host = str(_get(p, "seller_domain") or _get(p, "domain") or _get(p, "source") or "").lower()
    name = _slug(_TLD_RE.sub("", host.split("/")[0]))
    if not brand or len(name) < 4:
        return False
    return name in brand or brand in name


def _ships_here(p: Any, *, engine: str, country: str = "US") -> bool:
    """Can this user actually buy it? SerpAPI rows ONLY.

    Catalog already sends `ships_to: {country}` and `available: True` on every call
    (`catalog_client.py`), so a Catalog row has been gated at the source and re-checking it here
    would be a second reader for one question — the defect class this thread has spent itself on.
    SerpAPI carries no geography constraint at all, and that is the path a loafer need takes:
    `dress_shoes` and `loafers` have no taxonomy node, so they skip tier 2, and an off-graph brand
    was never a tier-1 candidate. Valmont Wear reached a US persona exactly this way.

    Two independent signals, either of which is disqualifying: a country-code TLD for another
    market, and a non-USD price. Both are facts on the row.
    """
    if engine != "serpapi" or country != "US":
        return True
    host = str(_get(p, "seller_domain") or _get(p, "domain") or _get(p, "source") or "").lower()
    m = _TLD_RE.search(host.split("/")[0])
    if m and m.group(1).lower() in _FOREIGN_TLDS:
        return False
    cur = str(_get(p, "price_currency") or "").upper()
    return not (cur and cur != "USD")


def _price_plausible(p: Any, category: str | None) -> bool:
    """Inside the category's authored band, from BOTH directions.

    The ceiling is what the budget filter already enforces; the FLOOR is what catches counterfeits
    and dropship bait, and nothing checked it until `grader.grade_price_sanity`. An unbanded
    category cannot judge either way, so it passes — 'not measurable' is not 'bad'.
    """
    from services.mart.harness.brand_gate import price_band_for

    band = price_band_for(category)
    amount = _get(p, "price_amount")
    if band is None or not amount:
        return True
    return (band * 0.10) <= float(amount) <= (band * 1.5)


def hard_gates(
    p: Any,
    *,
    category: str | None,
    gender: str = "",
    country: str = "US",
) -> tuple[bool, dict[str, Any]]:
    """The IMPOSSIBILITY half of the bar: wrong garment, cannot be bought, implausible price.

    SEPARATED FROM THE SCORE so the look path can run these ALONE (CD's ruling, option b). The
    two halves answer different questions and a look role cannot afford the second one. A look
    ships as a set: the look path's convention is `allow_backfill=False` — "no pick beats a junk
    pick" — and an uncovered REQUIRED role fails the completeness gate and drops the whole look.
    So a scoring bar on look roles would trade complete outfits for brand quality, which is a
    product call nobody made.

    A hard gate cannot make that trade. It only ever removes a candidate that was never
    legitimately fillable — a EU-only merchant against a US shopper, a belt returned for a jacket
    role, a $4 wool coat. Valmont Wear was a geography failure and this catches it; Drew's Boots
    clears all three and still ships, which is the intended outcome.
    """
    from services.mart.retrieval.guard import classify as guard_classify

    engine = str(_get(p, "engine") or "").strip().lower()
    trace: dict[str, Any] = {"seller": _seller_key(p), "engine": engine}
    verdict, _evidence = guard_classify(str(_get(p, "title") or ""), category, gender)
    if verdict.startswith("flag"):
        trace["rejected"] = f"guard:{verdict}"
        return False, trace
    if not _ships_here(p, engine=engine, country=country):
        trace["rejected"] = "geography"
        return False, trace
    if not _price_plausible(p, category):
        trace["rejected"] = "price_band"
        return False, trace
    return True, trace


def admit_offgraph(
    p: Any,
    *,
    category: str | None,
    gender: str = "",
    breadth: dict[str, set[str]] | None = None,
    country: str = "US",
) -> tuple[bool, dict[str, Any]]:
    """(admitted, trace) for one off-graph candidate on the STANDALONE path — hard gates plus the
    score.

    The trace is returned rather than logged so the caller can report WHY a slot went unfilled.
    A reserved slot that silently stays empty is indistinguishable from one that had no candidate,
    which is the reporting failure `feed.py`'s coverage block exists to prevent.
    """
    from services.mart.harness.engine import _retailer_rank

    ok, trace = hard_gates(p, category=category, gender=gender, country=country)
    if not ok:
        return False, trace
    if _retailer_rank(p) != 0:
        trace["rejected"] = "retailer_rank"
        return False, trace
    families = (breadth or {}).get(_seller_key(p)) or set()
    if len(families) >= _BREADTH_LIMIT:
        trace["rejected"] = "merchant_breadth"
        trace["families"] = sorted(families)
        return False, trace

    # --- score: evidence, which accumulates --------------------------------------------------
    score = 0
    signals: list[str] = []
    if _is_first_party(p):
        score += 1
        signals.append("first_party")
    if (_get(p, "reviews") or 0) >= 5:
        score += 1
        signals.append("reviews")
    if float(_get(p, "rating") or 0) >= 4.0:
        score += 1
        signals.append("rating")
    if str(_get(p, "image_url") or "").strip():
        score += 1
        signals.append("image")
    trace.update({"score": score, "signals": signals, "threshold": _ADMIT_SCORE})
    admitted = score >= _ADMIT_SCORE
    if not admitted:
        trace["rejected"] = "score"
    return admitted, trace
