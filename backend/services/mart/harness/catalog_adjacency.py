"""R5 Pass F (F4) — off-graph adjacency, answered from the Catalog instead of declined.

F1 gave the adjacency ask a channel and gave the graph a way to answer it. The graph holds 109
brands and a user may name any brand at all, so an off-graph seed produced the honest decline —
"I don't know X well enough yet to say who's near it". That was the right answer only because
nothing better existed.

WHAT THIS ADDS, per Marcus's ruling at board id 33: query the Shopify Catalog for the unknown
brand's products, read a LANE off what comes back, and map that lane onto brands the graph
already vouches for. The asymmetry that follows is the whole design:

    the NEIGHBOUR NAMES are founder-authored graph brands in both paths, graph and catalog
    the RELATIONSHIP CLAIM is not — "Patagonia is adjacent to Filson" is authored, while
    "Patagonia is like Some Indie Co" is inferred this turn from whatever that merchant
    happens to list today, which is perishable signal under the confidence-governance rule

That is why the reply hedges on this path and not on the graph path (Marcus, board id 62), and
why the ask row carries a `source` stamp. F5 already reads that stamp — the instrument for this
mechanism shipped before the mechanism, which is the one time this round that has happened in
the right order.

NOTHING HERE WRITES TO brand_graph.jsonl. A derived lane informs ONE drop's allowlist and never
becomes a graph row. The curated-data rule is not merely respected by accident: there is no
write path in this module at all.

THE CALIBRATION IS THE GRAPH'S OWN, not a table of invented thresholds. Price bands are read
off the authored rows (median `price_min` per tier: entry 10, entry_plus 30, accessible 50,
premium 100, luxury 500 — measured, not chosen), so the mapping moves when the curation moves
and there is no second source of truth about what "premium" costs.
"""

from __future__ import annotations

import logging
import statistics
import time
from typing import Any

logger = logging.getLogger(__name__)

# Depth 1, ruled at board id 32 and pinned for the graph path in F1. The cap ALSO bounds
# crowding: CD measured the graph path at board id 57 seating two neighbours and costing two
# lane slots out of `max_brands=6`, on a four-brand allowlist. A catalog lane can match many
# more brands than an author would ever list, so the cap is what keeps this path's crowding
# inside the envelope that measurement covered.
_MAX_NEIGHBOURS = 4

# How many of the merchant's products to read the lane from. The lane is read off the JOINED
# corpus rather than per product (a single title resolves to a taste tag maybe a third of the
# time; nine titles together resolve reliably), so this is a sample size, not a result count.
_PRODUCT_LIMIT = 10

# The five base tiers, in order. The graph also carries eight compound values
# ("entry_to_accessible", "accessible_to_premium", ...) which resolve to the midpoint of their
# endpoints rather than being dropped — 9 of 109 rows carry one and discarding them would make
# a tenth of the graph invisible to this path.
_BASE_TIERS: tuple[str, ...] = ("entry", "entry_plus", "accessible", "premium", "luxury")

# The register axis reads a PRODUCT, not a brand row (engine._register_hits), which is what makes
# it usable on a merchant nobody has vouched. Only three of the five registers have a positive
# counterpart among the graph's ten taste directions; `tactical` and `western` have none, and are
# recorded in the diagnostics rather than silently dropped, because "the lexicon fired and the
# graph had no word for it" and "nothing fired" are different facts about the curation.
_REGISTER_TO_DIRECTION: dict[str, str] = {
    "outdoor_technical": "outdoor",
    "workwear_safety": "workwear",
    "athleisure_gym": "athletic",
}

_LANE_UNMAPPED_REGISTERS: frozenset[str] = frozenset({"tactical", "western"})

_TIER_CALIBRATION: dict[str, float] | None = None


def _graph_rows() -> list[dict[str, Any]]:
    from services.fashion.brand_graph import get_brand_graph

    brands = get_brand_graph().brands
    return list(brands.values()) if isinstance(brands, dict) else list(brands or [])


def _tier_calibration() -> dict[str, float]:
    """base tier -> the median `price_min` the graph's own authored rows carry for it.

    Cached for the process. A graph that cannot be read yields {}, and every caller below treats
    an empty calibration as "no price lane", which degrades to the tag lane rather than raising —
    the same best-effort discipline `_register_hits` uses on an unloadable lexicon.
    """
    global _TIER_CALIBRATION
    if _TIER_CALIBRATION is not None:
        return _TIER_CALIBRATION
    buckets: dict[str, list[float]] = {}
    try:
        for row in _graph_rows():
            tier = str(row.get("tier") or "").strip().lower()
            price_min = row.get("price_min")
            if tier not in _BASE_TIERS or price_min is None:
                continue
            try:
                buckets.setdefault(tier, []).append(float(price_min))
            except (TypeError, ValueError):
                continue
    except Exception as e:  # a graph load failure must not take the feedback path down
        # NOT CACHED. Returning {} is correct for this call, but STORING it would make one transient
        # graph failure disable the price lane for the life of the process — degrading silently and
        # permanently off a momentary fault, which is the failure class this round exists to remove.
        logger.warning("catalog_adjacency: tier calibration failed (%s); no price lane this call", e)
        return {}
    _TIER_CALIBRATION = {t: statistics.median(v) for t, v in buckets.items() if v}
    return _TIER_CALIBRATION


