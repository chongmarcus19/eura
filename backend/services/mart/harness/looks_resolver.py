"""Set-aware look resolver — piece 2 of the look-resolution prototype (board #149).

REUSE, not new machinery (CD #153 guardrail): the feed already resolves a need to a
real product across tiers (`runner.run_spec` -> the locked `brand_gate_filtered`
engine: taste-weighted brand gate + per-category tier ceiling + budget substitution +
constraint floor). The resolver SWAPS THE NEED SOURCE — each ROLE of a Look becomes a
need:

    role.descriptor          -> the search query ("heavy flannel overshirt")
    role.canonical_category  -> the brand-gate category key
    persona taste + tier     -> user_context (vouched intent, shared tier ceiling)

Every role resolves through the SAME engine IN PARALLEL (no cross-role dependencies in
v1 — CD #149), and the picks are ASSEMBLED into a SET (one product per role) for the
set-coherence grader (piece 3) to score. Silhouette is graded-only in v1.

COLOR (board #163, after grading rounds 1-2): color is NOT a hard constraint. Title
substring matching failed because most Google-Shopping titles carry no color word at
all, so every candidate "failed" color and the floor backfilled the cheapest item. So:
the (normalized) color is added to the SEARCH QUERY to bias the pool, and then a
POST-HOC re-rank prefers candidates whose color matches — checked over the structured
`extensions` chips (where color usually lives) + the title + a wider color FAMILY vocab.
If nothing matches, we keep the engine's top pick and the grader flags it off-palette.
This keeps the shared engine constraint_filter untouched (feed/shop unaffected).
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
    """The target color for this role (board #160 Fix 1 / #163). An explicit per-role
    search_color wins; otherwise derive a color from the role's palette_hint (then the
    look's palette band) and normalize it to a common token. None when no recognizable
    color is present. Used for the query bias + the post-hoc re-rank, NOT a hard filter."""
    override = (getattr(role, "search_color", "") or "").strip().lower()
    if override:
        return override
    tok = primary_color(role.palette_hint, look.palette)
    return COLOR_NORMALIZATION.get(tok, tok) if tok else None


# Wider color vocabulary for the POST-HOC match (board #163): a target color counts as
# present if ANY word in its family appears in the product's extensions/title. Lets a
# "brown" target match a "tan"/"rust"/"cognac" boot, a "cream" target match "ecru"/
# "oatmeal", etc. — the recall the strict single-token substring lacked. Targets not
# listed match only themselves. Extend from the grading loop.
COLOR_FAMILY: dict[str, list[str]] = {
    "brown": ["brown", "tan", "rust", "amber", "camel", "chocolate", "cognac", "walnut", "taupe", "mocha", "chestnut"],
    "cream": ["cream", "ecru", "ivory", "off-white", "off white", "oatmeal", "natural", "bone", "beige", "oat"],
    "tan": ["tan", "beige", "sand", "khaki", "camel", "stone", "taupe"],
    "beige": ["beige", "tan", "sand", "khaki", "stone", "oatmeal", "cream"],
    "grey": ["grey", "gray", "charcoal", "heather", "slate", "stone", "ash", "graphite"],
    "charcoal": ["charcoal", "grey", "gray", "graphite", "slate"],
    "navy": ["navy", "blue", "indigo", "midnight"],
    "blue": ["blue", "navy", "indigo", "denim"],
    "indigo": ["indigo", "blue", "denim", "navy"],
    "black": ["black", "onyx", "jet"],
    "white": ["white", "optic", "ivory"],
    "olive": ["olive", "green", "khaki", "fatigue", "sage", "army"],
    "green": ["green", "olive", "forest", "sage", "khaki"],
    "burgundy": ["burgundy", "maroon", "wine", "oxblood", "port"],
}


# Tone-family PHRASES the concrete-color COLOR_FAMILY doesn't carry. A color/tone signal is
# an ORTHOGONAL axis to a style lane (#173) — this small set complements COLOR_FAMILY, it is
# NOT a parallel color word-list (CD #225: reuse COLOR_FAMILY, don't duplicate it).
_TONE_FAMILIES: frozenset[str] = frozenset(
    {
        "earth tones",
        "earth tone",
        "earthy",
        "earthy tones",
        "jewel tones",
        "jewel tone",
        "pastels",
        "pastel",
        "neutrals",
        "neutral",
        "muted",
        "muted tones",
        "muted neutrals",
        "warm tones",
        "cool tones",
        "monochrome",
        "tonal",
    }
)
# All concrete color words, flattened from the #173 COLOR_FAMILY (keys + family members).
_COLOR_WORDS: frozenset[str] = frozenset({w for fam in COLOR_FAMILY.values() for w in fam} | set(COLOR_FAMILY))


def is_color_term(term: str) -> bool:
    """True when a free-text taste term is a COLOR / tone signal — an axis ORTHOGONAL to the
    style lane (#173), so the Mart routes it to the color channel (`color_palette`) instead of
    the style-preference bucket where it would dilute the lane. Reuses the #173 COLOR_FAMILY
    vocab for concrete colors ('navy', 'olive', 'camel'), plus the tone-family phrases above
    ('earth tones') that COLOR_FAMILY doesn't cover."""
    t = (term or "").strip().lower()
    if not t:
        return False
    if t in _TONE_FAMILIES:
        return True
    return any(tok in _COLOR_WORDS for tok in re.findall(r"[a-z]+", t))


def color_match(product: dict[str, Any], target_color: str | None) -> bool:
    """Does this product read as the target color? Checks the structured `extensions`
    chips (where Google Shopping usually records color) AND the title against the target's
    color FAMILY. True when no color was asked for. The shared signal the resolver re-ranks
    on and the grader scores palette on, so they always agree."""
    if not target_color:
        return True
    target = target_color.strip().lower()
    terms = COLOR_FAMILY.get(target, [target])
    hay = " ".join(product.get("extensions") or []).lower() + " " + (product.get("title") or "").lower()
    return any(t in hay for t in terms)


def role_to_spec(
    look: Look,
    role: Any,
    *,
    taste_identity: str,
    tier: str,
    gender: str = "men",
    currency: str = "USD",
    color: str | None = None,
) -> ProductSpec:
    """Turn one Look role into a vouched ProductSpec the existing engine resolves.

    Vouched intent so the brand gate applies (taste -> her brands). No flat budget_max:
    the gate resolves a PER-CATEGORY ceiling from the tier (boots != tee). `color` (board
    #163) is folded into the QUERY to bias the pool — NOT into constraints, so the shared
    constraint_filter never hard-drops on color (which cascaded to floor-backfill); color
    is enforced by the resolver's post-hoc re-rank instead."""
    query = f"{color} {role.descriptor}" if color else role.descriptor
    return ProductSpec(
        spec_id=f"{look.look_id}__{role.slot}_{role.canonical_category}",
        query=query,
        intent="vouched",
        category=role.canonical_category,
        constraints={"currency": currency},
        user_context={"taste_identity": taste_identity, "budget_tier": tier, "gender": gender},
        note=f"look {look.look_id} role {role.slot}",
        rationale=role.eura_pov,
    )


def _summary(p: dict[str, Any]) -> dict[str, Any]:
    """Compact product view for the resolved set (mirrors feed._flat + extensions)."""
    return {
        "title": p.get("title"),
        "brand": p.get("brand"),
        "price": p.get("price"),
        "price_amount": p.get("price_amount"),
        "source": p.get("source"),
        "url": p.get("product_url") or p.get("url"),
        "image_url": p.get("image_url"),
        "retailer_url": p.get("retailer_url"),
        "immersive_token": p.get("immersive_token") or "",  # rides along for retailer-link enrichment (#167)
        "extensions": p.get("extensions") or [],  # structured color/material chips (#163)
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
    resolve_links: bool = True,
    link_resolver: Any = None,
    use_vision: bool = True,
    vision_fn: Any = None,
    source_quality: bool = True,
) -> dict[str, Any]:
    """Resolve every role of a Look to a real product, IN PARALLEL, and assemble the
    SET. Returns per-role resolution (pick + score + coverage + the color it constrained
    on) plus a set-level summary (role coverage, completeness, mean role score) — the
    structure the set-coherence grader (piece 3) and a visual board consume.

    `resolve_links` (board #167, default ON, mirrors feed.build_feed) repoints each
    assembled role product's `url` from the Google-Shopping interstitial to the real
    retailer PDP and sets `retailer_url` — a post-assembly decoration done ONCE on the
    final per-role picks (selection/scoring already happened), so it never touches the
    set measurement. `link_resolver` injects a fake in tests; in keyless envs the default
    resolver is None and the call is a graceful no-op (Google links kept).

    `use_vision` (board #166, default ON) gates the IMAGE color deep-check: when text
    `color_match` could NOT confirm a pick's color (no color word in the title AND no
    extensions chip), gpt-4o-mini reads the actual product image and the color is re-judged
    through the identical color FAMILY semantics. Vision NEVER changes selection — it only
    confirms/flags the already-chosen pick — and is cheap-and-graceful: it fires only on
    the unconfirmed picks, and in a keyless env the default checker is None so it's a total
    no-op. Each role gains a `color_confirmed_by` provenance ("text"|"vision"|"unconfirmed")
    and, when vision ran, a `vision` metadata block (color/wash/logo_loudness/confidence —
    the wash/logo signals are captured for a later board item). `vision_fn` injects a fake
    checker in tests; None uses the env-gated default."""
    target_colors = [engine_color(role, look) for role in look.roles]
    specs = [
        role_to_spec(look, role, taste_identity=taste_identity, tier=tier, gender=gender, currency=currency, color=tc)
        for role, tc in zip(look.roles, target_colors)
    ]
    # Roles resolve concurrently — no cross-role deps in v1 (CD #149).
    results = await asyncio.gather(
        *[runner.run_spec(s, config, search_fn=search_fn, with_taste=with_taste, judge_fn=judge_fn) for s in specs]
    )

    roles_out: list[dict[str, Any]] = []
    for role, res, target_color in zip(look.roles, results, target_colors):
        products = res["products"]
        # CD #233 item 1: source quality — floor-backed DROP of pure-P2P resale (Poshmark/
        # eBay/Grailed) + retailer-rank demote, BEFORE the color re-rank / pick so a role's
        # product isn't a stranger's secondhand listing (the #216 Todd Snyder/Poshmark case;
        # look-resolution had zero source handling). Runs on the per-role candidate DICTS via
        # the shared engine helper. min_results scoped to per_role so a small pool isn't over-
        # dropped — the floor keeps enough that the pick always survives.
        if source_quality and products:
            from services.mart.harness.engine import _apply_source_quality

            products = _apply_source_quality(products, min_results=max(1, per_role))
        # POST-HOC color re-rank (board #163): prefer candidates whose color matches
        # (over extensions+title+family), preserving the engine's taste/brand order within
        # the matches; if NONE match, keep the engine's top pick and let the grader flag it
        # off-palette. Color is no longer a hard filter, so it can't cascade to floor-backfill.
        if target_color and products:
            matched = [p for p in products if color_match(p, target_color)]
            pool = matched or products
        else:
            pool = products
        picks = pool[: max(1, per_role)]
        pick = picks[0] if picks else None
        on_color = bool(target_color and pick and color_match(pick, target_color))

        # Vision color deep-check (board #166): vision NEVER changes which product was
        # picked — it only confirms/flags the already-chosen pick. It fires ONLY when text
        # couldn't confirm color (no title color word + no extensions chip), and is a total
        # no-op when use_vision is False or the checker is unavailable (keyless env). Same
        # cheap-and-graceful discipline as the #167 retailer-link block below.
        color_confirmed_by = "text" if on_color else "unconfirmed"
        vision_meta: dict[str, Any] | None = None
        if use_vision and target_color and pick and not on_color:
            from services.mart.harness.vision_color import confirm_color

            vres = confirm_color(pick, target_color, checker=vision_fn)
            if vres is not None:
                if vres["on_color"]:
                    on_color = True
                    color_confirmed_by = "vision"
                vision_meta = {
                    "vision_color": vres["vision_color"],
                    "wash": vres["wash"],
                    "logo_loudness": vres["logo_loudness"],
                    "confidence": vres["confidence"],
                }
        # Engine diagnostics for this role (same trace build_feed surfaces): the budget
        # ceiling the gate resolved (the grader checks the pick's price against it).
        counters = res.get("counters") or {}
        gate = counters.get("brand_gate") or {}
        roles_out.append(
            {
                "slot": role.slot,
                "category": role.canonical_category,
                "descriptor": role.descriptor,
                "required": role.required,
                "palette_hint": role.palette_hint,
                "color_target": target_color,  # the color we biased + re-ranked toward (#163)
                "on_color": on_color,  # did the chosen pick match it (extensions/title/family/vision)?
                "color_confirmed_by": color_confirmed_by,  # "text" | "vision" | "unconfirmed" (#166)
                "vision": vision_meta,  # gpt-4o-mini read (color/wash/logo) when vision ran, else None (#166)
                "eura_pov": role.eura_pov,
                "covered": bool(pick),
                "score": res["aggregate"]["overall"],
                "n_results": res["n_results"],
                "product": _summary(pick) if pick else None,
                "alternatives": [_summary(p) for p in picks[1:]],
                "ceiling": gate.get("budget_ceiling"),
                "ceiling_source": gate.get("ceiling_source"),
                "result_id": res["result_id"],
            }
        )

    # Board #167: resolve real retailer links on ONLY the final assembled per-role picks
    # (mirrors feed.build_feed). Post-assembly decoration — selection/scoring is done, so
    # this never touches the set measurement. Token-gated + graceful (None resolver = no-op).
    if resolve_links:
        from services.mart.retailer_links import default_link_resolver, resolve_retailer_links

        final_products = [r["product"] for r in roles_out if r["product"]]
        for prod, role in ((r["product"], r) for r in roles_out if r["product"]):
            prod.setdefault("category", role["category"])  # for the footwear thumb heuristic
        resolver = link_resolver or default_link_resolver()
        if resolver and final_products:
            # one Immersive Product API call per tokened final pick — the added cost.
            await resolve_retailer_links(final_products, resolver=resolver)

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
