"""Grader — scores engine output on six axes.

    1. retrieval_correctness  deterministic   did it return the actual product?
    2. constraint_satisfaction deterministic   color / budget / size hard filters
    3. taste_alignment        LLM judge        right brand tier + sensible order
    4. junk_rate              deterministic   % marketplace/dropship garbage
    5. legitimacy             deterministic   real brand vs dropshipper source
    6. link_validity          deterministic*  URL resolves + affiliate-wrapped

Rule (from the spec): only taste uses an LLM. Everything a regex can grade, a
regex grades. The deterministic axes are pure and offline. Two axes are opt-in
because they reach outside the process:
  - taste_alignment calls an LLM (skipped, applicable=False, if no key/client),
  - link_validity makes HTTP HEAD requests (only when check_links=True).

A vouched-intent auxiliary signal — allowlist_compliance — is computed
deterministically from the brand graph and reported as a DIAGNOSTIC. It carries no
weight in any intent (`4c16050f`); `legitimacy` replaced it in the vouched overall.
The legitimacy axis is a deterministic check ON the taste judge (it can't tell a
real brand from a dropshipper); it's reported on every run and surfaced in the
A/B per-axis deltas, but stays out of the weighted overall for now — folding it
in is a follow-up once baseline data sets the weight.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from services.mart.harness.domains import (
    classify_source,
    domain_of,
    is_affiliate_link,
    is_known_dropship,
    normalize_tokens,
)
from services.mart.harness.engine import Product, resolve_query_gender

logger = logging.getLogger(__name__)


@dataclass
class AxisResult:
    name: str
    applicable: bool
    score: float | None  # 0..1, higher is better; None when not applicable
    detail: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Axis 1 — retrieval correctness (deterministic; only when spec.expected present)
# ---------------------------------------------------------------------------


def _alnum(text: str) -> str:
    """Punctuation-insensitive normalize for brand matching: 'Dr. Martens' and
    'dr_martens' both reduce to 'dr martens'."""
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _product_matches_expected(p: Product, expected: Any) -> bool:
    title = normalize_tokens(p.title)
    if expected.brand:
        want = _alnum(expected.brand)
        # Brand may live in the brand field or the title (SerpAPI is inconsistent),
        # and either may carry punctuation ('Dr. Martens') — compare alnum-only.
        if want and want not in _alnum(p.brand) and want not in _alnum(p.title):
            return False
    for tok in expected.must_include:
        if normalize_tokens(tok) not in title:
            return False
    return all(normalize_tokens(tok) not in title for tok in expected.must_exclude)


def grade_retrieval(products: list[Product], spec: Any) -> AxisResult:
    expected = spec.expected
    if expected is None:
        return AxisResult(
            "retrieval_correctness",
            applicable=False,
            score=None,
            detail={"reason": "no expected product (described/vouched spec)"},
        )
    matches = [i for i, p in enumerate(products) if _product_matches_expected(p, expected)]
    first_rank = (matches[0] + 1) if matches else None  # 1-indexed
    if first_rank is None:
        score = 0.0
    elif first_rank == 1:
        score = 1.0
    elif first_rank <= 3:
        score = 0.7
    else:
        score = 0.4
    return AxisResult(
        "retrieval_correctness",
        applicable=True,
        score=score,
        detail={
            "hit": bool(matches),
            "first_match_rank": first_rank,
            "match_count": len(matches),
            "total": len(products),
            "matched_product_ids": [products[i].product_id for i in matches],
        },
    )


# ---------------------------------------------------------------------------
# Axis 2 — constraint satisfaction (deterministic)
# ---------------------------------------------------------------------------


def _check_constraints(p: Product, constraints: dict[str, Any]) -> dict[str, str]:
    """Per-product verdicts: 'pass' | 'fail' | 'unknown' per checkable constraint.
    'unknown' = not gradeable from SerpAPI data (e.g. size is a PDP attribute,
    or a currency mismatch makes a budget comparison meaningless)."""
    title = normalize_tokens(p.title)
    out: dict[str, str] = {}

    color = constraints.get("color")
    if color:
        out["color"] = "pass" if normalize_tokens(color) in title else "fail"

    budget = constraints.get("budget_max")
    if budget is not None:
        spec_cur = (constraints.get("currency") or "").upper() or None
        if p.price_amount is None:
            out["budget"] = "unknown"
        elif spec_cur and p.price_currency and spec_cur != p.price_currency.upper():
            out["budget"] = "unknown"  # don't compare GBP budget to a USD price
        else:
            out["budget"] = "pass" if p.price_amount <= float(budget) else "fail"

    size = constraints.get("size")
    if size:
        # SerpAPI shopping titles rarely carry size; treat absence as not-checkable
        # rather than a fail (avoids punishing the engine for missing PDP data).
        norm_size = normalize_tokens(size)
        out["size"] = "pass" if norm_size in title else "unknown"

    return out


def grade_constraints(products: list[Product], spec: Any) -> AxisResult:
    constraints = spec.constraints or {}
    checkable = [k for k in ("color", "budget_max", "size") if constraints.get(k) is not None]
    if not checkable:
        return AxisResult(
            "constraint_satisfaction",
            applicable=False,
            score=None,
            detail={"reason": "no hard constraints on this spec"},
        )
    per_product = [_check_constraints(p, constraints) for p in products]
    # A product is "satisfying" if it has no 'fail' on any checkable constraint.
    # 'unknown' does not count against it.
    satisfying = sum(1 for v in per_product if "fail" not in v.values())
    total = len(products) or 1
    tally: Counter[str] = Counter()
    for v in per_product:
        for cons, verdict in v.items():
            tally[f"{cons}:{verdict}"] += 1
    return AxisResult(
        "constraint_satisfaction",
        applicable=True,
        score=satisfying / total,
        detail={
            "satisfying": satisfying,
            "total": len(products),
            "verdict_tally": dict(tally),
            "per_product": per_product,
        },
    )


# ---------------------------------------------------------------------------
# Axis 4 — junk rate (deterministic). Records the full domain histogram so the
# blocklist gets tuned from real baseline traffic.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Axis — price sanity (deterministic, provenance-INDEPENDENT)
# ---------------------------------------------------------------------------

# Fraction of a category's authored band below which a listing is not plausibly the thing it
# claims to be. MEASURED against the bands in `brand_gate._CATEGORY_PRICE_BAND`: `tees` bands at
# $70, so the floor is $7 — below that a "merino tee" is a counterfeit, a doll-sized listing, or
# a dropship bait price. `outerwear` bands at $300 -> $30, which a real coat clears everywhere
# including deep clearance.
#
# DELIBERATELY LOOSE. The false-flag direction is the dangerous one, exactly as
# `retrieval/guard.py` argues for silhouettes: a missed implausible price shows one bad card, a
# false flag penalises a genuine sale item and nothing downstream can tell the two apart. One
# tenth of the band is well under any legitimate clearance and still catches the $4 "wool coat".
_PRICE_FLOOR_FRACTION = 0.10


def grade_price_sanity(products: list[Product], spec: Any) -> AxisResult:
    """Share of results whose price is PLAUSIBLE for the category they were retrieved for.

    THE GAP THIS FILLS. `constraint_satisfaction` checks the CEILING (is it within budget) and
    the engine's constraint filter enforces the same direction. Nothing checked the FLOOR — and
    the floor is where counterfeits, dropship listings and mis-categorised accessories live. A
    $12 "cashmere overcoat" passes every existing axis: it is in budget, it is not junk by
    domain, its silhouette is right, and the taste judge sees a plausible title.

    PROVENANCE-INDEPENDENT BY CONSTRUCTION, which is the reason it exists. It reads only the
    listing's own price and the category's authored band — never the brand graph, never the
    brand at all. So it is a quality signal that a widened, off-graph feed can win on, unlike
    `allowlist_compliance`, which an off-graph result can only ever lose.

    `unknown` (no price, or a category with no band) is NOT a failure — same discipline as
    `_check_constraints`' size check. An unbanded category yields applicable=False rather than a
    vacuous 1.0, so a missing band reads as "not measured" instead of "measured as perfect".
    """
    from services.mart.harness.brand_gate import price_band_for

    category = getattr(spec, "category", None)
    band = price_band_for(category)
    if band is None:
        return AxisResult(
            "price_sanity",
            applicable=False,
            score=None,
            detail={"reason": f"no authored price band for category {category!r}"},
        )
    floor = band * _PRICE_FLOOR_FRACTION
    checked = [p for p in products if p.price_amount is not None and p.price_amount > 0]
    if not checked:
        return AxisResult(
            "price_sanity",
            applicable=False,
            score=None,
            detail={"reason": "no priced results", "band": band, "floor": floor, "total": len(products)},
        )
    implausible = [p for p in checked if p.price_amount < floor]
    return AxisResult(
        "price_sanity",
        applicable=True,
        score=1.0 - len(implausible) / len(checked),
        detail={
            "band": band,
            "floor": round(floor, 2),
            "checked": len(checked),
            "unpriced": len(products) - len(checked),
            "implausible": len(implausible),
            "examples": [{"title": p.title[:60], "price": p.price_amount, "source": p.source} for p in implausible[:3]],
        },
    )


def grade_junk(products: list[Product]) -> AxisResult:
    if not products:
        return AxisResult(
            "junk_rate", applicable=True, score=1.0, detail={"reason": "no results", "junk_count": 0, "total": 0}
        )
    classes: list[str] = []
    histogram: Counter[str] = Counter()
    for p in products:
        # Classify on DOMAIN + merchant-NAME (CD #240), so display-name sources are caught.
        classes.append(classify_source(p.source, p.product_url, p.brand, p.title))
        histogram[(p.source or p.domain or "unknown")] += 1
    total = len(products)
    junk = classes.count("junk")  # scam marketplaces only (aliexpress/temu) — the junk_rate score
    return AxisResult(
        "junk_rate",
        applicable=True,
        score=1.0 - junk / total,  # higher score = less junk
        detail={
            "junk_count": junk,
            "marketplace_count": classes.count("marketplace"),
            "junk_resale_count": classes.count("junk_resale"),
            "curated_resale_count": classes.count("curated_resale"),
            "low_credibility_count": classes.count("low_credibility"),  # CD Pass A tier
            "ok_count": classes.count("ok"),
            "total": total,
            "junk_rate": junk / total,
            "source_histogram": dict(histogram),  # for baseline-driven tuning
        },
    )


# ---------------------------------------------------------------------------
# Allowlist compliance (deterministic, vouched-intent auxiliary signal)
# ---------------------------------------------------------------------------


def grade_allowlist(products: list[Product]) -> AxisResult:
    """Fraction of results whose brand resolves to a brand-graph record. Read-only
    use of the brand graph (Marcus's data).

    DIAGNOSTIC ONLY — this axis carries ZERO weight in every intent (see `_WEIGHTS`).
    The docstring said "used in the vouched overall weighting" for two months after
    `4c16050f` removed it from the table, and that sentence is part of why a stale
    comment in `brand_graph_schema` kept `floor` mode unassigned on a precondition
    that had already been met. `legitimacy` carries the source-quality signal now.

    It is also a BINARY membership test against the WHOLE graph, not the gate's
    selected brands: a Filson item on filson.com and a dropship listing both score 0
    if the brand is off-graph. That is exactly the circularity it was demoted for, so
    read it as "how much of this result set did we curate", never as a quality score.
    """
    try:
        from services.fashion.brand_graph import get_brand_graph

        graph = get_brand_graph()
    except Exception as e:  # graph optional; never crash grading
        logger.warning(f"brand graph unavailable for allowlist axis: {e}")
        return AxisResult(
            "allowlist_compliance", applicable=False, score=None, detail={"reason": f"brand graph unavailable: {e}"}
        )
    if not products:
        return AxisResult("allowlist_compliance", applicable=True, score=0.0, detail={"on_allowlist": 0, "total": 0})
    on = 0
    matched: list[str] = []
    for p in products:
        rec = graph.get_brand(p.brand) if p.brand else None
        if rec is None:
            # Fall back to detecting any graph brand named in the title.
            hits = graph.detect_brands_in_text(p.title, max_brands=1)
            rec = hits[0] if hits else None
        if rec is not None:
            on += 1
            matched.append(str(rec.get("brand", "")))
    total = len(products)
    return AxisResult(
        "allowlist_compliance",
        applicable=True,
        score=on / total,
        detail={"on_allowlist": on, "total": total, "matched_brands": matched},
    )


# ---------------------------------------------------------------------------
# Axis 6 — legitimacy (deterministic; independent of the taste-judge LLM)
#
# The taste judge can't tell a real brand from a dropshipper — it scored Pomuyoo
# and Cicinia 0.9 on style. For OPEN intent there's no allowlist guard, so junk is
# otherwise undefended. This axis grades source legitimacy with pure rules, never
# the LLM, so it's a check ON the taste judge, not a derivative of it.
#
# Per-product score, highest-confidence signal wins:
#   1.00  on the curated brand graph        — Eura's actual vouch
#   0.80  own-domain retailer, off-graph    — brand sells on its own site (Filson)
#   0.55  curated resale (authenticated)    — Grailed/The RealReal: checked AFTER graph
#   0.50  unrecognized retailer             — neutral, neither flagged nor vouched
#   0.45  mixed-provenance marketplace      — amazon/etsy/walmart, uncertain seller
#   0.40  value / fast-fashion (caveated)   — Romwe/Zaful: real cheap goods, recommendable w/ caveat
#   0.35  junk resale                       — eBay/Poshmark/Mercari: checked BEFORE graph
#   0.30  low-credibility retailer          — MensUSA/Fashion Nova/SHEIN: real but a stylist won't vouch
#   0.10  junk marketplace                  — aliexpress/temu/... (scam-seller risk)
#   0.00  authored known-scam blocklist     — Pomuyoo/Cicinia/Suits Outlets/...
#
# The two resale tiers (CD #240) sit on OPPOSITE sides of the graph vouch. JUNK resale
# (unauthenticated P2P) is checked BEFORE the graph — a stranger's eBay listing of a graph
# brand could be counterfeit, so provenance OVERRIDES the vouch (0.35). CURATED resale
# (authenticated: Grailed/The RealReal) is checked AFTER the graph — a graph brand there
# keeps 1.0, a non-graph brand scores 0.55 (a real, recommendable source). Source class is
# resolved by `classify_source` (domain AND merchant-name), so SerpAPI display-name sources
# are caught, not just literal domains (#237). scam (0.00) vs value (0.40) is the other key
# split: a scam ships garbage; value ships the real (cheap) item, recommendable w/ caveat.
# ---------------------------------------------------------------------------

_LEGIT_GRAPH_BRAND = 1.0
_LEGIT_OWN_DOMAIN = 0.8
_LEGIT_CURATED_RESALE = 0.55  # CD #240 — authenticated resale, above neutral, below own-domain
_LEGIT_NEUTRAL = 0.5
_LEGIT_MARKETPLACE = 0.45
_LEGIT_VALUE = 0.4
_LEGIT_LOW_CREDIBILITY = 0.3  # CD Pass A — real goods, untrusted retailer (MensUSA/Fashion Nova/SHEIN)
_LEGIT_RESALE = 0.35  # CD #233 D4 / #240 — JUNK (unauthenticated) P2P resale
_LEGIT_JUNK = 0.1
_LEGIT_DROPSHIP = 0.0


def _brand_token_in_host(brand: str, host: str) -> bool:
    """True if the brand name (alnum-collapsed) appears in the host — an own-domain
    signal (a real retailer selling on its own site), even when off-graph. Requires
    >=4 chars to avoid 'gap'/'cos'-style false positives against arbitrary hosts."""
    b = re.sub(r"[^a-z0-9]", "", (brand or "").lower())
    h = re.sub(r"[^a-z0-9]", "", (host or "").lower())
    return len(b) >= 4 and b in h


def _legitimacy_for(p: Product, graph: Any) -> tuple[float, str]:
    host = domain_of(p.product_url) or (p.source or "")
    # 1. Authored known-SCAM blocklist — strongest negative, LLM-independent.
    if is_known_dropship(p.source, p.brand, host, p.title):
        return _LEGIT_DROPSHIP, "known scam storefront (authored blocklist)"
    # Source class from DOMAIN and merchant-NAME (CD #240) — catches SerpAPI display-name
    # sources ("eBay - discount-gifts") that a domain-only check misses (#237).
    verdict = classify_source(p.source, p.product_url, p.brand, p.title)
    # 2. Junk marketplace (aliexpress/temu) — scam-seller risk.
    if verdict == "junk":
        return _LEGIT_JUNK, "junk marketplace (scam-seller risk)"
    # 2b. Cheap-but-real value / fast-fashion — real goods, recommendable w/ caveat.
    if verdict == "value":
        return _LEGIT_VALUE, "value / fast-fashion (real but cheap — caveat)"
    # 2b-ii. LOW-CREDIBILITY retailer (CD Pass A) — real goods but a source a stylist would never
    # vouch (MensUSA/Fashion Nova/SHEIN). Checked BEFORE the graph so a graph-listed name (SHEIN is
    # in the graph) can't vouch the RETAILER to 1.0 — the seller's credibility overrides the brand.
    # Demote-only downstream (never dropped by the legitimacy filter, which drops only scam + junk).
    if verdict == "low_credibility":
        return _LEGIT_LOW_CREDIBILITY, "low-credibility retailer (real but untrusted — avoid)"
    # 2c. JUNK resale (CD #240) — checked BEFORE the graph vouch: an unauthenticated P2P
    # listing (eBay/Poshmark) of a graph brand could be counterfeit, so provenance OVERRIDES
    # the brand (0.35). This also keeps the source-quality DROP visible in the eval.
    if verdict == "junk_resale":
        return _LEGIT_RESALE, "junk resale (unauthenticated P2P, wrong provenance)"
    # 3. On the curated brand graph — Eura's vouch (strongest positive).
    if graph is not None:
        rec = graph.get_brand(p.brand) if p.brand else None
        if rec is None and p.title:
            hits = graph.detect_brands_in_text(p.title, max_brands=1)
            rec = hits[0] if hits else None
        if rec is not None:
            return _LEGIT_GRAPH_BRAND, f"brand graph: {rec.get('brand', '')}"
    # 3b. CURATED resale (CD #240) — checked AFTER the graph: authenticated marketplaces
    # (Grailed/The RealReal) are a real source Eura recommends. A graph brand there already
    # returned 1.0 above; a non-graph brand scores 0.55 (above neutral/marketplace).
    if verdict == "curated_resale":
        return _LEGIT_CURATED_RESALE, "curated resale (authenticated marketplace)"
    # 4. Mixed-provenance marketplace — uncertain seller, not vouched.
    if verdict == "marketplace":
        return _LEGIT_MARKETPLACE, "mixed-provenance marketplace"
    # 5. Own-domain retailer, off-graph — a real brand site we just don't vouch yet.
    if _brand_token_in_host(p.brand, host):
        return _LEGIT_OWN_DOMAIN, "own-domain retailer (off-graph)"
    # 6. Unrecognized but not flagged — neutral.
    return _LEGIT_NEUTRAL, "unrecognized retailer"


def grade_legitimacy(products: list[Product]) -> AxisResult:
    """Mean per-product source legitimacy. Deterministic; the brand graph is used
    read-only and is optional (the authored blocklist + domain heuristics still
    score without it). Empty results are vacuously legit (nothing dubious shown)."""
    if not products:
        return AxisResult("legitimacy", applicable=True, score=1.0, detail={"reason": "no results", "total": 0})
    try:
        from services.fashion.brand_graph import get_brand_graph

        graph: Any = get_brand_graph()
    except Exception as e:  # graph optional; blocklist + heuristics still apply
        logger.warning(f"brand graph unavailable for legitimacy axis: {e}")
        graph = None

    scores: list[float] = []
    reasons: Counter[str] = Counter()
    per_product: list[dict[str, Any]] = []
    dropship: list[str] = []
    for p in products:
        score, reason = _legitimacy_for(p, graph)
        scores.append(score)
        reasons[reason.split(":")[0]] += 1
        per_product.append({"source": p.source or p.brand or p.domain, "score": score, "reason": reason})
        if score == _LEGIT_DROPSHIP:
            dropship.append(p.source or p.brand or p.title)
    total = len(products)
    return AxisResult(
        "legitimacy",
        applicable=True,
        score=sum(scores) / total,
        detail={
            "total": total,
            "mean": sum(scores) / total,
            "reason_histogram": dict(reasons),
            "flagged_dropship": dropship,
            "graph_available": graph is not None,
            "per_product": per_product,
        },
    )


# ---------------------------------------------------------------------------
# Axis 5 — link validity (deterministic; network opt-in)
# ---------------------------------------------------------------------------


def grade_links(products: list[Product], *, check_links: bool = False, timeout: float = 4.0) -> AxisResult:
    """Affiliate-wrap rate is always computed (cheap, offline). URL resolution is
    only checked when check_links=True (it makes HTTP requests). In Phase 1 the
    affiliate rate is expected near zero — the wrapper is Phase 3 — so resolution
    drives the score and affiliate rate is reported, not penalized."""
    if not products:
        return AxisResult(
            "link_validity", applicable=True, score=1.0, detail={"total": 0, "checked_resolution": check_links}
        )
    total = len(products)
    affiliate = sum(1 for p in products if is_affiliate_link(p.product_url))
    detail: dict[str, Any] = {
        "total": total,
        "affiliate_count": affiliate,
        "affiliate_rate": affiliate / total,
        "checked_resolution": check_links,
    }
    if not check_links:
        # Score on link presence only (a result with no URL is unusable).
        present = sum(1 for p in products if p.product_url.strip())
        detail["present_count"] = present
        return AxisResult("link_validity", applicable=True, score=present / total, detail=detail)

    import requests as _requests

    resolved = 0
    for p in products:
        url = p.product_url.strip()
        if not url:
            continue
        try:
            r = _requests.head(url, timeout=timeout, allow_redirects=True)
            if r.status_code < 400:
                resolved += 1
            elif r.status_code in (403, 405):  # some hosts reject HEAD; try GET
                r2 = _requests.get(url, timeout=timeout, allow_redirects=True, stream=True)
                if r2.status_code < 400:
                    resolved += 1
        except _requests.RequestException:
            continue
    detail["resolved_count"] = resolved
    return AxisResult("link_validity", applicable=True, score=resolved / total, detail=detail)


# ---------------------------------------------------------------------------
# Axis 3 — taste alignment (LLM judge; the only subjective axis)
# ---------------------------------------------------------------------------

_TASTE_TASK = "batch_scoring"  # routes to gpt-4o-mini via model_router


def build_taste_prompt(products: list[Product], spec: Any, *, top_k: int = 3) -> str:
    """The taste-judge prompt. Pure + deterministic given (spec, products) — so it
    doubles as the cache key for frozen taste judgments (same prompt -> same score)."""
    user = spec.user_context or {}
    judged = products[:top_k]
    lines = [
        f"{i + 1}. {p.title} | brand={p.brand or '?'} | {p.raw_price or '?'} | source={p.source or '?'}"
        for i, p in enumerate(judged)
    ]
    # Audience is per-account (gender), mirroring the engine's gendered search. The
    # garment gate must check the SAME audience the search was built for, or it zeroes
    # legitimate results (a women's account got women's items flagged wrong-audience).
    # Default men's (men-first launch). An explicit cross-gender cue in the query
    # overrides the account prior for this query (fluid case) — resolved the SAME way as
    # the engine, so the gate audience tracks what was actually searched.
    account = user.get("gender") if user.get("gender") in ("men", "women") else "men"
    gender = resolve_query_gender(getattr(spec, "query", "") or "", account)
    aud = "MEN'S" if gender == "men" else "WOMEN'S"
    wrong_aud = "women's" if gender == "men" else "men's"
    return (
        "You are grading how well a shopping result set fits ONE user's taste.\n"
        f"User taste identity: {user.get('taste_identity')}\n"
        f"Budget tier: {user.get('budget_tier', 'unspecified')}\n"
        f"Known gaps: {', '.join(user.get('known_gaps', [])) or 'none'}\n"
        f"They searched for: {spec.query!r}\n\n"
        "Top results:\n" + "\n".join(lines) + "\n\n"
        "Judge brand-tier fit and whether the ordering is sensible for THIS user "
        "(not generic quality). SEPARATELY, set garment_ok for each item. garment_ok "
        "is ONLY about garment TYPE and AUDIENCE — IGNORE style/vibe, price, and brand "
        "for this flag (those are judged elsewhere). Set garment_ok=false ONLY when the "
        "item is a fundamentally DIFFERENT TYPE of garment than asked (e.g. a t-shirt or "
        "shorts when they asked for a sweater; a belt when they asked for a jacket) OR a "
        f"kids'/boys'/girls'/toddler/{wrong_aud} item (this is a {aud} adult shopper). A "
        f"{aud.lower()} item of the RIGHT type is garment_ok=true even if its style or price "
        f"isn't ideal (e.g. a {aud.lower()} jacket for a jacket/outerwear request is true). "
        "Respond ONLY with "
        'JSON: {"score": 0.0-1.0, "reasoning": "one sentence", '
        '"per_item": [{"rank": 1, "verdict": "keep|cut", "garment_ok": true, "why": "few words"}]}'
    )


# A taste judge: prompt -> raw JSON content string. The default hits the LLM; a
# frozen one (see harness.frozen) replays recorded content for a deterministic A/B.
TasteJudgeFn = Callable[[str], Awaitable[str]]


async def _default_taste_judge(prompt: str) -> str:
    """Real taste judge — one gpt-4o-mini call (temp 0). Raises if no client/key."""
    from services.llm.model_router import get_client, get_model_for_task

    client = get_client(_TASTE_TASK)
    model = get_model_for_task(_TASTE_TASK)
    resp = await client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=400,
    )
    return (resp.choices[0].message.content or "").strip()


async def grade_taste(
    products: list[Product], spec: Any, *, top_k: int = 3, judge_fn: TasteJudgeFn | None = None
) -> AxisResult:
    """Taste-fit axis. `judge_fn` (prompt -> raw JSON) is injectable: the default
    calls the LLM; a frozen judge replays recorded content so the A/B is deterministic."""
    taste = (spec.user_context or {}).get("taste_identity")
    if not taste:
        return AxisResult(
            "taste_alignment", applicable=False, score=None, detail={"reason": "no taste_identity on spec"}
        )
    if not products:
        return AxisResult("taste_alignment", applicable=True, score=0.0, detail={"reason": "no results to judge"})

    judge = judge_fn or _default_taste_judge
    prompt = build_taste_prompt(products, spec, top_k=top_k)
    try:
        content = (await judge(prompt)).strip()
        if content.startswith("```"):
            content = content.strip("`").split("\n", 1)[-1]  # strip ``` / ```json fence
        data = json.loads(content)
        score = max(0.0, min(1.0, float(data.get("score"))))
        per_item = data.get("per_item", []) or []
        # SCORE MULTIPLIER, NOT A FILTER (CD board #11). This has been called a "hard gate" since
        # it landed, and the name is wrong in the way that matters: nothing is removed here. A
        # wrong-garment / wrong-audience item still SHIPS — `aggregate()` just multiplies the
        # overall by garment_correct_rate, so the need scores badly while the item survives.
        # The only thing that actually REMOVES a wrong-gender item is `engine._apply_gender_filter`
        # (a title-token regex with a min_results=3 backfill floor), and it is a different
        # mechanism in a different module. Two things shared one name across every doc in this
        # workstream, which is how a "gate" nobody could find kept being assumed to be doing work.
        # garment_correct_rate = share of judged items that are OK; a missing flag reads as OK.
        judged = per_item or [{}] * len(products[:top_k])
        ok = sum(1 for it in judged if it.get("garment_ok", True) is not False)
        garment_rate = ok / len(judged) if judged else 1.0
        return AxisResult(
            "taste_alignment",
            applicable=True,
            score=score,
            detail={
                "reasoning": data.get("reasoning", ""),
                "per_item": per_item,
                "judged_count": len(products[:top_k]),
                "garment_correct_rate": round(garment_rate, 3),
                "frozen": judge_fn is not None,
            },
        )
    except Exception as e:
        # No client/key (default judge) or a bad/missing recording (frozen) — skip.
        logger.warning(f"taste judge unavailable/failed: {e}")
        return AxisResult("taste_alignment", applicable=False, score=None, detail={"reason": f"taste judge: {e}"})


# ---------------------------------------------------------------------------
# Aggregate — intent-weighted overall over the applicable axes
# ---------------------------------------------------------------------------

# Weights per intent. link_validity is intentionally excluded from the overall
# (network-dependent + affiliate wrap is Phase 3); it's reported standalone.
#
# "Good" for a vouched request = taste-appropriate + legitimate source + in budget —
# NOT "is it one of the brands we curated." allowlist_compliance (pure graph
# MEMBERSHIP) is computed + reported but DELIBERATELY UNWEIGHTED: at 0.30 it made 30%
# of the score "did we curate it," which structurally locked open-web `floor` out and
# penalized the product for an incomplete graph (CD, 2026-06-16). legitimacy carries
# the source-QUALITY signal instead — it credits an off-graph legit retailer highly
# (own-domain 0.8, neutral 0.5) and only a mild bonus for being on the graph (1.0),
# so membership is a weak positive, not a gate. This is what lets floor get a fair
# trial once it's re-evaluated on the frozen fixture.
_WEIGHTS: dict[str, dict[str, float]] = {
    "open": {
        "retrieval_correctness": 0.35,
        "constraint_satisfaction": 0.30,
        "junk_rate": 0.25,
        "taste_alignment": 0.10,
    },
    "vouched": {
        "taste_alignment": 0.40,
        "legitimacy": 0.30,  # source QUALITY (membership-light), replaces allowlist_compliance
        "constraint_satisfaction": 0.20,
        "junk_rate": 0.10,
    },
}


def aggregate(axes: list[AxisResult], intent: str) -> dict[str, Any]:
    weights = _WEIGHTS.get(intent, _WEIGHTS["open"])
    num = 0.0
    denom = 0.0
    used: dict[str, float] = {}
    by_name = {a.name: a for a in axes}
    for axis_name, w in weights.items():
        a = by_name.get(axis_name)
        if a is not None and a.applicable and a.score is not None:
            num += w * a.score
            denom += w
            used[axis_name] = a.score
    overall = (num / denom) if denom else None
    # SCORE MULTIPLIER, NOT A FILTER (CD board #11). A wrong-garment / wrong-audience result set
    # scores 0 — and still ships every one of its items. This multiplies the overall by the share
    # of garment-correct items (a missing rate => 1.0, no effect); it is not a weighted axis and it
    # is not a gate. Removal of wrong-gender items happens only in `engine._apply_gender_filter`.
    # The historical name "garment/audience hard-gate" conflated the two.
    taste = by_name.get("taste_alignment")
    garment_rate = (taste.detail or {}).get("garment_correct_rate") if taste and taste.applicable else None
    if overall is not None and garment_rate is not None:
        overall = overall * float(garment_rate)
    return {
        "intent": intent,
        "overall": overall,
        "garment_gate": garment_rate,
        "weighted_axes": used,
        "weight_coverage": denom,  # how much of the intended weight was gradeable
    }