def _tier_ordinal(tier: Any) -> float | None:
    """A tier string -> its position on the 0..4 scale, midpointing the compound values."""
    t = str(tier or "").strip().lower()
    if not t:
        return None
    if t in _BASE_TIERS:
        return float(_BASE_TIERS.index(t))
    if "_to_" in t:
        lo, _, hi = t.partition("_to_")
        ends = [float(_BASE_TIERS.index(x)) for x in (lo, hi) if x in _BASE_TIERS]
        if len(ends) == 2:
            return (ends[0] + ends[1]) / 2.0
    return None


def _tier_for_price(price: float) -> str | None:
    """A representative price -> the base tier whose authored brands sit nearest it.

    Nearest in LOG space, deliberately. The calibration is 10/30/50/100/500 — multiplicative, not
    additive — so a linear nearest-match would put a $300 brand closer to premium's 100 than to
    luxury's 500 by a margin the scale does not support. Log distance is the metric the data has.
    """
    calib = _tier_calibration()
    if not calib or price <= 0:
        return None
    import math

    return min(calib, key=lambda t: abs(math.log(price) - math.log(calib[t])))


def read_lane(products: list[dict[str, Any]]) -> dict[str, Any] | None:
    """What a set of one merchant's products says about the lane that merchant sits in.

    Returns {directions, registers, unmapped_registers, price, tier, n_products} or None when the
    products support NO lane at all — no taste tag, no register, and no comparable price.

    That None is the SECOND decline floor and it is new with F4 (board id 34, question 4). The
    first floor is "the Catalog returned nothing". This one is "products came back and said
    nothing a lane can be read from", and both land on the same honest sentence. They are counted
    separately because one is a coverage fact about Shopify and the other is about our lexicons.
    """
    if not products:
        return None
    from services.mart.harness.brand_gate import _parse_taste
    from services.mart.harness.engine import _register_hits, parse_price

    titles = [str(p.get("title") or "") for p in products]
    # The lane is read off the JOINED corpus. One title resolves to a taste tag about a third of
    # the time; the set resolves reliably. This is a property of the alias table being written for
    # taste STRINGS ("old money", "streetwear") rather than for product names.
    directions: set[str] = set(_parse_taste(" ".join(titles)))

    registers: set[str] = set()
    for p in products:
        # Every register, not a scored subset: `_register_hits` filters to the registers it is
        # handed, and here there is no score ledger to filter by — the question is what this
        # merchant IS, not what the user has dialled down.
        registers |= set(_register_hits(p, dict.fromkeys(_REGISTER_TO_DIRECTION, 1.0)))
        registers |= set(_register_hits(p, dict.fromkeys(_LANE_UNMAPPED_REGISTERS, 1.0)))
    directions |= {_REGISTER_TO_DIRECTION[r] for r in registers if r in _REGISTER_TO_DIRECTION}

    prices: list[float] = []
    for p in products:
        amount, _ = parse_price(p.get("price"))
        if amount and amount > 0:
            prices.append(float(amount))
    # MEDIAN, not mean: a merchant's catalogue routinely carries one $900 outlier beside twenty
    # $60 staples, and the mean would file that merchant a tier and a half above where a shopper
    # would place it.
    price = statistics.median(prices) if prices else None
    tier = _tier_for_price(price) if price else None

    if not directions and tier is None:
        return None
    return {
        "directions": sorted(directions),
        "registers": sorted(registers),
        "unmapped_registers": sorted(registers & _LANE_UNMAPPED_REGISTERS),
        "price": round(price, 2) if price else None,
        "tier": tier,
        "n_products": len(products),
    }


def _tier_admits(candidate: Any, seed_ordinal: float | None, edge: str) -> tuple[bool, float]:
    """Does a candidate brand's tier answer THIS edge, and how far is it from the seed's.

    Edge semantics are the graph's own, transposed onto the price scale: `lateral` is the same
    level, `budget` is the same idea for less, `aspiration` is a step up. Without a seed tier
    every candidate is admitted at distance 0 — the lane degrades to tags only rather than
    returning nothing, since a tag lane with no price is still a better answer than a decline.
    """
    cand = _tier_ordinal(candidate)
    if seed_ordinal is None or cand is None:
        return True, 0.0
    delta = cand - seed_ordinal
    if edge == "budget":
        return delta < 0, abs(delta)
    if edge == "aspiration":
        return delta > 0, abs(delta)
    return abs(delta) <= 1.0, abs(delta)  # lateral: the same level, one step of tolerance


