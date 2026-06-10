"""brand_gate — the selection ranker that puts taste INTO the search.

Today's engine matches the literal query words and returns whatever Google ranks;
taste never enters. brand_gate fixes that for VOUCHED intent by selecting
category-appropriate brands from the curated graph and biasing a single search
call toward them. It is deliberately staged and cheap:

  - Vouched only.  Open intent (the user named a product/brand) BYPASSES the gate
    entirely and hits raw_serpapi — never drop a named product.
  - Selection is the quality-bearing step.  Pick brands whose `best_categories`
    cover the spec's category, drop those whose `skip_categories` exclude it, keep
    only brands reachable under the budget CEILING, then rank by how well the
    brand's DISTINCTIVE taste directions fit the user.
  - Distinctiveness via IDF.  `casual-default` sits on 22/30 brands and washes out
    the discriminating tag; weighting taste overlap by inverse document frequency
    (log(N/df)) across the graph lets a rare match (outdoor, athletic) outweigh the
    universal one. Same distinctiveness principle the knowledge selector leans on —
    not hand-tuned per tag.
  - Budget is a CEILING, not a target.  Resolution order: explicit per-query number
    -> learned spend (known_facts) -> authored cold-start band. A well-priced item
    under the ceiling is a valid pick; we never bias toward pricier brands.
  - Category-fit-or-requery.  If no graph brand covers the category (suiting, boots
    today), we do NOT return random off-category brands — we re-query the open web
    (tightened) and let raw retrieval handle it.

Cost: the bias path is the SAME single search call, just brand-constrained (the
`brands` OR-filter SearchService already supports) — zero extra calls. The
per-brand hybrid ("Drake's lambswool crewneck" as N separate lookups) is the
escalation we measure toward, NOT built here.

The brand graph is used READ-ONLY (it is Marcus's curated data).
"""

from __future__ import annotations

import logging
import math
from typing import Any

logger = logging.getLogger(__name__)


# Spec category cell -> the brand-graph `best_categories` token to match on.
# Unmapped categories can't be gated and fall through to open-web requery.
_CATEGORY_TO_GRAPH: dict[str, str] = {
    "suiting": "suits",  # zero graph coverage today -> requery
    "rugged_outerwear": "outerwear",
    "streetwear_sneakers": "sneakers",
    "old_money_knit": "knitwear",
    "boots_dress_shoes": "boots",
    "trousers": "trousers",
    "overshirt": "shirts",
    "denim": "denim",
    "shirt": "shirts",
}

# A noun to tighten the open-web requery with when the gate finds no graph brand,
# so "first proper charcoal business suit" still anchors on the garment.
_CATEGORY_NOUN: dict[str, str] = {
    "suiting": "suit",
    "rugged_outerwear": "jacket",
    "streetwear_sneakers": "sneakers",
    "old_money_knit": "sweater",
    "boots_dress_shoes": "boots",
    "trousers": "trousers",
    "overshirt": "overshirt",
    "denim": "jeans",
    "shirt": "shirt",
}

# Authored cold-start price ceilings per category (USD). ONLY used when the spec
# carries no explicit budget and no learned spend is available — a ceiling for
# "what this category usually costs," not a target to spend up to.
_CATEGORY_PRICE_BAND: dict[str, float] = {
    "suiting": 600.0,
    "rugged_outerwear": 300.0,
    "streetwear_sneakers": 150.0,
    "old_money_knit": 200.0,
    "boots_dress_shoes": 220.0,
    "trousers": 150.0,
    "overshirt": 160.0,
    "denim": 130.0,
    "shirt": 100.0,
}

# Map free-text taste_identity fragments to brand-graph taste_direction tags.
# Substring match against the lowercased taste string; a graph tag named
# literally in the string is also picked up directly.
_TASTE_ALIASES: dict[str, set[str]] = {
    "old-money": {"prep", "classic"},
    "old money": {"prep", "classic"},
    "heritage": {"classic", "workwear"},
    "rugged": {"workwear", "outdoor"},
    "workwear": {"workwear"},
    "streetwear": {"streetwear"},
    "minimalist": {"minimalist"},
    "smart-casual": {"classic", "minimalist"},
    "smart casual": {"classic", "minimalist"},
    "classic": {"classic"},
    "prep": {"prep"},
    "creative": {"creative"},
    "coastal": {"casual-default"},
    "relaxed": {"casual-default"},
    "outdoor": {"outdoor"},
    "athletic": {"athletic"},
}

_GRAPH_TAGS = {
    "casual-default",
    "classic",
    "minimalist",
    "streetwear",
    "fashion-forward",
    "workwear",
    "prep",
    "creative",
    "outdoor",
    "athletic",
}


def _parse_taste(taste_identity: str) -> set[str]:
    """Resolve a free-text taste identity to graph taste_direction tags."""
    low = (taste_identity or "").lower()
    tags: set[str] = set()
    for fragment, mapped in _TASTE_ALIASES.items():
        if fragment in low:
            tags |= mapped
    # Also catch a graph tag named verbatim (e.g. "fashion-forward").
    for tag in _GRAPH_TAGS:
        if tag in low:
            tags.add(tag)
    return tags


def _idf_weights(graph: Any) -> dict[str, float]:
    """Inverse document frequency of each taste_direction across the graph:
    idf(tag) = log(N / df(tag)). High for rare/distinctive tags, low for the
    near-universal `casual-default`. Computed read-only from the graph."""
    brands = list(getattr(graph, "brands", {}).values())
    n = len(brands) or 1
    df: dict[str, int] = {}
    for rec in brands:
        for t in {str(t).strip().lower() for t in rec.get("taste_directions", []) or [] if isinstance(t, str)}:
            df[t] = df.get(t, 0) + 1
    # +1 smoothing in the denominator keeps weights finite and strictly positive.
    return {tag: math.log(n / (count + 1)) + 1.0 for tag, count in df.items()}


