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

from services.fashion.color_vocab import COLOR_FAMILY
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


# COLOR_FAMILY, the tone-family phrases, and is_color_term now live in the shared
# services/fashion/color_vocab.py (extracted CD #233 item 2b). COLOR_FAMILY is re-imported at
# the top of this module for color_match below; the Mart imports is_color_term from there.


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
    mart_signals: dict[str, Any] | None = None,
    mart_scores: dict[str, Any] | None = None,
    budget_ceilings: dict[str, Any] | None = None,
) -> ProductSpec:
    """Turn one Look role into a vouched ProductSpec the existing engine resolves.

    Vouched intent so the brand gate applies (taste -> her brands). No flat budget_max:
    the gate resolves a PER-CATEGORY ceiling from the tier (boots != tee). `color` (board
    #163) is folded into the QUERY to bias the pool — NOT into constraints, so the shared
    constraint_filter never hard-drops on color (which cascaded to floor-backfill); color
    is enforced by the resolver's post-hoc re-rank instead.

    `mart_signals` (toward / away / drop / drop_exact from the Mart ledger) rides `user_context` —
    the SAME place a feed Need carries it — so the resolver's per-role `_apply_taste_sourcing` pass
    can hard-drop rejected brands and demote `away` directions on this role's candidates."""
    query = f"{color} {role.descriptor}" if color else role.descriptor
    user_context: dict[str, Any] = {"taste_identity": taste_identity, "budget_tier": tier, "gender": gender}
    if mart_signals:
        user_context["mart_signals"] = mart_signals
    # R3 Pass F (item 7, defect N1): the CONTINUOUS ledger rides here too. `engine._apply_taste_
    # sourcing` reads `spec.user_context["mart_scores"]` — a Need has carried it since Pass E, a
    # look role never did. So inside a look `brand_scores` and `tag_scores` were both empty, the
    # elimination predicate could not fire, and `_taste_tier` degenerated to the shipped ternary:
    # a brand the user had explicitly eliminated still shipped as a look's piece while the
    # standalone half of the same drop correctly dropped it.
    if mart_scores:
        user_context["mart_scores"] = mart_scores
    # R5 PASS F (4b) — THE USER'S STATED CEILING REACHES THE LOOK HALF. Same door, same reason as
    # `mart_scores` two lines up: a Need has carried the ceiling since F2 and a look role never did,
    # so the look path resolved its ceiling from the GRAPH alone and a stated number never reached it.
    #
    # OBSERVED, CD's F2 probe on Cole: "nothing over $100" and the look stayed byte-identical across
    # all three drops — Filson Cruiser $279.30, permanently, at 2.8x the stated ceiling. That is a
    # regression I introduced in F2, which applied the ceiling inside `need_generator.generate_needs`
    # and nowhere else. It is not an unfinished mechanism; it is a half-finished one.
    if budget_ceilings:
        user_context["budget_ceilings"] = budget_ceilings
    spec = ProductSpec(
        spec_id=f"{look.look_id}__{role.slot}_{role.canonical_category}",
        query=query,
        intent="vouched",
        category=role.canonical_category,
        constraints={"currency": currency},
        user_context=user_context,
        note=f"look {look.look_id} role {role.slot}",
        rationale=role.eura_pov,
    )
    # R5 PASS D (31d) — THE CEILING IS NOW ENFORCED, NOT JUST REPORTED.
    #
    # The grader has printed "over-ceiling: bottom $523.13 > $150 trousers ceiling" on every drop of
    # Richard's arc and nothing acted on it. The reason was here: this spec carried no `budget_max`,
    # and `engine._apply_constraint_filter` returns the pool UNTOUCHED when the spec has neither a
    # colour nor a budget to check. So the look half had NO post-fetch price enforcement at all,
    # while the ceiling was being resolved two lines later for the gate to report.
    #
    # MEASURED over the 121 look-role items in evals/run_state/: 44 of the 118 that are priced and
    # banded ship OVER their category ceiling, across 18 of 28 look-drops. The distribution has a
    # clean gap — 36 items between 1.12x and 1.73x, nothing at all between 1.73x and 2.63x, then one
    # at 2.63x and seven at 3.49x.
    #
    # Stamping the ceiling hands the whole existing, already-ruled machinery the number it was
    # missing: over-ceiling candidates are dropped, the backfill re-admits only the CHEAPEST
    # violations up to `_BACKFILL_CEILING_MULTIPLE` (2.0, Marcus's line from R4 Pass B — "$600 on a
    # $300 budget is aspirational, $1,195 is a different customer"), and beyond that the role ships
    # short. On the measured data 2.0x removes exactly the 2.63x and 3.49x clusters and nothing in
    # the aspirational band. No new threshold and no new policy.
    #
    # THIS DOES NOT CONTRADICT THE "no flat budget_max" NOTE ABOVE — it satisfies it. The objection
    # there is to one budget across every role ("boots != tee"). `resolve_budget_ceiling` is
    # per-category by construction: trousers 150, shirts 130, knitwear 200, sneakers 165, boots 280.
    # It also leaves the SEARCH-side cap unmoved: `budget_cap` resolves the same value, now from the
    # `explicit` rung instead of the `cold_start_band` rung.
    #
    # ASSUMPTION RECORDED (CD's ask): `_apply_constraint_filter` runs inside the engine with
    # min_results=3, so when nothing is in budget it re-admits up to three cheapest violations under
    # the 2x cap. That is safe at today's pool depths because those three can only come from the
    # aspirational band. If a later change thins the candidate pool — Pass C's source tiering is the
    # live candidate — `ok` reaches 3 less often and this backfill fires more often. Revisit here.
    from services.mart.harness.brand_gate import resolve_budget_ceiling
    from services.mart.harness.engine import _safe_graph

    cap = resolve_budget_ceiling(spec, graph=_safe_graph())
    # R5 PASS F (4b) — the user's own number, applied on the same terms the feed half applies it:
    # the TIGHTER of the two wins, because a ceiling is not a target. `_user_ceiling` reads the
    # per-category key first and falls back to the global one, so "nothing over $100" binds every
    # role and "keep boots under $300" binds only the boots role.
    from services.mart.harness.need_generator import _user_ceiling

    user_cap = _user_ceiling({"budget_ceilings": budget_ceilings or {}}, role.canonical_category)
    if user_cap is not None:
        cap = min(cap, user_cap) if cap else user_cap
        # The discriminator 4a reads to refuse the 2x backfill stretch. Without this stamp the look
        # half would enforce the number and then relax it, which is the standalone defect exactly.
        spec.constraints["budget_ceiling_source"] = "user_stated"
    if cap:
        spec.constraints["budget_max"] = int(cap)
    return spec


