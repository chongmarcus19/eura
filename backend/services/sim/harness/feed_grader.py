"""Feed grader — deterministic blend checks over the on-demand feed (plan §5.3, v1 axes).

The looks + feed grading already exist (`looks_grader.grade_look_set` runs INSIDE
`build_blended_feed`; each look entry carries its `grade`). This module adds the thin, deterministic
WHOLE-FEED checks v1 owns, and BRANCHES on `looks_included` (#292) so no persona ever yields an
ungraded feed:

  - composition (#165)   — looks_included <= requested, standalone present, NEVER all-looks.
  - rejection_avoidance  — no feed item matches a persona rejection term.
  - closet_awareness     — no GAP-origin need duplicates an ACTIVE closet row, matched on STRUCTURED
                           category/subcategory (never name tokens — CV descriptions won't literal-
                           match a query string; §5.3 / CD #289 fix (b)). N/A when no owns / no gaps.
  - look_coherence       — >=1 look: mean of each container's looks_grader set_coherence; 0 looks:
                           N/A (standalone-only, the honest degenerate path).

Taste-alignment axes are deliberately NOT here (that's `feed_judge`, run inside the blend). On a
BLANK persona taste-fit is N/A anyway (#289); composition + closet-awareness carry the grade.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

_STOPWORDS = frozenset({"a", "an", "the", "of", "pair", "some", "his", "my", "for", "with"})


@dataclass
class AxisResult:
    name: str
    applicable: bool
    score: float | None
    detail: dict[str, Any] = field(default_factory=dict)


def _tokens(text: Any) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", str(text or "").lower()) if t and t not in _STOPWORDS}


def _feed_products(blend: dict[str, Any]) -> list[dict[str, Any]]:
    """Every purchasable product across the feed — standalone items + products inside look
    containers — for the rejection sweep."""
    products: list[dict[str, Any]] = list(blend.get("items", []) or [])
    for le in blend.get("looks", []) or []:
        products.extend(le.get("items", []) or [])
    return products


def grade_composition(blend: dict[str, Any]) -> AxisResult:
    """#165: looks_included <= requested; never all-looks; feed non-empty; not over target size."""
    size = blend.get("size", 0)
    looks_inc = blend.get("looks_included", 0)
    standalone_inc = blend.get("standalone_included", 0)
    requested = blend.get("looks_requested", blend.get("looks_count", 0))
    checks = {
        "non_empty": size > 0,
        "looks_within_request": looks_inc <= requested,
        # never all-looks: if there IS a feed, at least one standalone piece (unless no standalone
        # was requested at all).
        "not_all_looks": standalone_inc >= 1 or blend.get("standalone_count", 0) == 0,
        "within_target": size <= blend.get("target_size", size),
    }
    score = sum(1 for v in checks.values() if v) / len(checks)
    return AxisResult("composition", True, round(score, 4), {"checks": checks, "ratio": blend.get("ratio")})


def grade_rejection_avoidance(blend: dict[str, Any], rejections: list[str]) -> AxisResult:
    """No feed product should match a rejection term (hard filter — CD #66)."""
    reject_tokens = set()
    for r in rejections or []:
        reject_tokens |= _tokens(r)
    products = _feed_products(blend)
    if not reject_tokens or not products:
        return AxisResult(
            "rejection_avoidance", False, None, {"rejections": len(rejections or []), "products": len(products)}
        )
    violations = []
    for p in products:
        ptoks = _tokens(p.get("title")) | _tokens(p.get("descriptor")) | _tokens(p.get("category"))
        hit = reject_tokens & ptoks
        if hit:
            violations.append({"title": p.get("title"), "matched": sorted(hit)})
    return AxisResult(
        "rejection_avoidance",
        True,
        round(1.0 - len(violations) / len(products), 4),
        {"products": len(products), "violations": violations},
    )


def _owned_structured_tokens(owns_rows: list[Any]) -> list[set[str]]:
    """Per owned item: its STRUCTURED category/subcategory tokens (+ color). Rows may be dicts
    (closet_db) or SeenItem-like objects (captured) — read both."""
    out: list[set[str]] = []
    for row in owns_rows or []:
        get = row.get if isinstance(row, dict) else (lambda k, r=row: getattr(r, k, None))
        toks = _tokens(get("category")) | _tokens(get("subcategory")) | _tokens(get("color"))
        if toks:
            out.append(toks)
    return out


def grade_closet_awareness(blend: dict[str, Any], owns_rows: list[Any]) -> AxisResult:
    """No GAP-origin need should duplicate an item the user already owns — matched on STRUCTURED
    category/subcategory tokens, never name substrings (§5.3)."""
    owned = _owned_structured_tokens(owns_rows)
    gaps = [it for it in (blend.get("items", []) or []) if it.get("origin") == "gap"]
    if not owned or not gaps:
        return AxisResult("closet_awareness", False, None, {"owned_items": len(owned), "gap_needs": len(gaps)})
    dups = []
    for g in gaps:
        gtoks = _tokens(g.get("category")) | _tokens(g.get("query")) | _tokens(g.get("title"))
        # A duplicate = the gap's category/subcategory tokens are covered by an owned item's tokens.
        for otoks in owned:
            shared = gtoks & otoks
            # require overlap on a garment noun (>=1 shared structured token) to call it a dup.
            if shared:
                dups.append({"gap": g.get("query") or g.get("title"), "matched_owned_tokens": sorted(shared)})
                break
    return AxisResult(
        "closet_awareness",
        True,
        round(1.0 - len(dups) / len(gaps), 4),
        {"gap_needs": len(gaps), "duplicated_owned": dups},
    )