def _lower_set(values: Any) -> set[str]:
    return {str(v).strip().lower() for v in (values or []) if isinstance(v, str)}


def resolve_budget_ceiling(spec: Any, learned_spend: float | None = None) -> float | None:
    """Per-category CEILING. Order: explicit per-query budget -> learned spend
    (known_facts; passed in by the caller when available) -> authored cold-start
    band. Returns None only when the category is unknown and nothing was given."""
    explicit = (spec.constraints or {}).get("budget_max")
    if explicit is not None:
        try:
            return float(explicit)
        except (TypeError, ValueError):
            pass
    if learned_spend is not None:
        return float(learned_spend)
    return _CATEGORY_PRICE_BAND.get(spec.category)


def select_brands(
    spec: Any,
    graph: Any,
    *,
    max_brands: int = 6,
    learned_spend: float | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """Pick category-appropriate graph brands for a vouched spec, IDF-ranked by
    taste fit and filtered to the budget ceiling. Returns (brand_slugs, debug).
    Empty list => no graph coverage for this category (caller should requery)."""
    graph_cat = _CATEGORY_TO_GRAPH.get(spec.category)
    ceiling = resolve_budget_ceiling(spec, learned_spend)
    taste = _parse_taste((spec.user_context or {}).get("taste_identity", ""))
    idf = _idf_weights(graph)

    debug: dict[str, Any] = {
        "category": spec.category,
        "graph_category": graph_cat,
        "budget_ceiling": ceiling,
        "taste_tags": sorted(taste),
        "n_category_candidates": 0,
        "selected": [],
    }
    if graph_cat is None:
        debug["reason"] = f"no graph-category mapping for {spec.category!r}"
        return [], debug

    from services.fashion.brand_graph_schema import canonical_categories

    scored: list[tuple[float, float, dict[str, Any]]] = []
    for rec in getattr(graph, "brands", {}).values():
        # Resolve the brand's free-text shelves to canonical categories so
        # 'cashmere_sweaters'/'cable_knit_sweaters' all count as 'knitwear'.
        best = canonical_categories(rec.get("best_categories"))
        if graph_cat not in best:  # positive category fit is required
            continue
        if graph_cat in canonical_categories(rec.get("skip_categories")):
            continue
        price_min = rec.get("price_min")
        if ceiling is not None and isinstance(price_min, (int, float)) and price_min > ceiling:
            continue  # entry price already over the ceiling -> unreachable
        dirs = _lower_set(rec.get("taste_directions"))
        # IDF-weighted taste overlap — a distinctive match outweighs casual-default.
        fit = sum(idf.get(t, 0.0) for t in (dirs & taste))
        # Tie-break by the brand's own distinctiveness (sum of its tag IDFs), so a
        # more opinionated brand wins over a generic one at equal taste fit.
        distinct = sum(idf.get(t, 0.0) for t in dirs)
        scored.append((fit, distinct, rec))

    debug["n_category_candidates"] = len(scored)
    if not scored:
        debug["reason"] = f"no graph brand lists {graph_cat!r} in best_categories"
        return [], debug

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    # If taste gave no signal at all (fit==0 everywhere), the ranking is still
    # category-correct — keep the most distinctive brands rather than nothing.
    selected = [str(rec.get("brand", "")) for _fit, _d, rec in scored if rec.get("brand")][:max_brands]
    debug["selected"] = selected
    debug["ranked"] = [
        {"brand": rec.get("brand"), "fit": round(fit, 3), "distinct": round(d, 3)}
        for fit, d, rec in scored[:max_brands]
    ]
    return selected, debug


def _tighten_query(spec: Any) -> str:
    """Open-web requery string: keep the user's words, append the category noun if
    it's missing so the retrieval anchors on the garment (tighten, not broaden)."""
    query = spec.query
    noun = _CATEGORY_NOUN.get(spec.category)
    if noun and noun.lower() not in query.lower():
        return f"{query} {noun}"
    return query


def _safe_graph() -> Any:
    try:
        from services.fashion.brand_graph import get_brand_graph

        return get_brand_graph()
    except Exception as e:  # graph optional; gate degrades to bypass
        logger.warning(f"brand_gate: brand graph unavailable: {e}")
        return None


def plan_brand_gate_query(
    spec: Any,
    *,
    graph: Any = None,
    learned_spend: float | None = None,
) -> tuple[str, list[str] | None, dict[str, Any]]:
    """Decide the single search call for the brand_gate engine.

    Returns (query, brands, debug):
      - open intent           -> (spec.query, None)            [bypass: identical to raw]
      - vouched + brands found -> (spec.query, [slugs])        [one brand-biased call]
      - vouched + no coverage  -> (tightened query, None)      [open-web requery]
    """
    if spec.intent != "vouched":
        return spec.query, None, {"bypassed": True, "reason": "open intent — gate off"}

    graph = graph if graph is not None else _safe_graph()
    if graph is None:
        return spec.query, None, {"bypassed": True, "reason": "brand graph unavailable"}

    selected, debug = select_brands(spec, graph, learned_spend=learned_spend)
    if selected:
        debug.update({"bypassed": False, "requery": False})
        return spec.query, selected, debug

    # Category-fit-or-requery: never inject off-category graph brands.
    debug.update({"bypassed": False, "requery": True})
    return _tighten_query(spec), None, debug