def _summary(p: dict[str, Any]) -> dict[str, Any]:
    """Compact product view for the resolved set (mirrors feed._flat + extensions)."""
    return {
        # product_id/price_currency/rating/reviews keep this whitelist a true mirror of
        # feed._flat (§4.1c): they ride through look_to_feed_entry -> app_feed so a look's
        # INTERNAL pieces carry the real SerpAPI id (mart_bookmarks PK) + real currency,
        # instead of falling back to a synthetic id (which would split a piece's bookmark
        # identity from the same product surfaced standalone). Additive; empty on mock data.
        "product_id": p.get("product_id"),
        "title": p.get("title"),
        "brand": p.get("brand"),
        "price": p.get("price"),
        "price_amount": p.get("price_amount"),
        "price_currency": p.get("price_currency"),
        "rating": p.get("rating"),
        "reviews": p.get("reviews"),
        "source": p.get("source"),
        "url": p.get("product_url") or p.get("url"),
        "image_url": p.get("image_url"),
        "retailer_url": p.get("retailer_url"),
        # PROVENANCE. `engine` and `seller_domain` are stamped by the retriever
        # (`retrieval/base.py`) and were dropped here, which made a look item's origin
        # unknowable downstream — `feed_blend.look_to_feed_entry` forwards both and its comment
        # says look pieces are "equally mixed-engine under Branch B", but it was reading keys this
        # whitelist had already removed, so every look item serialized `engine: ""`.
        #
        # OBSERVED 2026-08-28: a EU-only merchant reached a US persona inside a look and nobody
        # could say whether Catalog's `ships_to` filter had failed or whether the row came from
        # the SerpAPI fallback, which carries no geography at all. Two opposite fixes, and the one
        # field that distinguishes them was being discarded one layer above where it was read.
        "engine": p.get("engine") or "",
        "seller_domain": p.get("seller_domain") or "",
        "immersive_token": p.get("immersive_token") or "",  # rides along for retailer-link enrichment (#167)
        "extensions": p.get("extensions") or [],  # structured color/material chips (#163)
    }


