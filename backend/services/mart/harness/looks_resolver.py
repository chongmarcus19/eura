"""Set-aware look resolver — piece 2 of the look-resolution prototype (board #149).

REUSE, not new machinery (CD #153 guardrail): the feed already resolves a need to a
real product across tiers (`runner.run_spec` -> the locked `brand_gate_filtered`
engine: taste-weighted brand gate + per-category tier ceiling + budget substitution +
constraint floor). The resolver SWAPS THE NEED SOURCE — each ROLE of a Look becomes a
need:

    role.descriptor          -> the search query ("heavy flannel overshirt")
    role.canonical_category  -> the brand-gate category key
    palette -> per-role color -> constraints['color'] (the existing constraint_filter
                                  enforces it; CD #153 decision B)
    persona taste + tier     -> user_context (vouched intent, shared tier ceiling)

Every role resolves through the SAME engine IN PARALLEL (no cross-role dependencies in
v1 — CD #149), and the picks are ASSEMBLED into a SET (one product per role) for the
set-coherence grader (piece 3) to score. Silhouette is graded-only in v1; cross-role
constraints wait for the grader to say which ones matter (don't pre-build — CD #149).

v1 palette mapping is deliberately simple: a single title-matchable color token per
role (the constraint grader does a substring match, so a descriptive phrase like
"rust / faded olive" can't be the constraint). Exotic tokens (ecru, amber) may not
match real titles and will floor-backfill — that's a SIGNAL the grader surfaces, not a
bug to pre-solve (the refine loop adds color normalization in v2 if it matters).
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from services.mart.harness import runner
from services.mart.harness.engine import SearchFn
from services.mart.harness.looks import Look, get_look
from services.mart.harness.specs import ProductSpec

SHIP_CONFIG = "brand_gate_filtered_budget"  # ship engine + budget_cap (board #160, Fix 3)

# Single, title-matchable color tokens. The constraint grader matches the color token
# as a substring of the product title, so the per-role color has to be ONE word that
# really shows up in titles. Kept deliberately small + honest; the refine loop extends
# it (or adds normalization for exotic palette words) only if the grader says so.
COLOR_TERMS: frozenset[str] = frozenset(
    {
        "black",
        "white",
        "ivory",
        "cream",
        "ecru",
        "oatmeal",
        "beige",
        "tan",
        "khaki",
        "sand",
        "stone",
        "brown",
        "camel",
        "tobacco",
        "amber",
        "rust",
        "burgundy",
        "maroon",
        "navy",
        "blue",
        "indigo",
        "denim",
        "teal",
        "grey",
        "gray",
        "charcoal",
        "silver",
        "olive",
        "green",
        "forest",
        "sage",
        "orange",
        "mustard",
        "yellow",
        "pink",
        "purple",
        "red",
    }
)


# Aesthetic palette token -> a title-friendly color the constraint grader can match
# (board #160, Fix 1). Eura's palette words read like a moodboard ("rust", "ecru",
# "amber") but rarely appear verbatim in Google-Shopping titles, so the color constraint
# failed on every result and the floor backfilled the cheapest item. We translate the
# exotic words to the common color most likely IN a title. Tokens not listed pass through
# unchanged (black/white/navy/olive/charcoal/brown/tan/cream/grey/indigo already match
# titles fine). Extend this map from the grading loop, same way CATEGORY_ALIASES grew.
COLOR_NORMALIZATION: dict[str, str] = {
    "rust": "brown",
    "ecru": "cream",
    "amber": "brown",
    "oatmeal": "cream",
    "snuff": "brown",
    "tobacco": "brown",
    "sand": "tan",
    "stone": "grey",
}


def primary_color(*texts: str) -> str | None:
    """Pick the first title-matchable color token from the given palette text(s)
    (role palette_hint first, then the look's palette band as fallback). None if no
    recognized color word appears."""
    for text in texts:
        for tok in re.split(r"[^a-zA-Z]+", (text or "").lower()):
            if tok in COLOR_TERMS:
                return tok
    return None


def engine_color(role: Any, look: Look) -> str | None:
    """The color token to constrain the SEARCH on for this role (board #160, Fix 1).
    An explicit per-role search_color wins; otherwise derive a color from the role's
    palette_hint (then the look's palette band) and normalize it to a title-friendly
    token. None when no recognizable color is present (no color constraint applied)."""
    override = (getattr(role, "search_color", "") or "").strip().lower()
    if override:
        return override
    tok = primary_color(role.palette_hint, look.palette)
    return COLOR_NORMALIZATION.get(tok, tok) if tok else None


def role_to_spec(
    look: Look,
    role: Any,
    *,
    taste_identity: str,
    tier: str,
    gender: str = "men",
    currency: str = "USD",
) -> ProductSpec:
    """Turn one Look role into a vouched ProductSpec the existing engine resolves.

    Vouched intent so the brand gate applies (taste -> her brands). No flat budget_max:
    the gate resolves a PER-CATEGORY ceiling from the tier (boots != tee), which is the
    correct reading of the shared "tier ceiling" co-constraint. Palette becomes a single
    title-friendly color constraint (normalized; board #160 Fix 1) the filter enforces."""
    color = engine_color(role, look)
    constraints: dict[str, Any] = {"currency": currency}
    if color:
        constraints["color"] = color
    return ProductSpec(
        spec_id=f"{look.look_id}__{role.slot}_{role.canonical_category}",
        query=role.descriptor,
        intent="vouched",
        category=role.canonical_category,
        constraints=constraints,
        user_context={"taste_identity": taste_identity, "budget_tier": tier, "gender": gender},
        note=f"look {look.look_id} role {role.slot}",
        rationale=role.eura_pov,
    )


def _summary(p: dict[str, Any]) -> dict[str, Any]:
    """Compact product view for the resolved set (mirrors feed._flat)."""
    return {
        "title": p.get("title"),
        "brand": p.get("brand"),
        "price": p.get("price"),
        "price_amount": p.get("price_amount"),
        "source": p.get("source"),
        "url": p.get("product_url") or p.get("url"),
        "image_url": p.get("image_url"),
        "retailer_url": p.get("retailer_url"),
    }


async def resolve_look(
    look: Look,
    *,
    taste_identity: str,
    tier: str,
    gender: str = "men",
    currency: str = "USD",
    config: str | Any = SHIP_CONFIG,
    search_fn: SearchFn | None = None,
    with_taste: bool = True,
    judge_fn: Any = None,
    per_role: int = 1,
) -> dict[str, Any]:
    """Resolve every role of a Look to a real product, IN PARALLEL, and assemble the
    SET. Returns per-role resolution (pick + score + coverage + the color it constrained
    on) plus a set-level summary (role coverage, completeness, mean role score) — the
    structure the set-coherence grader (piece 3) and a visual board consume."""
    specs = [
        role_to_spec(look, role, taste_identity=taste_identity, tier=tier, gender=gender, currency=currency)
        for role in look.roles
    ]
    # Roles resolve concurrently — no cross-role deps in v1 (CD #149).
    results = await asyncio.gather(
        *[runner.run_spec(s, config, search_fn=search_fn, with_taste=with_taste, judge_fn=judge_fn) for s in specs]
    )

    roles_out: list[dict[str, Any]] = []
    for role, spec, res in zip(look.roles, specs, results):
        picks = res["products"][: max(1, per_role)]
        # Engine diagnostics for this role (same trace build_feed surfaces): the budget
        # ceiling the gate resolved, and how many items the constraint floor backfilled.
        # floor_backfilled > 0 means the in-budget/on-color set was too thin and the
        # cheapest violations were kept — the deterministic tier/budget mismatch signal
        # the grader reads.
        counters = res.get("counters") or {}
        gate = counters.get("brand_gate") or {}
        floor = counters.get("constraint_filter") or {}
        roles_out.append(
            {
                "slot": role.slot,
                "category": role.canonical_category,
                "descriptor": role.descriptor,
                "required": role.required,
                "palette_hint": role.palette_hint,
                "color_constraint": spec.constraints.get("color"),
                "eura_pov": role.eura_pov,
                "covered": bool(picks),
                "score": res["aggregate"]["overall"],
                "n_results": res["n_results"],
                "product": _summary(picks[0]) if picks else None,
                "alternatives": [_summary(p) for p in picks[1:]],
                "ceiling": gate.get("budget_ceiling"),
                "ceiling_source": gate.get("ceiling_source"),
                "floor_backfilled": floor.get("dropped", 0),
                "result_id": res["result_id"],
            }
        )

    required = [r for r in roles_out if r["required"]]
    required_covered = [r for r in required if r["covered"]]
    scores = [r["score"] for r in roles_out if r["score"] is not None]
    return {
        "look_id": look.look_id,
        "name": look.name,
        "taste_lane": look.taste_lane,
        "palette": look.palette,
        "silhouette": look.silhouette,
        "eura_pov": look.eura_pov,
        "persona": {"taste_identity": taste_identity, "tier": tier, "gender": gender},
        "engine_config": config if isinstance(config, str) else getattr(config, "name", "custom"),
        "roles": roles_out,
        "set": {
            "role_total": len(roles_out),
            "covered": sum(1 for r in roles_out if r["covered"]),
            "required_total": len(required),
            "required_covered": len(required_covered),
            "complete": len(required_covered) == len(required),  # every required role filled
            "mean_role_score": round(sum(scores) / len(scores), 4) if scores else None,
        },
    }


async def resolve_look_by_id(
    look_id: str,
    *,
    taste_identity: str,
    tier: str,
    set_id: str = "eura_mart_looks",
    **kwargs: Any,
) -> dict[str, Any]:
    """Load a look from the set and resolve it. Raises ValueError if the id is unknown."""
    look = get_look(look_id, set_id=set_id)
    if look is None:
        raise ValueError(f"unknown look_id {look_id!r} in set {set_id!r}")
    return await resolve_look(look, taste_identity=taste_identity, tier=tier, **kwargs)
