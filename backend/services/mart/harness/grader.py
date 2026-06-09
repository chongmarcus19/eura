"""Grader — scores engine output on five axes.

    1. retrieval_correctness  deterministic   did it return the actual product?
    2. constraint_satisfaction deterministic   color / budget / size hard filters
    3. taste_alignment        LLM judge        right brand tier + sensible order
    4. junk_rate              deterministic   % marketplace/dropship garbage
    5. link_validity          deterministic*  URL resolves + affiliate-wrapped

Rule (from the spec): only taste uses an LLM. Everything a regex can grade, a
regex grades. The deterministic axes are pure and offline. Two axes are opt-in
because they reach outside the process:
  - taste_alignment calls an LLM (skipped, applicable=False, if no key/client),
  - link_validity makes HTTP HEAD requests (only when check_links=True).

A vouched-intent auxiliary signal — allowlist_compliance — is computed
deterministically from the brand graph and folded into the vouched overall.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from services.mart.harness.domains import classify_domain, is_affiliate_link, normalize_tokens
from services.mart.harness.engine import Product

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


def grade_junk(products: list[Product]) -> AxisResult:
    if not products:
        return AxisResult(
            "junk_rate", applicable=True, score=1.0, detail={"reason": "no results", "junk_count": 0, "total": 0}
        )
    classes: list[str] = []
    histogram: Counter[str] = Counter()
    for p in products:
        # Classify on the merchant source first, then the product URL host.
        verdict = classify_domain(p.source)
        if verdict == "ok":
            verdict = classify_domain(p.product_url)
        classes.append(verdict)
        histogram[(p.source or p.domain or "unknown")] += 1
    total = len(products)
    junk = classes.count("junk")
    marketplace = classes.count("marketplace")
    return AxisResult(
        "junk_rate",
        applicable=True,
        score=1.0 - junk / total,  # higher score = less junk
        detail={
            "junk_count": junk,
            "marketplace_count": marketplace,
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
    use of the brand graph (Marcus's data). Used in the vouched overall weighting."""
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


async def grade_taste(products: list[Product], spec: Any, *, top_k: int = 3) -> AxisResult:
    user = spec.user_context or {}
    taste = user.get("taste_identity")
    if not taste:
        return AxisResult(
            "taste_alignment", applicable=False, score=None, detail={"reason": "no taste_identity on spec"}
        )
    if not products:
        return AxisResult("taste_alignment", applicable=True, score=0.0, detail={"reason": "no results to judge"})

    try:
        from services.llm.model_router import get_client, get_model_for_task

        client = get_client(_TASTE_TASK)
        model = get_model_for_task(_TASTE_TASK)
    except Exception as e:  # missing key etc. — skip gracefully
        return AxisResult(
            "taste_alignment", applicable=False, score=None, detail={"reason": f"LLM client unavailable: {e}"}
        )

    judged = products[:top_k]
    lines = [
        f"{i + 1}. {p.title} | brand={p.brand or '?'} | {p.raw_price or '?'} | source={p.source or '?'}"
        for i, p in enumerate(judged)
    ]
    prompt = (
        "You are grading how well a shopping result set fits ONE user's taste.\n"
        f"User taste identity: {taste}\n"
        f"Budget tier: {user.get('budget_tier', 'unspecified')}\n"
        f"Known gaps: {', '.join(user.get('known_gaps', [])) or 'none'}\n"
        f"They searched for: {spec.query!r}\n\n"
        "Top results:\n" + "\n".join(lines) + "\n\n"
        "Judge brand-tier fit and whether the ordering is sensible for THIS user "
        "(not generic quality). Respond ONLY with JSON: "
        '{"score": 0.0-1.0, "reasoning": "one sentence", '
        '"per_item": [{"rank": 1, "verdict": "keep|cut", "why": "few words"}]}'
    )
    try:
        resp = await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=400,
        )
        content = (resp.choices[0].message.content or "").strip()
        if content.startswith("```"):
            content = content.strip("`").split("\n", 1)[-1]  # strip ``` / ```json fence
        data = json.loads(content)
        score = float(data.get("score"))
        score = max(0.0, min(1.0, score))
        return AxisResult(
            "taste_alignment",
            applicable=True,
            score=score,
            detail={
                "reasoning": data.get("reasoning", ""),
                "per_item": data.get("per_item", []),
                "model": model,
                "judged_count": len(judged),
            },
        )
    except Exception as e:
        logger.warning(f"taste judge failed: {e}")
        return AxisResult("taste_alignment", applicable=False, score=None, detail={"reason": f"judge error: {e}"})


# ---------------------------------------------------------------------------
# Aggregate — intent-weighted overall over the applicable axes
# ---------------------------------------------------------------------------

# Weights per intent. link_validity is intentionally excluded from the overall
# (network-dependent + affiliate wrap is Phase 3); it's reported standalone.
_WEIGHTS: dict[str, dict[str, float]] = {
    "open": {
        "retrieval_correctness": 0.35,
        "constraint_satisfaction": 0.30,
        "junk_rate": 0.25,
        "taste_alignment": 0.10,
    },
    "vouched": {
        "taste_alignment": 0.40,
        "allowlist_compliance": 0.30,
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
    return {
        "intent": intent,
        "overall": overall,
        "weighted_axes": used,
        "weight_coverage": denom,  # how much of the intended weight was gradeable
    }