# Every key `Mart.mart_signals()` emits. The reaction pass below is gated on "any signal present",
# so a key missing from here makes the look path silently ignore that whole signal class — which is
# exactly what happened to `drop_exact` (the profile's DECLARED rejections) in R3 Pass B: a user
# whose only signals are declared read as signal-less, so the look path skipped rejection
# enforcement while the standalone path enforced normally, and a drop shipped a clean standalone
# mix beside a look full of rejected sourcing.
#
# Module-level so a test can IMPORT it and assert it covers every mart_signals key. That test is the
# real guard: nothing about adding a fifth key would otherwise fail.
# `hard_avoids` (Gate 4a) is the compiled item-level avoid channel. Listed here because the
# look half runs the same `_apply_taste_sourcing` that reads it, so it IS taught — this is the
# guard doing its job rather than being widened around.
SIGNAL_KEYS: tuple[str, ...] = ("toward", "away", "drop", "drop_exact", "hard_avoids")


# R6 C1. A Google Shopping INTERSTITIAL is not a product page. Two defects in one URL, and only one
# of them is about the link:
#
#   1. it does not resolve — the user lands on a search page, and affiliate attribution is lost
#   2. THE BRAND ALLOWLIST IS IN IT. `search_service` builds `{query} ("BrandA" OR "BrandB" ...)`
#      and Google echoes `q` back inside `product_link`, so our curation logic renders in a string
#      the user can read. That half is a leak whether or not the link resolves.
#
# WHY THE HOST IS THE WHOLE TEST. Measured across the six R5 validation arcs: 13 of 166 look-role
# cards are interstitials and 0 of 194 standalone cards are. Catalog rows are born resolved
# (`catalog_mapper` sets retailer_url from checkout_url at emit), so anything still pointing at
# google.com after the enrichment pass is a SerpAPI row that did not resolve. `serpapi_retriever`
# already computes exactly this host into `seller_domain` and says so in its docstring.
_INTERSTITIAL_HOSTS = ("google.com", "google.co.uk", "googleadservices.com")

# How deep to look for a natively-resolvable replacement. Bounded because the candidates below the
# pick are ranked WORSE on taste, and a role filled from position 8 has stopped being the role the
# look asked for — at which point dropping it is the more honest outcome.
_SUBSTITUTE_DEPTH = 5