def neighbours_for_lane(lane: dict[str, Any], edge: str, seed: str) -> list[str]:
    """A derived lane -> the graph brands that answer it, best first, capped at depth 1.

    Ranked by taste-direction OVERLAP first and tier proximity second, so a brand that shares
    three directions at one tier's distance outranks one that shares a single direction at the
    exact tier. Ties break on name, so the same lane always produces the same allowlist — a
    non-deterministic allowlist would make every validation arc unrepeatable.
    """
    directions = set(lane.get("directions") or [])
    seed_ordinal = _tier_ordinal(lane.get("tier"))
    seed_norm = str(seed or "").strip().lower()

    scored: list[tuple[int, float, str, str]] = []
    for row in _graph_rows():
        name = str(row.get("full_name") or row.get("brand") or "").strip()
        if not name:
            continue
        # THE SEED IS NEVER IN THE ALLOWLIST — the same rule the graph path carries at
        # `effective_profile`. Belt and braces: an off-graph seed cannot match a graph row by
        # construction, but "cannot happen" is how the observed F1 defect got in.
        if name.lower() == seed_norm or str(row.get("brand") or "").strip().lower() == seed_norm:
            continue
        overlap = len(directions & {str(d).lower() for d in (row.get("taste_directions") or [])})
        if not overlap:
            continue
        admits, distance = _tier_admits(row.get("tier"), seed_ordinal, edge)
        if not admits:
            continue
        scored.append((-overlap, distance, name.lower(), name))
    scored.sort()
    return [name for *_, name in scored[:_MAX_NEIGHBOURS]]


def resolve_adjacency_via_catalog(
    brand: str,
    edge: str,
    *,
    client: Any = None,
    limit: int = _PRODUCT_LIMIT,
) -> tuple[list[str], dict[str, Any]]:
    """An OFF-GRAPH seed and an edge -> vouched neighbour names, plus why.

    Returns (names, diagnostics). `names` is empty on every failure path and that is an outcome
    rather than an error — the reply has a sentence for it, which is the same reason
    `resolve_adjacency` returns a list rather than raising.

    `diagnostics` always carries `reason` and `latency_ms`. THE LATENCY IS STAMPED HERE rather
    than left to a separate probe: board id 34 named the tier-2 call's latency as the one thing
    the plan could not settle on paper, and it gates the inline-versus-deferred choice. Measuring
    it on the mechanism's own first arc is strictly better than a bespoke timing run, and it
    follows this round's standing rule that the instrument is not a follow-up to the mechanism.

    `client` is injected in tests. In an unconfigured environment the default client reports
    `configured == False` and this returns immediately, so a keyless checkout is a no-op rather
    than a stack trace — the same graceful-degradation contract the vision and link-resolution
    passes carry.
    """
    started = time.monotonic()

    def _done(names: list[str], reason: str, **extra: Any) -> tuple[list[str], dict[str, Any]]:
        diag = {"reason": reason, "latency_ms": round((time.monotonic() - started) * 1000.0, 1), **extra}
        return names, diag

    if not brand:
        return _done([], "no_brand")

    if client is None:
        try:
            from services.mart.retrieval.catalog_client import CatalogClient

            client = CatalogClient()
        except Exception as e:
            logger.warning("catalog_adjacency: client construction failed (%s)", e)
            return _done([], "client_unavailable")
    if not getattr(client, "configured", False):
        return _done([], "client_unconfigured")

    try:
        # UNGATED AND UNCATEGORISED, which is exactly what this question needs and what
        # `CatalogRetriever._tier2` cannot give it: tier 2 requires a `need_category` to map to
        # taxonomy ids, and an adjacency ask has no category — the user named a BRAND. Both
        # `shops` and `taxonomy_ids` are already optional on the client (`if shops:` /
        # `if taxonomy_ids:`), so this is the existing primitive called with the filters omitted,
        # not a new transport.
        raw = client.search(brand, limit=limit) or []
    except Exception as e:
        # A Catalog transport failure is not a curation finding, and it must not be able to take
        # the feedback path down with it — the same rule `resolve_adjacency` applies to a graph
        # load failure one function over.
        logger.warning("catalog_adjacency: lookup failed for %r (%s); no neighbours", brand, e)
        return _done([], "lookup_failed")

    from services.mart.retrieval.catalog_mapper import map_products

    products = map_products(raw)
    if not products:
        return _done([], "no_products", n_raw=len(raw))

    # THE GRAPH READ IS GUARDED, on the same rule `resolve_adjacency` states one module over: "a
    # graph load failure must not take the feedback path down with it". `read_lane` and
    # `neighbours_for_lane` both walk the graph — the first through `_tier_calibration` (which
    # guards itself) and the second through `_graph_rows` (which does not), so without this an
    # unloadable graph raises out of `apply_feedback` on a user's turn. The graph path next door
    # degrades to an honest decline in exactly that case and this one must match it.
    try:
        lane = read_lane(products)
        if lane is None:
            return _done([], "no_lane", n_products=len(products))
        names = neighbours_for_lane(lane, edge, brand)
    except Exception as e:
        logger.warning("catalog_adjacency: lane read failed for %r (%s); no neighbours", brand, e)
        return _done([], "lane_failed")

    if not names:
        return _done([], "no_candidates", lane=lane)
    return _done(names, "resolved", lane=lane)