def grade_look_coherence(blend: dict[str, Any]) -> AxisResult:
    """>=1 look container: mean of each container's looks_grader set_coherence (already computed
    inside build_blended_feed). 0 looks: N/A (standalone-only)."""
    looks = blend.get("looks", []) or []
    if not looks:
        return AxisResult("look_coherence", False, None, {"looks": 0, "note": "standalone-only feed"})
    coherences = []
    per_look = []
    for le in looks:
        grade = le.get("grade") or {}
        sc = grade.get("set_coherence")
        if sc is None:
            sc = le.get("set_coherence")
        per_look.append({"look_id": le.get("look_id"), "set_coherence": sc, "flags": grade.get("flags")})
        if sc is not None:
            coherences.append(sc)
    if not coherences:
        return AxisResult("look_coherence", False, None, {"looks": len(looks), "note": "no graded coherence"})
    return AxisResult(
        "look_coherence",
        True,
        round(sum(coherences) / len(coherences), 4),
        {"looks": len(looks), "per_look": per_look},
    )


def _origins_distribution(blend: dict[str, Any]) -> dict[str, int]:
    dist: dict[str, int] = {}
    for it in blend.get("items", []) or []:
        origin = it.get("origin") or "unknown"
        dist[origin] = dist.get(origin, 0) + 1
    return dist


def _source_distribution(blend: dict[str, Any]) -> dict[str, Any]:
    """CD Pass A — INSTRUMENT-ONLY source baseline (never changes rank/selection). Two reads over
    every purchasable product in the feed:

      - `tiers`: the classify_source histogram (ok / low_credibility / curated_resale / marketplace
        / value / junk_resale / junk) — how the source-quality classifier already sees the feed.
      - `unrecognized`: the sources that classify as 'ok' AND are NOT recognized by the same oracle
        `grader._legitimacy_for` uses (a brand-graph brand, or an own-domain retailer whose brand
        token is in the host). This separates a legit-but-small clean retailer from a genuine
        unknown — the baseline CD wants before deciding whether to demote unknowns.

    The brand graph is loaded lazily and defensively (mirrors grader.allowlist_compliance); with no
    graph, recognition falls back to the own-domain host check only, so every 'ok' source without a
    brand-in-host reads as unrecognized (an honest over-count, flagged by `graph_available`)."""
    from services.mart.harness.domains import classify_source, domain_of
    from services.mart.harness.grader import _brand_token_in_host

    graph = None
    try:
        from services.fashion.brand_graph import get_brand_graph

        graph = get_brand_graph()
    except Exception:  # graph optional; instrumentation must never crash grading
        graph = None

    def _recognized(brand: str, title: str, host: str) -> bool:
        if graph is not None:
            try:
                rec = graph.get_brand(brand) if brand else None
                if rec is None and title:
                    hits = graph.detect_brands_in_text(title, max_brands=1)
                    rec = hits[0] if hits else None
                if rec is not None:
                    return True
            except Exception:
                pass
        return _brand_token_in_host(brand, host)

    tiers: dict[str, int] = {}
    unrecognized: list[dict[str, str]] = []
    for p in _feed_products(blend):
        src = p.get("source") or ""
        url = p.get("url") or p.get("product_url") or ""
        brand = p.get("brand") or ""
        title = p.get("title") or ""
        tier = classify_source(src, url, brand, title)
        tiers[tier] = tiers.get(tier, 0) + 1
        if tier != "unclassified":
            continue  # already recognized AS a class (resale / marketplace / value / low_cred / junk)
        host = domain_of(p.get("retailer_url") or url)
        if not _recognized(brand, title, host):
            unrecognized.append({"source": src or brand or "?", "title": title})
    return {
        "tiers": tiers,
        "unrecognized_count": len(unrecognized),
        "unrecognized": unrecognized,
        "graph_available": graph is not None,
    }


def grade_feed(
    blend: dict[str, Any], *, owns_rows: list[Any] | None = None, rejections: list[str] | None = None
) -> dict[str, Any]:
    """Grade one on-demand feed. Branches on looks_included so the no-looks/no-match path is still
    graded (composition + closet-awareness carry it, #292)."""
    owns_rows = owns_rows or []
    rejections = rejections or []
    axes = [
        grade_composition(blend),
        grade_rejection_avoidance(blend, rejections),
        grade_closet_awareness(blend, owns_rows),
        grade_look_coherence(blend),
    ]
    scored = [a for a in axes if a.applicable and a.score is not None]
    overall = round(sum(a.score for a in scored) / len(scored), 4) if scored else None
    flags: list[str] = []
    for a in axes:
        if a.applicable and a.score is not None and a.score < 1.0:
            flags.append(f"{a.name}<1.0")
    if blend.get("thin"):
        flags.append("thin_feed")  # short of the requested blend (coverage signal)
    return {
        "axes": [asdict(a) for a in axes],
        "aggregate": {"overall": overall, "applicable_axes": len(scored)},
        "looks_included": blend.get("looks_included", 0),
        "origins_distribution": _origins_distribution(blend),
        "source_distribution": _source_distribution(blend),  # CD Pass A: instrument-only baseline
        "flags": flags,
    }