def drop_unresolved_roles(
    roles_out: list[dict[str, Any]], role_pools: list[list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """R6 C1 (board id 6, ruling 2). NO ROLE SHIPS AN INTERSTITIAL, under any outcome.

    Runs AFTER the retailer-link enrichment, and the order is the mechanism:
      1. the enrichment fires (it is already wired to this path — the R5 read that it was not was
         wrong; what was actually happening is that the harness defaults `resolve_links` False for
         cost while prod's `mart_factory` defaults it True)
      2. if the pick STILL points at google.com, substitute from the runners-up
      3. if nothing substitutes, DROP the role — a missing role beats a dead link

    SUBSTITUTION IS FREE, NOT A SECOND API CALL. It only accepts a candidate that is ALREADY
    natively resolvable, which in practice means a Catalog row: `catalog_mapper` sets `retailer_url`
    from `checkout_url` at emit, so those rows never needed the enrichment at all. Paying another
    Immersive call per runner-up to find out would multiply the cost of the cheapest half of the fix.

    AN OPTIONAL ROLE DOES NOT ATTEMPT SUBSTITUTION. Marcus's ruling is "drop accent unconditionally",
    and accent is `required: false` in all three looks that carry one while ALSO being structurally
    SerpAPI — `retrieval/router.route` short-circuits accessories to SerpAPI pre-call,
    unconditionally — so its pool is interstitials the whole way down. Verified against the grader
    rather than assumed: `looks_grader` computes `required_covered / required_total`, and an optional
    role is in neither term, so dropping one cannot move set-coherence's coverage axis at all.

    Mutates `roles_out` in place and returns it. Module-level and public so the tests exercise THIS
    function rather than a copy of it — a mirrored loop in a test file is worth exactly as much as
    its fidelity to the original, which decays silently.
    """
    for role_out, pool in zip(roles_out, role_pools):
        product = role_out.get("product")
        if not product or not _is_interstitial(product):
            continue
        replacement = None
        if role_out.get("required"):
            replacement = next((s for c in pool if not _is_interstitial(s := _summary(c))), None)
        if replacement is not None:
            role_out["product"] = replacement
            role_out["substituted"] = "unresolved_link"
        else:
            # UNCOVERED, not silently blanked. `covered` feeds `set.covered` / `required_covered`,
            # and `pool_trace` is where Pass D 31a established that a lost role must carry the
            # reason it was lost — a role that vanishes with no attribution is the same
            # unaccountable gap as the card this fixes, one layer down.
            role_out["product"] = None
            role_out["covered"] = False
            role_out["alternatives"] = []
            role_out.setdefault("pool_trace", {})["dropped"] = "unresolved_link"
    return roles_out


def _effective_url(product: dict[str, Any] | None) -> str:
    """The URL a card would actually open — what `app_feed` and `_look_entry` both emit."""
    p = product or {}
    return str(p.get("retailer_url") or p.get("url") or "")


def _is_interstitial(product: dict[str, Any] | None) -> bool:
    """Does this product still point at a Google Shopping interstitial rather than a retailer?"""
    from urllib.parse import urlparse

    try:
        host = urlparse(_effective_url(product).strip()).netloc.lower()
    except ValueError:
        return False
    host = host[4:] if host.startswith("www.") else host
    return any(host == h or host.endswith("." + h) for h in _INTERSTITIAL_HOSTS)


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
    mart_signals: dict[str, Any] | None = None,
    mart_scores: dict[str, Any] | None = None,
    budget_ceilings: dict[str, Any] | None = None,
    # R5 Pass D (31a) — the NEGATIVE rotation channel, which never reached this half.
    exclude: set[tuple[str, str]] | None = None,
    # R6 C2 — the variant twin, TERMINAL only, same contract as `exclude` on this path.
    exclude_variants: set[tuple[str, str]] | None = None,
    demote_keys: set[tuple[str, str]] | None = None,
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
    checker in tests; None uses the env-gated default.

    `exclude` / `demote_keys` (R5 Pass D, 31a) are the negative half of the rotation channel.
    `build_blended_feed` has computed all three rotation inputs for a long time and handed them only
    to `build_feed`; `resolve_look` did not accept them, so a product the user had explicitly
    rejected could still fill a look role. The POSITIVE half always arrived, because it travels a
    different route: `mart_signals`/`mart_scores` are ledger state carried on `spec.user_context`
    and read by `_apply_taste_sourcing`, which this function invokes by hand. The three lists are
    per-drop rotation state passed as `build_feed` PARAMETERS and consumed by `feed._rotate_picks`,
    which this function never called. It does now, in the same pipeline position the standalone half
    applies it.

    `exclude` here is TERMINAL EXCLUDES ONLY — the exact products a gesture rejected. The neutral
    N-week no-repeat window is deliberately NOT passed: `mart._std_shown_ids` skips look entries
    outright, under a standing ruling (CD #229 D2) that looks rotate on taste and their template may
    recur. `soft_demote_brands` is likewise held out, as a separate decision."""
    target_colors = [engine_color(role, look) for role in look.roles]
    specs = [
        role_to_spec(
            look,
            role,
            taste_identity=taste_identity,
            tier=tier,
            gender=gender,
            currency=currency,
            color=tc,
            mart_signals=mart_signals,
            mart_scores=mart_scores,
            budget_ceilings=budget_ceilings,
        )
        for role, tc in zip(look.roles, target_colors)
    ]
    # CD #207 P0-C applied to LOOKS (re-audit board #330): a look was resolution-blind to the
    # Mart's reaction signals — a rejected brand could still land in a role. Gate on signals
    # PRESENT so a signal-less resolve is byte-identical to today (the frozen look measurement
    # and grader tuning are untouched); the looks ship config (brand_gate_filtered_budget) has
    # no graph_prefer, so — exactly like the source-quality pass below — we invoke it here.
    # R3 Pass F (item 7): the gate now opens for EITHER channel. It used to test `mart_signals`
    # alone, and that is the same silent-zero trap the SIGNAL_KEYS comment above describes, one
    # class up: a user whose ledger is scores-only — every signal typed, nothing in the legacy
    # free-text buckets — reads as signal-less, so `_apply_taste_sourcing` never runs and the whole
    # of item 7's wiring reports a clean zero that is indistinguishable from working correctly.
    # R4 Pass D: ANY populated channel, derived rather than named. This clause used to list
    # ("brand", "tag") and the `cat` channel would have been invisible to it — a user whose only
    # scores are category affinities (every liked brand off-graph, so nothing reaches
    # `brand_scores`) would have read as signal-less, which is the precise failure the comment
    # above describes. Same hardcoded-enumeration shape as `feed._spec_scores`, found by asking
    # who else lists the channels.
    _apply_signals = bool(mart_signals and any(mart_signals.get(k) for k in SIGNAL_KEYS)) or any(
        (mart_scores or {}).values()
    )
    # Looks get an EXPLICIT local-merge policy (CD board id 37), read at call time so the looks A/B
    # can flip it per run. Live default is "serp_leads" (SerpAPI leads, the control); "local_leads" is
    # the A/B alternative (argued to give better set/tier coherence). Standalone uses "alternate".
    import utils.config as _config

    _looks_policy = getattr(_config, "SHOPIFY_LOOKS_LOCAL_POLICY", "serp_leads")
    # Roles resolve concurrently — no cross-role deps in v1 (CD #149).
    results = await asyncio.gather(
        *[
            runner.run_spec(
                s, config, search_fn=search_fn, with_taste=with_taste, judge_fn=judge_fn, local_policy=_looks_policy
            )
            for s in specs
        ]
    )

    roles_out: list[dict[str, Any]] = []
    # R6 C1: parallel to `roles_out`, index for index. Local, never returned, never persisted.
    role_pools: list[list[dict[str, Any]]] = []
    for role, spec, res, target_color in zip(look.roles, specs, results, target_colors):
        products = res["products"]
        # R5 Pass D (31a). THE POOL TRACE, and the ORDER it records is not the order the review
        # assumed. 31d's ceiling does NOT run here — it runs INSIDE the engine
        # (`engine._apply_constraint_filter`, before `run_spec` returns) because 31d works by
        # stamping `budget_max` onto the spec rather than adding a pass to this loop. So the ceiling
        # is ALWAYS upstream of the exclusion, by construction, and the two cannot be reordered
        # without moving 31d out of the spec.
        #
        # That is exactly why this trace exists. A role the ceiling narrowed inside the engine, and
        # the exclusion then emptied, would otherwise be attributed entirely to the exclusion — the
        # last stage anyone can see. `arrived` is what survived the engine (ceiling included);
        # `after_taste` is post-rejection/elimination; `after_rotation` is post-exclusion. An empty
        # role can now name every stage that narrowed it.
        pool_trace: dict[str, int] = {"arrived": len(products)}
        # CD #233 item 1: source quality — DROP of pure-P2P resale (Poshmark/eBay/Grailed) +
        # retailer-rank demote, BEFORE the color re-rank / pick so a role's product isn't a
        # stranger's secondhand listing (the #216 Todd Snyder/Poshmark case; look-resolution
        # had zero source handling). Runs on the per-role candidate DICTS via the shared engine
        # helper. CD Pass C: `allow_backfill=False` makes this a HARD drop with no floor — a
        # junk-only role goes UNCOVERED (pick=None, omitted from the look) rather than shipping
        # an eBay/Poshmark listing (the R1 eBay-watch leak). A dropped look role is safe: the
        # look still ships with its remaining pieces, so "no pick" beats "junk pick" here —
        # unlike the standalone feed, where the floor keeps a slot filled.
        #
        # R6 PARITY D2 — `drop_low_credibility` was NOT passed here, and the standalone half of the
        # same drop has been dropping those names since R4 Pass A (7a). One feed, two floors: a
        # look ROLE could carry a SHEIN/Temu/Aviva-Wholesale source that the pieces beside it in
        # that very drop were removed for. C5's merchant sweep widened that tier to 45 names and
        # made the gap wider rather than creating it.
        #
        # Marcus's ruling is about the SHELF, not about the config that reached it — "a stylist
        # would never surface Shein", and a look role is a shelf. So the same argument that set
        # `drop_low_credibility=True` on `brand_gate_filtered_sourced` sets it here.
        #
        # NO FLOOR, deliberately, and that is the ruling rather than an oversight (board id 10
        # ruling 1: "a floor here would re-admit SHEIN in the only situation the ruling was written
        # about"). Combined with `allow_backfill=False` above, a role whose whole pool is
        # low-credibility now goes UNCOVERED — omitted from the look, exactly as C1 omits a role
        # that cannot resolve. That is visible in the grader: `looks_grader` scores
        # required_covered / required_total, so set-coherence can fall on a look that previously
        # shipped complete with a junk-tier piece holding a slot. Shipping a piece we would not
        # recommend, to protect a coverage number, is the trade the ruling already refused once.
        if source_quality and products:
            from services.mart.harness.engine import _apply_source_quality

            products = _apply_source_quality(
                products, min_results=max(1, per_role), allow_backfill=False, drop_low_credibility=True
            )

        # RESOLVE RETAILER-AS-BRAND, AFTER SOURCE QUALITY (S1c, 2026-08-28).
        #
        # The standalone path has done this since R2 Pass D2 (`build_feed` passes
        # `resolve_brands=True`); the look path never has. So every look item in every drop has
        # carried whatever `source` happened to be — "Lord & Taylor" for a Brunello Cucinelli
        # trouser is the case already recorded in `feed.py:85-99`.
        #
        # WHAT IT COST, measured 2026-08-28: looks are a third of the cards in a blended drop and
        # carried 11 of 16 off-graph cards in the widening arm. Graph share, distinct-brand count
        # and `max_per_brand` were all computed over a population where a third of the rows named
        # a merchant instead of a maker — so the metric this entire workstream optimises was wrong
        # on the surface where the problem actually lives.
        #
        # HERE AND NOT VIA `resolve_brands=True`, which is the option `feed.py:97-99` considered
        # and rejected, correctly: `run_spec` resolves BEFORE the engine returns, and
        # `classify_source` falls back to display-name matching over (source, brand, title)
        # because live SerpAPI hands back a Google-redirect URL. Rewriting `brand` ahead of
        # `_apply_source_quality` deletes the merchant-name signal the source tier is derived
        # from. Running it immediately AFTER keeps that signal intact for the pass that needs it
        # and gives every later reader the real brand. `source` is never touched, so the taste
        # re-rank and the gender pass below see exactly what they saw before.
        # ONLY WHERE THE BRAND FIELD IS ACTUALLY A RETAILER, which the first cut got wrong and the
        # suite caught. `resolve_brand`'s last resort (branch c) returns the RAW SOURCE — "at least
        # a real entity name" — and that is the right answer when the incoming brand is a retailer
        # and the wrong one when it is already correct. Applied unconditionally it took a row
        # carrying `brand="Timberland"`, `source="huckberry.com"` and a title with no brand token
        # in it, and overwrote a good maker with the merchant's domain. Strictly worse than doing
        # nothing, on the path this exists to improve.
        #
        # So the rewrite is gated on the condition it is named for: the brand field is empty, or is
        # itself a known retailer, or is domain-shaped. That is exactly the "Lord & Taylor for a
        # Brunello Cucinelli trouser" case and nothing else.
        if products:
            from services.mart.harness.brands import _is_known_retailer, _looks_like_domain, resolve_brand

            for _p in products:
                _existing = str(_p.get("brand") or "").strip()
                if _existing and not _is_known_retailer(_existing) and not _looks_like_domain(_existing):
                    continue
                _resolved = resolve_brand(_p)
                if _resolved and _resolved != _existing:
                    _p["brand"] = _resolved

        # HARD GATES ON OFF-GRAPH LOOK CANDIDATES (CD ruling, option b).
        #
        # MEASURED 2026-08-28: of 21 off-graph cards in the diversity arm, 10 shipped inside looks
        # — and every repeat offender was on this side (Drew's Boots x4, andorwith x3). The
        # standalone admission bar lives in `feed.build_feed`, which never touches this path, so
        # the bar designed against the Valmont labelling was running on half the problem and the
        # half it could not reach is the half that produced Valmont.
        #
        # HARD GATES ONLY, and that is the whole ruling. A scoring bar here would trade complete
        # outfits for brand quality: this path runs `allow_backfill=False` ("no pick beats a junk
        # pick"), so an emptied REQUIRED role fails the completeness gate and drops the entire
        # look. A hard gate cannot make that trade — it removes only what was never legitimately
        # fillable. Valmont Wear was EU-only against a US shopper and is caught; Drew's Boots
        # clears all three gates and still ships, which is the intended outcome.
        #
        # SCOPED TO OFF-GRAPH, matching the standalone bar rather than quietly widening past it.
        # A curated brand has been vouched for by a human; subjecting it to a heuristic geography
        # check here would be a new behaviour on a population this workstream never measured.
        # Runs AFTER the brand resolution above, because `_score_slug` needs the real brand to
        # tell off-graph from retailer-as-brand.
        if products:
            from services.mart.harness.admission import hard_gates
            from services.mart.harness.engine import _score_slug

            _cat = getattr(role, "canonical_category", None) or spec.category
            _kept: list[dict[str, Any]] = []
            _gate_reasons: list[str] = []
            for _p in products:
                if _score_slug(_p):  # on the curated graph — vouched, not this gate's business
                    _kept.append(_p)
                    continue
                _ok, _trace = hard_gates(_p, category=_cat, gender=gender)
                if _ok:
                    _kept.append(_p)
                else:
                    _gate_reasons.append(str(_trace.get("rejected") or "?"))
            # RECORDED ON `pool_trace`, not logged. Pass D 31a established that a role must be
            # able to name every stage that narrowed it, and a gate that can empty a required role
            # and drop a whole look is exactly the stage a reader will come looking for. Sparse:
            # the keys are absent when the gate took nothing, so a clean role stays clean in the
            # report rather than rendering a zero.
            if _gate_reasons:
                pool_trace["after_hard_gates"] = len(_kept)
                pool_trace["hard_gate_reasons"] = ",".join(sorted(set(_gate_reasons)))
            products = _kept
        # R4 Pass B (B6 validation): the look path had NO gender pass. It applies source-quality and
        # taste-sourcing to these candidate dicts and nothing that asks whether the garment is for
        # this user's gender at all — so a wrong-gender piece could fill a role and only the grader
        # would notice, as an off-PALETTE flag. OBSERVED, Richard wk0: a New Balance Women's 574 in
        # the FEET role of a men's look.
        #
        # Runs BEFORE the color re-rank and the pick, alongside the other post-fetch passes, and
        # never backfills — the role simply goes unfilled, which is the `allow_backfill=False`
        # convention this path already uses one line above ("no pick beats a junk pick"). A look
        # ships with its remaining pieces; the standalone feed is the one that keeps a slot filled.
        if products:
            from services.mart.harness.engine import _apply_gender_filter

            products = _apply_gender_filter(products, gender)
        # Reaction-signal pass (re-audit board #330): hard-drop the user's rejected brands and
        # demote `away` taste directions on this role's candidates, reusing the SAME engine pass
        # the feed applies (reads spec.user_context.mart_signals, threaded via role_to_spec). Runs
        # on the candidate DICTS, after the source-quality drop and BEFORE the color re-rank/pick,
        # so a rejected brand leaves the look; never drops to empty (the pass keeps the original
        # pool if a rejection matched everything). Only when signals are present.
        #
        # R5 Pass C: this call now also carries the REGISTER axis, which it gets for free — the
        # register contribution lives inside `_candidate_score`, and this is the same pass. What it
        # did NOT get for free was the trace: `counters` was omitted here, so every register demote
        # on the look half would have measured as a clean zero, indistinguishable from an axis that
        # never ran. That is the silent-zero trap this file's own comment three lines up describes,
        # and it is the reason the counters are threaded rather than left to the standalone half.
        # Merged into the role's existing counter dict so it reaches the same diagnostics the
        # per-role read below already surfaces.
        if _apply_signals and products:
            from services.mart.harness.engine import _apply_taste_sourcing, _safe_graph

            products = _apply_taste_sourcing(
                products,
                spec,
                _safe_graph(),
                counters=res.setdefault("counters", {}),
                # A soft register lean must not be able to empty a role and gut the outfit — see
                # the `register_wipe` note in `_apply_taste_sourcing`. Stated rejections and the
                # brand elimination band still apply here in full.
                register_wipe=False,
            )
        pool_trace["after_taste"] = len(products)

        # R5 Pass D (31a). THE ROTATION PASS, in the same pipeline position the standalone half
        # applies it: after taste sourcing, before the colour re-rank.
        #
        # `per_need=len(products)` asks for the whole reordered-and-filtered list rather than a top
        # pick — `_rotate_picks` truncates by design for the feed, and the look path wants only its
        # ordering and its exclusion, because the colour re-rank below still needs a pool.
        #
        # NO FLOOR: a role whose entire candidate list is excluded goes UNCOVERED, which is the
        # `allow_backfill=False` convention this path already uses two passes up ("no pick beats a
        # junk pick"). The consequence is real and was ruled rather than discovered: an uncovered
        # REQUIRED role sets `complete=False`, and `_look_taste_score` then clamps the look to
        # min(taste, 0.0) — so honouring an exclusion inside a look can cost the whole look at
        # looks_count=1. That is why `pool_trace` records where the pool went.
        if (exclude or exclude_variants or demote_keys) and products:
            from services.mart.harness.brands import resolve_brand
            from services.mart.harness.feed import _rotate_picks
            from services.mart.harness.identity import normalize_key

            products, rot_stats = _rotate_picks(
                products,
                len(products),
                exclude or set(),
                set(),  # soft_demote_brands held out — a separate decision (CD)
                demote_keys or set(),
                # R6 C2: a gesture rejection covers the colourway on this half too. Same TERMINAL-only
                # contract as `exclude` above — the neutral window never reaches the look path at all
                # (CD #229 D2), so there is nothing here for the variant key to over-reach into.
                exclude_variants=exclude_variants or set(),
                # See `_rotate_picks`: the raw brand field on this path is the RETAILER, so the
                # default key would never match. `resolve_brand` WITHOUT the graph-slug step, which
                # is what `Mart._demote_key` writes with — `_score_slug` would blank every
                # off-graph key and this whole wiring would report live while doing nothing.
                brand_of=lambda p: normalize_key(resolve_brand(p)),
            )
            if rot_stats.get("excluded"):
                res.setdefault("counters", {})["rotation"] = {
                    "excluded": rot_stats["excluded"],
                    "considered": rot_stats["considered"],
                }
        pool_trace["after_rotation"] = len(products)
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
        # R6 C1: keep a bounded slice of the runners-up for the interstitial substitution below.
        # LOCAL ONLY — deliberately not stashed on the role dict, which is persisted into
        # `users.mart_state` (the reason `build_blended_feed` has a `diagnostics` flag at all).
        #
        # DRAWN FROM `pool` THEN `products`, not from `pool` alone. `pool` is the COLOUR-re-ranked
        # list and collapses to the colour matches when any exist — measured: a one-match colour
        # re-rank leaves `pool` a single element, so a perfectly good resolvable candidate sitting
        # in `products` was invisible to the substitution and the role dropped instead. Colour is a
        # preference and a dead link is a defect, so the colour matches are still tried FIRST and
        # the rest of the pool is the fallback behind them.
        _seen_sub = {id(pick)}
        substitutes: list[dict[str, Any]] = []
        for cand in [*pool, *products]:
            if id(cand) in _seen_sub or len(substitutes) >= _SUBSTITUTE_DEPTH:
                continue
            _seen_sub.add(id(cand))
            substitutes.append(cand)
        role_pools.append(substitutes)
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
                # R5 Pass C: what the shared taste pass did to THIS role — register resolution and
                # drops included. Present only when the pass ran (signals present), so an absent key
                # means "no signals", never "signals that did nothing".
                **({"taste_sourcing": ts} if (ts := counters.get("taste_sourcing")) else {}),
                # R5 Pass D (31a): what the ROTATION pass did — present only when it excluded
                # something, same present-only convention as `taste_sourcing` above.
                **({"rotation": rot} if (rot := counters.get("rotation")) else {}),
                # R5 Pass D (31a). Where this role's pool went, stage by stage, so an UNCOVERED role
                # names every stage that narrowed it rather than only the last one visible from here.
                # `arrived` is post-engine and therefore ALREADY carries 31d's ceiling drop, which
                # runs upstream inside `run_spec`; a role the ceiling narrowed and the exclusion then
                # emptied would otherwise read as a pure exclusion failure.
                "pool_trace": pool_trace,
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

    # R6 C1 (board id 6, ruling 2). NO ROLE SHIPS AN INTERSTITIAL, under any outcome.
    #
    # THE ORDER IS THE MECHANISM, and it is three steps in this sequence:
    #   1. the enrichment above fires (it is already wired to this path — the R5 read that it was
    #      not was wrong; what was actually happening is that the harness defaults resolve_links
    #      False for cost while prod's `mart_factory` defaults it True)
    #   2. if the pick STILL points at google.com, substitute from the runners-up
    #   3. if nothing substitutes, DROP the role — a missing role beats a dead link
    #
    # SUBSTITUTION IS FREE, NOT A SECOND API CALL. It only accepts a candidate that is ALREADY
    # natively resolvable, which in practice means a Catalog row: `catalog_mapper` sets
    # retailer_url from checkout_url at emit, so those rows never needed the enrichment at all.
    # Paying another Immersive call per runner-up to find out would multiply the cost of the
    # cheapest half of the fix.
    #
    # AN OPTIONAL ROLE DOES NOT ATTEMPT SUBSTITUTION. Marcus's ruling is "drop accent
    # unconditionally", and the accent role is `required: false` in all three looks that carry one
    # while ALSO being structurally SerpAPI — `retrieval/router.route` short-circuits accessories to
    # SerpAPI pre-call, unconditionally — so its pool is interstitials the whole way down. Verified
    # against the grader rather than assumed: `looks_grader` computes
    # coverage_score = required_covered / required_total, and an optional role is in neither term,
    # so dropping one cannot move set-coherence's coverage axis at all.
    # `zip` below pairs these POSITIONALLY, and the two appends sit ~30 lines apart inside one long
    # loop body. A future edit adding an early `continue` between them would misalign every
    # subsequent role — role N would substitute from role N+1's candidates — and `zip` would
    # truncate rather than complain. Cheap assertion, silent and expensive failure.
    assert len(role_pools) == len(roles_out), "role_pools desynced from roles_out"
    drop_unresolved_roles(roles_out, role_pools)

    required = [r for r in roles_out if r["required"]]
    required_covered = [r for r in required if r["covered"]]
    scores = [r["score"] for r in roles_out if r["score"] is not None]
    return {
        "look_id": look.look_id,
        "name": look.name,
        "taste_lane": look.taste_lane,
        # R3 Pass F (item 6): the lane in graph vocabulary rides through to the feed entry, because
        # `assemble_blend` orders on it. Without this the blend would fall back to matching the
        # free-text lane, which is the N2 defect the tags exist to remove.
        "taste_tags": list(getattr(look, "taste_tags", None) or []),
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
