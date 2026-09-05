"""Gate 4 — same-role price tier, accessory source confidence, and the vintage channel gate.

Three rules that share a shape: each looks at ONE role's candidates and refuses the ones that
do not belong there, rather than looking at the drop as a whole.

WHY THAT SHAPE. The failures in the 2026-09-04 run are conflicts INSIDE a role, not price
spread across a drop, and a drop-level rule would be both wrong and unpopular:

    elena    $20.61 BloomChic skirt beside a $398 Buck Mason blazer
    hana     a no-name $1,188 skirt, then a $20.99 marketplace earring; elsewhere an $830
             Junya Watanabe dress beside a $40 novelty ring
    priya    $5.75 resin earrings beside a $222.50 A.P.C. jacket
    richard  brief is "investment pieces, nothing trend-driven" — $39 Kotn basics and a $450
             Stührling watch
    theo     brief is "quiet old money" — Tommy Hilfiger $47.40 and Kenneth Cole $50 watches,
             a Groove Life belt, Rowing Blazers Winnie-the-Pooh and Moomin shirts

There is NO global ban on high-low dressing here and there must not be. Mixing a cheap tee with
an expensive coat is a wardrobe; swinging one role's tee slot from $12.74 Dickies to $85 Taylor
Stitch between drops is a system the user cannot form a price expectation from. The second is
what this addresses.

NAMING. This is price/quality tier and it is deliberately NOT called "register".
`services/fashion/data/register_lexicon.jsonl` already exists, is founder-vetted, and means
AESTHETIC register — tactical, western, workwear_safety. Overloading the word would quietly
redefine a curated file, which is the failure mode that whole guard exists to prevent.
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# Ordered cheapest-first. A role's tier is the band its picks should sit in; the floor refuses
# a candidate more than one band away from it, so adjacent bands still mix freely.
TIERS = ("budget", "accessible", "premium", "luxury")
_TIER_BOUNDS: dict[str, tuple[float, float]] = {
    "budget": (0.0, 35.0),
    "accessible": (35.0, 120.0),
    "premium": (120.0, 450.0),
    "luxury": (450.0, float("inf")),
}

# Roles where a cheap no-name listing does the most damage, because there is no garment quality
# to carry it — a $20.99 marketplace earring beside an $830 dress reads as a mistake in a way a
# $20 tee beside an $800 coat does not.
ACCESSORY_CATEGORIES = frozenset({"belts", "jewelry", "watches", "hats", "scarves", "sunglasses", "bags"})

# Tiers `classify_source` can actually name as BAD. There is no vouched-retailer tier —
# `unclassified` is the documented fallthrough, not approval — so a floor built on tiers alone
# would reject nothing. The positive signal has to come from the brand graph.
_WEAK_SOURCE_TIERS = frozenset({"junk", "junk_resale", "low_credibility", "value", "marketplace"})


def parse_price(value: Any) -> float | None:
    """A price as a number, or None. Never 0.0 for an unparsable value — a missing price and a
    free product are different things and coercing them makes the cheap end of every band."""
    if isinstance(value, (int, float)):
        return float(value) or None
    m = re.search(r"\d[\d,]*\.?\d*", str(value or ""))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "")) or None
    except ValueError:
        return None


def tier_of(price: Any) -> str | None:
    p = parse_price(price)
    if p is None:
        return None
    for name, (lo, hi) in _TIER_BOUNDS.items():
        if lo <= p < hi:
            return name
    return "luxury"


def tier_distance(a: str | None, b: str | None) -> int | None:
    """Bands apart. None when either side is unknown — an unknown tier must not be treated as
    a violation, or every card with an unparsable price gets dropped for having no price."""
    if a not in TIERS or b not in TIERS:
        return None
    return abs(TIERS.index(a) - TIERS.index(b))


def role_tier(prices: list[Any]) -> str | None:
    """The tier a role's own picks establish — the median, so one outlier cannot define the band
    it is an outlier from."""
    tiers = [t for p in prices if (t := tier_of(p))]
    if not tiers:
        return None
    idx = sorted(TIERS.index(t) for t in tiers)
    return TIERS[idx[len(idx) // 2]]


def tier_violations(cards: list[dict[str, Any]], *, max_distance: int = 1) -> list[dict[str, Any]]:
    """Cards sitting more than `max_distance` bands from their own role's tier.

    Grouped by CATEGORY, which is the role. Adjacent bands are allowed on purpose: accessible
    beside premium is a normal wardrobe, and budget beside luxury in the same slot is not.
    """
    by_role: dict[str, list[dict[str, Any]]] = {}
    for c in cards:
        by_role.setdefault(str(c.get("category") or ""), []).append(c)

    out: list[dict[str, Any]] = []
    for role, group in by_role.items():
        if len(group) < 2:
            continue  # one card defines no band
        base = role_tier([c.get("price") for c in group])
        for c in group:
            t = tier_of(c.get("price"))
            d = tier_distance(t, base)
            if d is not None and d > max_distance:
                out.append(
                    {
                        "role": role,
                        "title": c.get("title"),
                        "brand": c.get("brand"),
                        "price": c.get("price"),
                        "tier": t,
                        "role_tier": base,
                        "distance": d,
                        "reason": "tier_floor",
                    }
                )
    return out


def role_tier_drift(drops: list[list[dict[str, Any]]], *, max_distance: int = 1) -> list[dict[str, Any]]:
    """Roles whose tier MOVES between drops — a different failure from a conflict within one.

    `tier_violations` looks inside a single drop and catches elena's $20.61 skirt beside a $398
    one. It cannot catch omar, whose tee slot ran $12.00 in one drop and $68.00 in another:
    each drop is internally consistent and the slot still swings 5.7x, so he can never form a
    price expectation. Both are real and neither subsumes the other, which is why they are two
    functions rather than one with a mode.

    Deliberately reports the SPAN of bands a role occupied across the run, not a per-card
    verdict — the offending card is whichever drop you happen to be standing in.
    """
    seen: dict[str, list[str]] = {}
    for drop in drops:
        by_role: dict[str, list[Any]] = {}
        for c in drop:
            by_role.setdefault(str(c.get("category") or ""), []).append(c.get("price"))
        for role, prices in by_role.items():
            t = role_tier(prices)
            if t:
                seen.setdefault(role, []).append(t)

    out: list[dict[str, Any]] = []
    for role, tiers in seen.items():
        if len(tiers) < 2:
            continue
        idx = [TIERS.index(t) for t in tiers]
        span = max(idx) - min(idx)
        if span > max_distance:
            out.append(
                {
                    "role": role,
                    "tiers": tiers,
                    "span": span,
                    "low": TIERS[min(idx)],
                    "high": TIERS[max(idx)],
                    "reason": "tier_drift",
                }
            )
    return out


def persona_register_violations(
    cards: list[dict[str, Any]], declared: str, *, max_distance: int = 1
) -> list[dict[str, Any]]:
    """Cards more than `max_distance` bands below the register the PERSONA declared.

    THE THIRD LEVEL, and on this artifact it is the one that bites. Measured over all 192
    drops, within-role conflicts inside a single drop are 0 of 192 — a drop rarely carries two
    cards of the same category, so the rule is correct and almost never fires. The reviewers'
    own examples are not within-role at all: elena's $20.61 skirt beside a $398 blazer is skirt
    vs blazer, two roles. What they have in common is a card far below the register the brief
    states, which is what this measures.

    richard's brief is "investment pieces, nothing trend-driven" and he received $39 Kotn
    basics. theo's is "quiet old money" and he received a $47.40 Tommy Hilfiger watch and a
    Groove Life belt. Neither is a within-role conflict; both are the feed ignoring a stated
    tier.

    ONE-SIDED ON PURPOSE. Only cards BELOW the declared register are reported. Serving someone
    something better than they asked for is not the failure being fixed, and flagging it would
    turn this into the high-low ban the plan explicitly rules out.
    """
    if declared not in TIERS:
        return []
    want = TIERS.index(declared)
    out: list[dict[str, Any]] = []
    for c in cards:
        t = tier_of(c.get("price"))
        if t and (want - TIERS.index(t)) > max_distance:
            out.append(
                {
                    "title": c.get("title"),
                    "brand": c.get("brand"),
                    "price": c.get("price"),
                    "tier": t,
                    "declared": declared,
                    "distance": want - TIERS.index(t),
                    "reason": "below_declared_register",
                }
            )
    return out


def accessory_floor_ok(card: dict[str, Any], *, in_graph: bool) -> tuple[bool, str]:
    """Whether an ACCESSORY card clears the source-confidence floor. (ok, reason).

    THE ASYMMETRY IS THE POINT. A garment from an unknown storefront is usually still a
    garment; an accessory from one is where the run produced Boots N Bags Heaven watches and
    Dutyman® police duty belts against a British-heritage brief. Accessories are ~19% of every
    feed and run at 0.60 graph coverage against garments' 0.90, so the same tolerance buys much
    less here.

    A GRAPH VOUCH IS THE POSITIVE SIGNAL, because the tier system has none: `unclassified` was
    98.4% of the run and is mostly legitimate DTC (Taylor Stitch, Buck Mason, Alex Mill), so
    "not a bad tier" cannot mean "good". A vouched brand passes regardless of tier; an unvouched
    one passes only if its tier is not one of the weak ones.
    """
    if str(card.get("category") or "") not in ACCESSORY_CATEGORIES:
        return True, ""
    if in_graph:
        return True, ""
    tier = str(card.get("source_tier") or "")
    if tier in _WEAK_SOURCE_TIERS:
        return False, f"accessory_floor:{tier}"
    if not tier or tier == "unclassified":
        return False, "accessory_floor:unvouched"
    return True, ""


# --------------------------------------------------------------------------- #
# Gate 4d — the vintage channel gate. A FOUNDER RULING, built so it is one value.
# --------------------------------------------------------------------------- #

_CURATED = frozenset({"curated_resale"})
_ALL_RESALE = frozenset({"curated_resale", "junk_resale"})


def vintage_unblocks(mode: str) -> frozenset[str]:
    """Which blocked source tiers a `channel_condition: vintage` intent may reach.

    none     C — nothing. finn and nina report the intent UNSERVABLE rather than being
             silently substituted. Zero build cost and still strictly better than today.
    curated  A — authenticated resale only. The floor holds everywhere else.
    all      B — junk resale too, scoped to a vintage intent.

    Unknown values fall to `none`, loudly. A typo must not silently open a source floor.
    """
    m = (mode or "none").strip().lower()
    if m == "curated":
        return _CURATED
    if m == "all":
        return _ALL_RESALE
    if m != "none":
        logger.warning("tier_floor: unknown EURA_MART_VINTAGE_UNBLOCK %r — treating as 'none'", mode)
    return frozenset()


def vintage_title_only(card: dict[str, Any]) -> bool:
    """True when a card claims 'vintage' in its TITLE but is newly manufactured.

    Independent of the ruling above, and it applies whichever way that lands. nina's typed feed
    returned "VINTAGE *PRISTINE* 1960's Women's Off-White Slip" alongside new stock, and a
    marketing adjective must not satisfy a condition intent — otherwise "vintage-inspired" new
    goods are the cheapest way to look like the segment is served while it is not.
    """
    title = str(card.get("title") or "").lower()
    if "vintage" not in title:
        return False
    tier = str(card.get("source_tier") or "")
    return tier not in _ALL_RESALE
