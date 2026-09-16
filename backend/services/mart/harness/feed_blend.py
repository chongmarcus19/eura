"""Feed-from-Looks blend assembler — the proactive feed as a BLEND of origins.

Founder steer #182 + CD #188/#189: the feed is NEVER all-looks. It blends three
output ORIGINS into one drop:

  (1) explicit user-SET NEEDS that lead       — NEW, Marcus's lane (a `user_needs`
      table he writes; the mart only CONSUMES it). NOT WIRED here yet — see the
      "ORIGIN 1 — NOT WIRED" block in `build_blended_feed` for the exact plug-in
      point. THE GOAL (founder #182): a need the user actually stated ("I need a
      winter coat") should LEAD the feed, and because those needs are captured at
      session-end distillation and fulfilled/expired over time, the feed visibly
      gets BETTER with each interaction — the stylist who listened, not a search box.
  (2) Eura-INFERRED gap/affinity/enhancement  — EXISTS: need_generator -> build_feed.
      These are the standalone "loose pieces" a stylist pulls.
  (3) "Looks Eura made for you"               — the resolver's output, each look kept
      WHOLE as a CONTAINER entry (one entity wrapping its role products), so the
      set-coherence the resolver works for stays legible in the feed and the grader
      can score a look as a unit. CD #188: container, NOT flattened into the piece
      stream (flatten destroys the set entity).

Composition (CD #189, the LOCKED default): 2 look containers + ~7 standalone items
= 8-10 visible cards. A real stylist shows ~2 outfits then a handful of separate
pieces, not a 4-outfit lookbook. The ratio is CONFIGURABLE (`looks_count` /
`standalone_count`) — the cadence simulator sweeps it; we don't hardcode the answer.

Two layers, mirroring the rest of the harness:
  - `assemble_blend` is PURE (entries in -> blended feed out): the ratio / dedup /
    ordering logic, trivially unit-testable.
  - `build_blended_feed` is the orchestrator: resolve+grade the looks (origin 3) and
    generate+build the standalone items (origin 2), transform each to entries, blend.
    Injectable seams (search_fn / completers / resolvers) so it runs fully offline.
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextvars import ContextVar
from typing import Any

from services.mart.garment_vocab import canonical_garment, has_usable_name
from services.mart.harness.identity import product_identity
from services.mart.harness.variant_key import variant_key

logger = logging.getLogger(__name__)

# CD #189 LOCKED default blend: 2 look containers + ~7 standalone pieces = 8-10 cards.
BLEND_LOOKS_DEFAULT = 2
BLEND_STANDALONE_DEFAULT = 7

# CD Pass C (P6): reserves per need for the blend's slot backfill. 2 is enough to cover the
# measured failure (the top reserve is often junk resale and gets filtered) without bloating
# the payload. Costs no extra SerpAPI calls — these products are already fetched and ranked.
_RESERVE_PER_NEED = 2

# Board 42, Marcus's ruling, and it is a CEILING rather than a tuning knob. A drop short by 1 or 2
# widens; a drop short by 3 or more ships short and reports that this fired.
#
# WHY IT IS CAPPED AT ALL. A widened need is BY CONSTRUCTION a need the generator did not rank in
# this user's top seven — we are asking for it only because a cap emptied a slot. At small k that
# is a fair trade for a feed whose size is predictable. Unbounded, the feed converges on whatever
# garment happens not to be saturated: the right SIZE and the wrong CONTENT, which is the M1
# failure mode ("shipping short beats shipping something the user did not ask for") arriving
# through a different door. The ceiling is the thing that keeps the trade small.
WIDEN_MAX_K = 2

# Board 90. Categories a MEN'S drop must never be widened into. Deliberately a small explicit set
# rather than anything derived: `dresses` and `skirts` are the only two garments in the vocabulary
# that are women's by construction, and a derived rule would be a fourth mapping of a question three
# vocabularies already answer badly. If a men's dress ever becomes a product decision, this is the
# one line that changes.
_WOMENS_ONLY_CATEGORIES = frozenset({"dresses", "skirts"})

LOOK_ENTRY = "look"
ITEM_ENTRY = "item"

# R3 Pass C (C2). Need categories that name MORE THAN ONE garment family, so they cannot stand in
# for a garment key. Mirrors need_generator._CATEGORY_TERMS: every other category there maps to one
# family (`boots` -> boot, `sneakers` -> sneaker/trainer, `knitwear` -> sweater...), and these two
# map to ten and six respectively. Kept here rather than imported so the blend layer does not take
# a dependency on the generator's prompt vocabulary; if a third catch-all is ever added there, the
# cost of missing it is an over-merge, which is why the list is stated explicitly instead of derived.
_MULTI_FAMILY_CATEGORIES: frozenset[str] = frozenset({"accessories", "jewelry"})


def _identity(entry: dict[str, Any]) -> tuple[str, str]:
    """Dedup key shared by look-internal products and standalone items — the same
    product can be both inside a look and surfaced as a loose piece (feed._identity).

    R3 Pass C (C3): one shared normalizer across every identity site — see `harness/identity`."""
    return product_identity(entry)


def _variant_identity(entry: dict[str, Any]) -> tuple[str, str]:
    """R6 C2 dedup key that sees through a colourway change — see `harness/variant_key`.

    DELIBERATELY NOT added to `identity.IDENTITY_SITES`. That registry exists to force six functions
    to agree on ONE key; this is a SECOND key with different semantics, and enrolling it there would
    invite exactly the merge the commit is built to avoid. `_identity` above is untouched, so
    `_entry_key` and `change_rate` are untouched."""
    return variant_key(entry)


# ---------------------------------------------------------------------------
# Transform — resolver output / build_feed item -> a feed ENTRY
# ---------------------------------------------------------------------------


def look_to_feed_entry(resolved: dict[str, Any], grade: dict[str, Any] | None = None) -> dict[str, Any]:
    """Turn a `looks_resolver.resolve_look` result (+ optional `looks_grader` grade)
    into a CONTAINER feed entry: one look entity wrapping its COVERED role products
    (CD #188). UI renders the container however (folder / carousel / stacked cards) —
    the schema is the same either way. Roles that resolved to nothing are omitted from
    `items` but still counted in `role_total`/`covered` so coverage stays honest."""
    roles = resolved.get("roles", []) or []
    items: list[dict[str, Any]] = []
    for r in roles:
        p = r.get("product")
        if not p:
            continue
        items.append(
            {
                "slot": r.get("slot"),
                "category": r.get("category"),
                "descriptor": r.get("descriptor"),
                "eura_pov": r.get("eura_pov"),
                "role_score": r.get("score"),
                "on_color": r.get("on_color"),
                # product_id keys the app's bookmark/analytics on a look's INTERNAL pieces,
                # same as a standalone item (§4.1c); price_currency lets app_feed serialize a
                # look piece's real currency instead of hardwiring USD. Both ride from
                # looks_resolver._summary. Additive — absent on mock/fixture data.
                "product_id": p.get("product_id"),
                "title": p.get("title"),
                "brand": p.get("brand"),
                "price": p.get("price"),
                "price_amount": p.get("price_amount"),
                "price_currency": p.get("price_currency"),
                # rating/reviews come through `looks_resolver._summary`, whose comment calls that
                # whitelist "a true mirror of feed._flat" — and it is. THIS whitelist was the one
                # that broke the mirror, and the two were near-exact complements: `_summary` kept
                # rating/reviews/price_amount and dropped engine/seller_domain, this one kept
                # engine/seller_domain and dropped rating/reviews/price_amount. Each layer
                # forwarded what the other discarded, so nothing survived both and every look item
                # reached the caller missing all five.
                #
                # `price_amount` had no consumer yet, which is why nobody noticed; the review
                # signal is the first thing to ask for it.
                "rating": p.get("rating"),
                "reviews": p.get("reviews"),
                "source": p.get("source"),
                "url": p.get("retailer_url") or p.get("url"),
                "image_url": p.get("image_url"),
                "retailer_url": p.get("retailer_url"),
                # Same provenance carry as the standalone entry builder — a look's internal
                # pieces are retrieved too, so they are equally mixed-engine under Branch B.
                "engine": p.get("engine") or "",
                "seller_domain": p.get("seller_domain") or "",
            }
        )
    # R5 Pass D (31a). WHY AN UNCOVERED ROLE IS UNCOVERED, carried to a reader.
    #
    # `resolve_look` computes a per-role `pool_trace` (arrived / after_taste / after_rotation) and a
    # rotation counter, and this whitelist is where they died: it copies a fixed field set off each
    # role and `continue`s on roles with no product — which is precisely the role the trace exists
    # to explain. Everything below it (the blend, the persisted ledger, the report) therefore saw an
    # uncovered role with no reason attached, and CD's requirement to attribute a lost role would
    # have been satisfied in the computation and nowhere else.
    #
    # UNCOVERED ROLES ONLY, and present-only. This dict is persisted into `users.mart_state` (the
    # reason `build_blended_feed` has a `diagnostics` flag at all), so it must stay near-zero in the
    # healthy case: a fully-covered look carries no key at all, and a broken one carries a handful
    # of ints for the roles that actually failed.
    #
    # `arrived` is post-ENGINE, so it already reflects 31d's ceiling drop — that filter runs inside
    # `run_spec` before the role loop begins. A role the ceiling narrowed and the exclusion then
    # emptied shows both stages here rather than reading as a pure exclusion failure.
    role_diag = [
        {
            "slot": r.get("slot"),
            "pool": r.get("pool_trace") or {},
            **({"rotation": rot} if (rot := r.get("rotation")) else {}),
        }
        for r in roles
        if not r.get("covered") and r.get("pool_trace")
    ]
    s = resolved.get("set", {}) or {}
    entry: dict[str, Any] = {
        "type": LOOK_ENTRY,
        "look_id": resolved.get("look_id"),
        "name": resolved.get("name"),
        "taste_lane": resolved.get("taste_lane"),
        "taste_tags": resolved.get("taste_tags") or [],  # R3 Pass F: what the taste sort reads
        "palette": resolved.get("palette"),
        "silhouette": resolved.get("silhouette"),
        "eura_pov": resolved.get("eura_pov"),
        "items": items,
        "item_count": len(items),
        "role_total": s.get("role_total"),
        "covered": s.get("covered"),
        "complete": s.get("complete"),
        "set_score": s.get("mean_role_score"),
        # set_coherence drives ordering when a grade is present; None falls back to set_score.
        "set_coherence": (grade or {}).get("set_coherence") if grade else None,
    }
    if role_diag:  # present-only — absent on a fully-covered look
        entry["role_diag"] = role_diag
    if grade is not None:
        entry["grade"] = {
            "set_coherence": grade.get("set_coherence"),
            "judge": grade.get("judge"),
            "flags": grade.get("flags"),
        }
    return entry


def _drop_unnamed(entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Split feed entries into (kept, dropped_count) on whether the product names anything.

    Returns the count rather than logging it: an unnamed product that vanishes silently is the same
    unaccountable gap as the cards this fixes, one layer down. The count reaches `short_reasons` as
    its own key so an underfill traceable to this is never misread as pool exhaustion.
    """
    kept = [e for e in entries if has_usable_name(e.get("title"))]
    return kept, len(entries) - len(kept)


def _item_entry(item: dict[str, Any]) -> dict[str, Any]:
    """Tag a build_feed flat item (origin 2 standalone piece) as an item entry. Origin
    1 explicit needs, once Marcus's read lands, become item entries too (same shape,
    distinguished by `origin`).

    R2 Pass A: stamp the product-derived garment family here — this is the ONE transform both
    the standalone items and the backfill reserves pass through, so the per-garment cap and the
    backfill that honors it read the same key. `category` can't serve: it is `need.category`, a
    coarse label the need generator stamped, not an attribute of the product that came back."""
    title = item.get("title") or ""
    garment = canonical_garment(title)
    if title and not garment:
        # An empty key silently bypasses the per-garment cap (the item competes on score alone).
        # Usually correct — accessories with no garment noun (wallet, tote, socks) — but it is
        # also how a garment we FAILED to key slips a duplicate through: board id=7, a singular
        # "Straight Jean" keyed '' while "Selvedge Jeans" keyed 'jeans'. Debug-level so a dup is
        # greppable after the fact, without spamming the legitimate accessory case.
        logger.debug("garment_key_empty: title=%r bypasses the per-garment cap", title)
        # R3 Pass C (C2). Fall back to the NEED's category so the cap still has something to hold.
        # Measured over 215 drops on disk: 27.9% carry at least one unkeyed card and 8.4% carry two
        # or more — and only that 8.4% is a population where the cap can be defeated at all. The
        # observed unkeyed cards are sneakers and watches whose titles are model names ("ALD / NB
        # Made in USA 996", "Arctic Field Ice Sunray"), plus accessories with no garment noun.
        #
        # NAMESPACED with a `cat:` prefix on purpose. Un-namespaced, a `boots` need would collide
        # with a real `boot` key through `_norm`'s plural rule — a merge that happens to be right
        # sometimes, by accident, and is impossible to reason about later. Every merge this makes
        # is a designed one, and it is greppable in a report.
        #
        # SCOPE, load-bearing: this key is BLEND-LAYER ONLY. It feeds `max_per_garment` and nothing
        # else, and it is deliberately NOT routed into C5's exclusion key — see `_add_disliked`.
        # `category` is the need label, so it can differ for the same product across drops; that is
        # harmless for a cap evaluated within one drop and would be silent corruption for a key
        # whose whole purpose is matching itself across drops.
        #
        # MULTI-FAMILY CATEGORIES ARE EXCLUDED, and that is not a hedge — it is the measured cost.
        # The fallback only works because most need categories name ONE garment family, so two
        # unkeyed items sharing one are genuinely the same thing. `accessories` and `jewelry` are
        # not: need_generator._CATEGORY_TERMS defines `accessories` as belt/bag/hat/cap/beanie/
        # scarf/sunglasses/glove/tie/sock and `jewelry` as ring/bracelet/necklace/chain/pendant/
        # earring. Keying on those would cap a wallet against a tote — which is exactly what
        # `test_garment_cap_never_caps_an_empty_key` has always asserted must not happen, and it
        # caught this when the fallback was first written unconditionally.
        cat = str(item.get("category") or "").strip().lower()
        if cat and cat not in _MULTI_FAMILY_CATEGORIES:
            garment = f"cat:{cat}"
    return {"type": ITEM_ENTRY, **item, "garment": garment}


# ---------------------------------------------------------------------------
# Assemble — the pure blend (ratio / dedup / order)
# ---------------------------------------------------------------------------


def _look_coherence(le: dict[str, Any]) -> float:
    """The look's QUALITY term, in [0, 1] — grader coherence, else mean role score, else 0.0.

    R3 Pass F (item 5) replaced `_look_rank`, which returned `(is_none, -score)` so an ungraded look
    sorted last regardless of anything else. Under a SUMMED key that leading bool would rank
    grade-presence above taste, which is backwards, so an absent score reads as 0.0 instead.
    Reachable only in theory: both quantities are per-look and uniformly present or absent
    (`grade_looks` is on or off for a whole build, and `set_score` is always emitted), so a mixed
    set does not occur in production — but a test pins the equivalence rather than trusting the
    argument."""
    sc = le.get("set_coherence")
    if sc is None:
        sc = le.get("set_score")
    return float(sc or 0.0)


def _look_rank_tiebreak(le: dict[str, Any]) -> bool:
    """Ungraded-and-unscored looks sort last among exact ties — the residue of `_look_rank`'s
    None-handling, kept so a look carrying no quality signal never wins a coin-flip against one
    that does."""
    return le.get("set_coherence") is None and le.get("set_score") is None


def _item_rank(it: dict[str, Any]) -> tuple[bool, float]:
    sc = it.get("score")
    return (sc is None, -(sc or 0.0))


_PUNCT = re.compile(r"[^a-z0-9]+")


def _norm(s: Any) -> str:
    """Squash to bare alnum so 'old-money' / 'old_money_weekend' / 'Old Money' all align."""
    return _PUNCT.sub("", str(s or "").lower())


# R3 Pass F (item 5) — how much a taste signal is worth against a look's QUALITY.
#
# `set_coherence` is in [0, 1], so the largest quality advantage one look can hold over another is
# 1.0. At weight 2.0 a score of -5 (a spoken hard direction, "less rugged workwear") contributes
# exactly -1.0 — it cancels a perfect quality advantage, and no more. That makes the calibration
# arguable rather than arbitrary: -1 (one card tap) tilts by 0.2, -3 (a soft spoken preference)
# tilts by 0.6 and can still lose to a much better-resolved look, -5 always sinks below a neutral
# look, and -10 (an elimination) sinks by 2.0, which nothing can recover.
LOOK_TASTE_WEIGHT = 2.0

# The COLD term: at first drop the score ledger is empty by construction, so the warm term above is
# 0.0 for every look and ordering collapses to quality — which is taste-blind and identical for
# every user. That is Problem 15(a), and no amount of ledger work fixes it, because there is no
# ledger yet. This scores the user's resolved taste tags against the look's own tags instead.
LOOK_COLD_WEIGHT = 0.5

# THE POSITIVE SIDE IS CAPPED; THE NEGATIVE SIDE IS NOT. Sinking an off-lane look costs nothing —
# the worst case is a correct look ordered below another correct look. LEADING with a look costs
# the whole surface: at looks_count=1 the leading look IS the drop. An uncapped positive is the
# Pass E monopoly shape (a scored brand winning every need's top slot) ported to looks.
LOOK_POSITIVE_CAP = 0.5


def _look_taste_score(le: dict[str, Any], tag_scores: dict[str, float], cold_tags: set[str]) -> float:
    """How much this look's LANE is worth to this user, as a term added to `set_coherence`.

    Replaces the 0/1/2 bucket (CD #207 P1-A). Two things were wrong with the bucket and both
    mattered. It was an integer in the FIRST position of the sort tuple, so it outranked quality
    lexicographically and any away hit at any magnitude beat every quality consideration. And it
    matched free text — `taste_lane + look_id + name + PALETTE` — so it responded to a look's
    COLOUR: `away=['navy']` sank Old-Money Weekend and Minimalist Smart-Casual outright, an axis the
    prompt path deliberately keeps separate (#173, CD #223/#225 Part C) and the look path never got.
    Reading graph tags instead forecloses that by construction — 'navy' is not a taste direction,
    so it cannot reach this function at all.

    WARM term: max-magnitude across the look's tags, never a sum (G8, ratified). Brands carry 2.42
    taste directions on average and looks carry 1-2; summing would rank on BREADTH, so a two-tag
    look would sink twice as hard as a one-tag look on the same signal.

    COLD term: tag overlap as a fraction of the look's own tags, so a look that IS the user's lane
    outranks one that merely touches it.

    THE COVERAGE GATE. A positive term applies only when every required role resolved. Otherwise
    the look can still be SUNK but never LIFTED — `min(taste, 0)`. Without this, lane match buys
    more than quality can defend: `set_coherence` is the mean of role coverage, palette cohesion
    and budget fit (`looks_grader`), so coverage is only a THIRD of it, and a look missing two of
    five roles trails a complete one by ~0.2 — which even a capped +0.5 would overcome. A
    half-empty look is not a mediocre artifact, it is a visibly broken one."""
    tags = [str(t).strip().lower() for t in (le.get("taste_tags") or []) if str(t).strip()]
    if not tags:
        return 0.0
    lane = [tag_scores[t] for t in tags if t in tag_scores]
    warm = max(lane, key=abs) if lane else 0.0
    cold = (len(cold_tags & set(tags)) / len(tags)) if cold_tags else 0.0
    taste = LOOK_TASTE_WEIGHT * (max(-10.0, min(10.0, warm)) / 10.0) + LOOK_COLD_WEIGHT * cold
    if le.get("complete") is False:
        return min(taste, 0.0)
    return min(taste, LOOK_POSITIVE_CAP)


# R3 Pass F (item 5b). The magnitude at which a look's lane counts as ELIMINATED — the -10
# elimination weight run through `LOOK_TASTE_WEIGHT`, minus a hair for float comparison.
_LOOK_ELIMINATED_AT = -(LOOK_TASTE_WEIGHT * 0.999)


def _serve_nothing(ranked: list[tuple[dict[str, Any], float]], *, has_lane: bool = False) -> bool:
    """Should this drop lead with NO look at all? R3 Pass F (item 5b), flag-gated, default OFF.

    G9 is ratified — tags demote, they never drop — and `[:looks_count]` is a ceiling, so the sort
    alone always ships SOMETHING. For a user with one candidate that is a real failure: say "stop
    showing me workwear", get -10 on `workwear`, and Rugged-Casual Fall arrives anyway because it
    is the only look that survived selection. A silently ignored elimination is the most
    user-visible thing this pass could leave behind.

    This is not a G9 violation and not a lane elimination: no brand is dropped, nothing is
    persisted as blocked, and the predicate is recomputed from the live score every drop, so a
    later positive brings the look straight back. It is M1 — shipping short beats shipping
    something the user explicitly asked not to see — applied to the look half of the feed. The
    standalone mix is untouched and still fills the drop.

    ALL-OR-NOTHING, AND THAT IS THE CONSERVATIVE READING OF G9, NOT AN OVERSIGHT. It fires only
    when EVERY look that would have shipped is eliminated. In the MIXED case — one acceptable look,
    one eliminated, looks_count 2 — the acceptable look leads and the eliminated one still ships
    behind it. Dropping it instead would be a tag ELIMINATING a lane, which G9 forbids outright;
    serving zero when there is no acceptable lane left is a different act, and it is M1. If the
    mixed case should also stop shipping the eliminated look, that is a ruling to take, not a
    behaviour to infer here.

    R4 PASS B (B5, CD board id 40) — THE POSITIVE FLOOR. The predicate above fires only at the
    ELIMINATION band, which means it answers "did the user forbid this lane" and never "is this lane
    the user's at all". Measured on Richard at wk0: both his candidates score exactly 0.0 (nothing is
    eliminated, because he has never rejected anything), so the flag alone changed nothing for the
    persona the ruling was taken for.

    Marcus's ruling: score against the declared aesthetic and the profile taste, and where nothing
    clears the floor, serve no look. A 0.0 on a profile that HAS a resolved lane is not neutrality —
    it is a look with no overlap with the user's lane at all, and the ledger cannot rescue it because
    a cold user has no ledger. His reasoning for accepting the cost: "the look slot is an extension of
    the mart, not the core. Getting it wrong is worse than leaving it empty. The standalone items are
    the core mart."

    `has_lane` GATES IT, and that gate is the safety net, not a hedge. For a profile whose taste
    resolves to nothing on both channels there is no floor to clear by construction, so a positive
    floor would empty the look slot permanently rather than occasionally — every drop, forever, with
    no signal that could ever fix it. Those profiles keep the elimination-only predicate. Marcus's
    context is that onboarding forces an aesthetic pick so this population should be near-empty in
    prod, but a user who rushes onboarding lands in it, which is exactly who must not be punished.
    """
    import utils.config as _config

    if not getattr(_config, "EURA_MART_LOOK_SERVE_NOTHING", False):
        return False
    if has_lane:
        # Strictly-greater-than zero: a look must show POSITIVE lane overlap, not merely avoid being
        # eliminated. `_look_taste_score` is the sum of the warm ledger term and the cold overlap
        # term, so > 0.0 means "some channel says this look is the user's".
        return all(score <= 0.0 for _, score in ranked)
    return all(score <= _LOOK_ELIMINATED_AT for _, score in ranked)


def _reserve_rank(it: dict[str, Any]) -> tuple[bool, float, int]:
    """Order reserves by their need's score, then by the product's rank WITHIN that need.
    Every reserve of a need inherits that need's single score, so `rank` is what actually
    separates them — without it a need's 3rd-best pick could beat its 2nd-best."""
    return (*_item_rank(it), int(it.get("rank") or 0))


# --------------------------------------------------------------------------- #
# Role composition (Gate 2c) — at most one bottom, footwear preferred
# --------------------------------------------------------------------------- #

# THE BOTTOM SLOT. A dress is in it: it occupies the same place on the body as trousers, which
# is the entire reason "a dress plus a skirt plus trousers" reads as three of one thing rather
# than a wardrobe. 69 of 72 women's drops in the 2026-09-04 sweep carried a dress alongside
# another bottom.
#
# WHY NOT max_per_garment. That cap keys on a garment noun parsed from the TITLE
# (`canonical_garment`), so `trousers`, `skirt` and `dress` are three different families and
# all three ship. It is a duplicate-detector, not a composition rule, and the sweep's 72.9%
# competing-bottoms rate is what that difference costs.
_BOTTOM_CATEGORIES = frozenset({"trousers", "denim", "skirts", "chinos", "shorts", "sweatpants", "dresses"})
_FOOTWEAR_CATEGORIES = frozenset({"sneakers", "boots", "dress_shoes", "sandals"})


def _role_slot(entry: dict[str, Any]) -> str | None:
    """The body slot this card occupies, or None when it does not compete for one.

    Deliberately CATEGORY-based, not title-based. `category` is the need label the generator
    assigned, which is exactly the grain a composition rule wants: it says what the card was
    asked for, where a title says what it happens to be called.
    """
    cat = str(entry.get("category") or "").strip().lower()
    if cat in _BOTTOM_CATEGORIES:
        return "bottom"
    if cat in _FOOTWEAR_CATEGORIES:
        return "footwear"
    return None


def _backfill(
    chosen: list[dict[str, Any]],
    per_brand: dict[str, int],
    *,
    reserves: list[dict[str, Any]] | None,
    deferred: list[dict[str, Any]],
    in_looks: set[tuple[str, str]],
    exclude: set[tuple[str, str]],
    # R6 C2 — the variant channels, defaulted empty so a direct caller is byte-identical.
    in_look_variants: set[tuple[str, str]] | None = None,
    exclude_variants: set[tuple[str, str]] | None = None,
    chosen_variants: set[tuple[str, str]] | None = None,
    standalone_count: int,
    max_per_brand: int,
    max_per_category: int,
    max_per_garment: int,
    dedup: bool,
    enabled: bool,
    # Gate 2c. MIRRORED HERE ON PURPOSE: `_backfill` re-admits items the main pass dropped, so
    # a composition rule enforced only in the main loop is reopened by the refill — the exact
    # bug class this file documents at "the refill door reopens what the main pass rejected".
    role_composition: bool = False,
    per_slot: dict[str, int] | None = None,
    # Board 57 ruling 2. Out-param rather than a second return value, so the direct callers (the
    # tests, the sim) that read `took` keep working untouched. Filled in place; never read here.
    refusals: dict[str, int] | None = None,
) -> dict[str, int]:
    """CD Pass C (P6): refill slots the main pass lost, so the brand cap DISPLACES an item
    instead of DELETING a slot. Mutates `chosen` / `per_brand` in place; returns what it took.

    Three tiers, best-first inside each:
      1. a reserve belonging to a need whose primary pick did NOT survive — restores that
         need's own CATEGORY with a different brand (the measured Theo case: his outerwear
         need lost its A&F pick to the cap, and its own rank-3 candidate is an on-budget
         overcoat from another brand). A flat "best reserve anywhere" rule would hit the
         target size while still shipping him a feed with no jacket.
         R2 Pass A: that only holds for a BRAND-cap loss. A need whose pick lost to the GARMENT
         cap cannot be restored by tier 1 — its own reserves share its garment and are rejected
         again — so the slot correctly falls through to a different-garment tier-2 reserve, or
         the feed ships short. That is the intended cost of the garment cap, not a bug.
      2. any other reserve — a covered need's runner-up (CD's spec option (a)).
      3. LAST RESORT: a deferred item that is NOT over the brand cap.
    Every tier honors dedup / the no-repeat window / the per-category cap / the per-garment cap.
    Off by default (`enabled`) — direct callers of assemble_blend keep the delete-the-slot
    semantics their tests pin.

    R3 PASS E — THE BRAND CAP IS NOW HARD IN TIER 3 TOO (Marcus, board id 10, option A).
    Tier 3 used to pass `enforce_brand=False` on the rule "a 3rd item of one brand beats shipping
    short". Measured under the continuous score model, that rule inverted: a brand carrying a
    positive taste score wins the TOP slot of every need, so each need's reserves are that same
    brand, the main pass hits `max_per_brand` and defers the rest, and tier 3 then re-admitted
    exactly what the cap had just excluded. Over 9 drops with three card likes on one brand, 6
    exceeded the cap and tier 3 had fired in 6 of those 6 — peak 4 of 7 slots, 57% of the feed,
    from three taps. The cap was not bounding the monopoly; it was CREATING the deferred pool the
    monopoly refilled from.

    So the feed now ships SHORT instead. That is the M1 semantics this system already ratified —
    shipping short is an accepted state when the alternative is shipping something the user did not
    ask for — and a 4-of-7 single-brand feed is that. Tier 3 still exists and still does its
    original job for items deferred by anything OTHER than the brand cap."""
    if not enabled or len(chosen) >= standalone_count:
        return {}

    chosen_ids = {_identity(it) for it in chosen}
    # Rebuilt from `chosen` when the caller passes none, exactly as `chosen_ids` above — a
    # direct `_backfill` caller then gets the composition rule for free without knowing the
    # parameter exists, which is what keeps the mirror from being a thing to remember.
    _per_slot: dict[str, int] = dict(per_slot) if per_slot is not None else {}
    if per_slot is None:
        for it in chosen:
            sl = _role_slot(it)
            if sl:
                _per_slot[sl] = _per_slot.get(sl, 0) + 1
    # R6 C2. `chosen_variants` is REBUILT from `chosen` when the caller passes none, exactly as
    # `chosen_ids` is on the line above — a direct `_backfill` caller (the tests, the sim) then gets
    # same-drop variant dedup for free without having to know the parameter exists.
    _chosen_variants: set[tuple[str, str]] = (
        chosen_variants if chosen_variants is not None else {_variant_identity(it) for it in chosen}
    )
    _chosen_variants.discard(("", ""))
    _exclude_variants: set[tuple[str, str]] = exclude_variants or set()
    _in_look_variants: set[tuple[str, str]] = in_look_variants or set()
    # Both rebuilt purely from `chosen`, matching the main pass exactly. They used to be SEEDED
    # with the chosen look's items (R5 Pass C §22d) so the two halves of one cap agreed; now that
    # the look seeds neither half, an empty start is what keeps them agreeing.
    per_cat: dict[str, int] = {}
    per_garment: dict[str, int] = {}
    for it in chosen:
        cat = it.get("category")
        if cat:
            per_cat[cat] = per_cat.get(cat, 0) + 1
        gkey = it.get("garment")
        if gkey:
            per_garment[gkey] = per_garment.get(gkey, 0) + 1

    def _admit(it: dict[str, Any], *, enforce_brand: bool, tally: bool = False) -> bool:
        """Board 61 ruling 2 — THE SIX-DOOR INSTRUMENT. Every way a reserve can be refused is
        named, not just the garment cap.

        Board 57 instrumented ONE door, and the next two drops both asked questions this function
        could have answered for free: what refused Richard's widened chino (garment cap ruled out,
        cause never found), and which door admitted two near-identical belts. Tracing by elimination
        against an artifact that records only one of six outcomes is what that costs.

        Counted per POOL — `reserve_*` for an ordinary refill candidate, `widened_*` for one the
        need-widening bought — because "did the refill pool lose a slot" and "did the extra
        need-gen call buy anything" are different questions. `tally` is off for tier 3: a deferred
        item is not a reserve.

        NO BEHAVIOUR CHANGE. Every door returns exactly what it returned before, in the same order.
        The order matters and is preserved deliberately: the FIRST door that refuses is the one
        reported, so a candidate refused by two rules is attributed to the one that ran first
        rather than counted twice."""

        def _refuse(door: str) -> bool:
            if tally and refusals is not None:
                key = f"{'widened' if it.get('_widened') else 'reserve'}_{door}"
                refusals[key] = refusals.get(key, 0) + 1
            return False

        ident = _identity(it)
        # Two distinguishable facts, and CD's "identity/no-repeat" door is really both: already in
        # this drop's feed, versus shown in a PRIOR drop. Same rejection, different diagnosis —
        # one says the pool is duplicating itself, the other says the window is eating it.
        if ident in chosen_ids:
            return _refuse("already_taken")
        if ident in exclude:
            return _refuse("no_repeat")
        if dedup and ident in in_looks:
            return _refuse("in_looks")
        # R6 C2 — same three tests on the variant key. An entry that cannot be keyed (no title or
        # no source) skips these rather than matching on a shared empty key.
        vk = _variant_identity(it)
        if vk[0] and vk[1]:
            if vk in _chosen_variants or vk in _exclude_variants:
                return _refuse("variant_dupe")
            if dedup and vk in _in_look_variants:
                return _refuse("variant_in_looks")
        cat = it.get("category")
        if cat and max_per_category and per_cat.get(cat, 0) >= max_per_category:
            return _refuse("category_cap")
        gkey = it.get("garment")
        if gkey and max_per_garment and per_garment.get(gkey, 0) >= max_per_garment:
            # The original door (board 57). Its key name is unchanged — `reserve_garment_cap` /
            # `widened_garment_cap` — so the counter CD has already read on two drops keeps meaning
            # exactly what it meant.
            return _refuse("garment_cap")
        if role_composition and _role_slot(it) == "bottom" and _per_slot.get("bottom", 0) >= 1:
            return _refuse("bottom_slot_taken")
        brand = (it.get("brand") or "").strip().lower()
        if enforce_brand and brand and max_per_brand and per_brand.get(brand, 0) >= max_per_brand:
            # THE LEADING SUSPECT for Richard's chino (board 60): four brands sat at the cap when
            # it was judged, and this door counted nothing. Now it does, so the next drop settles
            # that by reading rather than by tracing.
            return _refuse("brand_cap")
        return True

    def _take(it: dict[str, Any]) -> None:
        chosen.append(it)
        chosen_ids.add(_identity(it))
        vk = _variant_identity(it)
        if vk[0] and vk[1]:
            _chosen_variants.add(vk)
        cat = it.get("category")
        if cat:
            per_cat[cat] = per_cat.get(cat, 0) + 1
        gkey = it.get("garment")
        if gkey:
            per_garment[gkey] = per_garment.get(gkey, 0) + 1
        slot = _role_slot(it)
        if slot:
            _per_slot[slot] = _per_slot.get(slot, 0) + 1
        brand = (it.get("brand") or "").strip().lower()
        if brand:
            per_brand[brand] = per_brand.get(brand, 0) + 1

    covered = {it.get("need") for it in chosen}
    pool = list(reserves or [])
    tier1 = [r for r in pool if r.get("need") not in covered]  # the lost need's own runner-up
    tier2 = [r for r in pool if r.get("need") in covered]

    took = {"reserve": 0, "deferred": 0}
    for tier in (tier1, tier2):
        for it in sorted(tier, key=_reserve_rank):
            if len(chosen) >= standalone_count:
                break
            if _admit(it, enforce_brand=True, tally=True):
                _take(it)
                took["reserve"] += 1
    for it in sorted(deferred, key=_reserve_rank):  # tier 3
        if len(chosen) >= standalone_count:
            break
        # `enforce_brand=True` — the Pass E change. See the docstring: this used to be False.
        if _admit(it, enforce_brand=True):
            _take(it)
            took["deferred"] += 1
    return {k: v for k, v in took.items() if v}


def _garment_key(entry: dict[str, Any]) -> str:
    """The garment-family key for ANY feed entry — a standalone item or a look's role dict.

    THE ONE READER, and it exists because having two was the bug (board 51). `_item_entry` STAMPS
    `garment` on the standalone side; look items are role dicts and never carry it. The cap already
    knew that and derived the key from the title for look items, under a comment warning against
    "two [keys] that agree by coincidence" — and then `_saturated_garments` was written reading the
    raw field, so the chooser's view of what was saturated silently excluded every look item. Each
    site was individually reasonable; nothing made them agree.

    So agreement is structural now: both sides call this, and a third reader gets it for free. Read
    the stamp if the entry has one, derive it the same way the stamp was derived if it does not.
    Empty means genuinely unkeyable (no garment noun, no category fallback), which is never capped —
    the standalone stamp already encodes that decision and this must not second-guess it."""
    if stamped := str(entry.get("garment") or "").strip():
        return stamped
    return canonical_garment(entry.get("title") or "") or ""


def _saturated_garments(blend: dict[str, Any], max_per_garment: int) -> set[str]:
    """Garment keys already at the cap across the STANDALONE mix. Looks are NOT counted.

    They used to be, and the reason was sound while it held: the cap counted them (R5 Pass C §22d),
    so a garment the look had placed was at the cap for standalone purposes and a widened need in
    it would be refused on arrival. The look no longer seeds the cap, so counting looks here would
    steer widening away from categories that are not blocked — spending the pass on a second-choice
    category while the obvious one sits free."""
    if not max_per_garment:
        return set()
    counts: dict[str, int] = {}
    for entry in blend.get("feed") or []:
        items = entry.get("items", []) if entry.get("type") == LOOK_ENTRY else [entry]
        for it in items:
            # Through `_garment_key`, NOT `it.get("garment")` (board 51). The raw field is stamped
            # on the standalone side only, so reading it here walked every look item and extracted
            # nothing from them — the loop was right and the key was wrong. Measured consequence:
            # Richard's saturated set read [belt, cat:sneakers, cat:tees, jeans, pant, tee], all
            # standalone, while BOTH his looks carried knitwear. The chooser then asked for the one
            # category the feed was already double-covered in and the cap correctly refused it.
            if key := _garment_key(it):
                counts[key] = counts.get(key, 0) + 1
    return {g for g, n in counts.items() if n >= max_per_garment}


# Per-build switch for the empty-need re-run, scoped to the running task's context (asyncio copies it
# into `to_thread`), so a caller can turn it off for one build without threading a parameter through the
# Mart. The first-drop route does: first drops already come back full, and a user is watching the loader.
EMPTY_NEED_RETRY_ENABLED: ContextVar[bool] = ContextVar("EMPTY_NEED_RETRY_ENABLED", default=True)


def _empty_need_retry_delay() -> float:
    import utils.config as _cfg

    if not EMPTY_NEED_RETRY_ENABLED.get():
        return 0.0
    return float(getattr(_cfg, "EURA_MART_EMPTY_NEED_RETRY_DELAY_S", 0.0) or 0.0)


def _widen_categories(blend: dict[str, Any], needs: list[Any], k: int) -> list[str]:
    """`k` need categories to ask for, chosen so what comes back can actually be admitted.

    Excluded: categories this drop already used (asking again returns the garment the cap just
    refused — the R2 Pass A trap one level up) and the two categories the router cannot serve
    well. Ordered by _CATEGORY_TERMS so the choice is deterministic and a re-run of the same drop
    asks for the same things.

    This is the simplest rule that satisfies the constraint, and it is deliberately NOT taste-aware:
    the widened need still goes through the normal generator, brand gate and caps, so taste is
    applied downstream where it already lives. If widening ever needs to be smarter, this function
    is the seam — not the prompt."""
    from services.mart.harness.need_generator import _CATEGORY_TERMS

    used = {str(getattr(n, "category", "") or "").strip().lower() for n in needs or []}
    used |= {str(it.get("category") or "").strip().lower() for it in blend.get("items") or []}
    # THE LOOK HALF NO LONGER COUNTS, reversing board 57 (Marcus, option A) for the same reason
    # `_saturated_garments` stops counting it. Board 57 unioned the looks' categories in because the
    # cap counted them, so a category the looks had placed would be refused on arrival — Richard's
    # two looks both carried knitwear, the chooser asked for knitwear, `candidates 1, admitted 0`.
    #
    # With the look seeding neither the category nor the garment cap, that refusal cannot happen,
    # and keeping the union would cost the opposite mistake: widening would skip a genuinely free
    # category because a look happened to carry it, and spend the pass on a worse one.
    #
    # This also retires the board 56 -> 57 vocabulary mismatch (chooser walks `_CATEGORY_TERMS`,
    # look roles are validated against `brand_graph_schema.CANONICAL_CATEGORIES`) — the two lists
    # no longer have to be compared at all on this path.
    # `accessories` is unmapped by design and watches/jewelry have no Catalog taxonomy — a widened
    # need in any of them cannot reach tier 1 or 2, so it is the least likely to fill the slot.
    unservable = {"accessories", "watches", "jewelry"}
    # Board 90 — THE HAZARD THE `dresses` CATEGORY INTRODUCES, guarded at the point that introduces
    # it. This chooser is mechanical: it walks `_CATEGORY_TERMS` and takes the first free category
    # with no idea who the feed is for. Before `dresses` and `skirts` existed every category was
    # gender-neutral, so that was safe. It is not safe now — a men's drop short by one could widen
    # into a dress, and the title backstop would not reliably catch it, because a dress whose title
    # carries no gender word is the exact hole `_WRONG_GENDER` is pinned as having.
    #
    # Reads the RESOLVED gender off the needs the generator already produced, so it agrees with the
    # Catalog filter and the brand gate rather than re-deriving a third answer. Absent gender (a
    # frozen arm, a direct caller) means no restriction, which is today's behaviour.
    gender = next(
        (
            str((getattr(n, "user_context", None) or {}).get("gender") or "").strip().lower()
            for n in needs or []
            if (getattr(n, "user_context", None) or {}).get("gender")
        ),
        "",
    )
    if gender == "men":
        unservable |= _WOMENS_ONLY_CATEGORIES
    # The drop admits ONE bottom (#733's role composition). Once a bottom is in, a widened jeans /
    # trousers / chinos / shorts need can only be refused `bottom_slot_taken` — prod drops 2026-09-15:
    # 4 of the 6 short drops spent their widening pass on exactly that.
    blocked = set(_BOTTOM_CATEGORIES) if any(_role_slot(it) == "bottom" for it in blend.get("items") or []) else set()
    # And a category whose category-keyed garment family is already full is refused `garment_cap`.
    blocked |= {g[len("cat:") :] for g in _saturated_garments(blend, 1) if g.startswith("cat:")}
    return [c for c in _CATEGORY_TERMS if c not in used and c not in unservable and c not in blocked][:k]


def assemble_blend(
    look_entries: list[dict[str, Any]],
    item_entries: list[dict[str, Any]],
    *,
    looks_count: int = BLEND_LOOKS_DEFAULT,
    standalone_count: int = BLEND_STANDALONE_DEFAULT,
    dedup: bool = True,
    tag_scores: dict[str, float] | None = None,
    cold_tags: list[str] | None = None,
    max_per_brand: int | None = None,
    exclude: set[tuple[str, str]] | None = None,
    exclude_variants: set[tuple[str, str]] | None = None,
    reserves: list[dict[str, Any]] | None = None,
    max_per_category: int = 2,
    backfill: bool = False,
    max_per_garment: int = 0,
    role_composition: bool | None = None,
) -> dict[str, Any]:
    """Blend already-transformed look containers + standalone items to the configured
    ratio. Looks LEAD, then loose pieces (best score first) — the stylist order from CD #189.

    R3 Pass F (item 5): looks ROTATE on taste, and taste is now a MAGNITUDE. `tag_scores` is the
    continuous ledger (`Mart.mart_scores()["tag"]`, decayed at read time) and `cold_tags` is the
    user's `resolved_taste_tags` — the cold-start channel, which matters because on a first drop
    the ledger is empty by construction. Both are matched against the look's OWN `taste_tags`, in
    the brand graph's vocabulary. This replaces the `toward`/`away` free-text lists, which could
    not tell a -3 from a -10 (the legacy buckets store presence, not weight) and which matched a
    look's PALETTE, so 'less navy' sank two whole looks.
    CD #207 P2-A: cap the standalone mix at `max_per_brand` per brand (default 2) so one
    saved brand can't FLOOD the feed (affinity is a nudge, not a floodgate). `dedup` drops a
    standalone item already inside a selected look.

    `exclude` (CD #212, the simulator's no-repeat weekly drops): standalone items whose
    identity is in this set were shown in a PRIOR drop — skip them so each drop is NEW (the
    saved collection persists separately). Looks aren't excluded here (they rotate on taste).

    CD Pass C (P6): with `backfill=True`, a slot the main pass loses is REFILLED from
    `reserves` (each need's already-fetched runner-up products, free of extra SerpAPI cost)
    before falling back to re-admitting a brand-capped item — so `max_per_brand` becomes a
    strong preference that yields rather than let the feed ship short. `max_per_category`
    bounds the backfill only; the main pass never capped by category (build_feed does that).

    R2 Pass A (`max_per_garment`, 0 = off): cap the standalone mix by product-derived garment
    FAMILY, so a feed never ships two merino crew sweaters from two brands, or two chinos from
    one. Neither existing cap catches that — `max_per_brand=2` literally permits two J.Crew
    chinos, and `category` is the coarse NEED label, so a `chinos` need and a `trousers` need
    never collide even when both return chinos. Standalone-only: items inside a chosen look are
    NOT counted, because a look is a styled outfit, not a wasted slot. Unlike the brand cap this
    one is never relaxed — a garment-capped item is DROPPED, not held in `deferred` for tier 3.

    R6 C2 (`exclude_variants`, default empty = no behaviour change): the VARIANT twin of `exclude`,
    keyed on `(stem, merchant)` so a rejected product does not return one drop later in another
    colourway. It ALSO governs same-drop dedup — the Patagonia Long/Short inseam pair is the same
    defect inside a single feed — which is why the chosen set below tracks both keys. Deliberately
    NOT fed the neutral no-repeat window: see `variant_key`'s module docstring.

    Defaults keep every existing caller byte-identical: no reserves, no backfill, no garment cap.
    Pure + deterministic; the orchestrator and the simulator both call it."""
    import utils.config as _cfg

    # B7 — `max_per_brand` is 2, and 2 of 8 standalone slots is a LICENSED 25% share for one
    # brand. MEASURED over six live drops 2026-08-27: Taylor Stitch held 16.7% of standalone cards
    # in ALL THREE arms — production, tier2-off, and every diversity flag on — identical to three
    # significant figures. The widening levers added brands at the TAIL and did not move the head
    # at all, and head concentration is the complaint this workstream started from.
    #
    # SCOPED HONESTLY: this reaches the standalone mix and nothing else. Look items never pass
    # through `_admit` — :855-859 records that what crosses the look/standalone boundary is dedup
    # and only dedup — so a third of a blended drop is untouched and the looks half still has no
    # brand cap of any kind. Stated because a top-brand share computed over ALL cards would credit
    # this lever for a population it cannot move.
    #
    # `None` means "ask the flag", so every existing caller that passes an explicit value keeps it.
    if max_per_brand is None:
        max_per_brand = 1 if getattr(_cfg, "EURA_MART_MAX_PER_BRAND_ONE", False) else 2
    # DEFAULT ON, no flag (CD, board id 15): competing bottoms went to 0.0% in three
    # consecutive rounds with no downside, so this is a correction rather than a feature and it
    # does not need an off switch. `None` still means "use the default", so a caller passing an
    # explicit False — which the frozen A/B arms and several tests do — keeps the old semantics.
    if role_composition is None:
        role_composition = True
    exclude = exclude or set()
    exclude_variants = exclude_variants or set()
    # R3 Pass F (item 5): the taste term was computed inside the sort key and DISCARDED, so the one
    # quantity that decides which look leads was unreadable off the report. Compute it once, keep
    # it, sort on it.
    scores = {str(k).strip().lower(): float(v) for k, v in (tag_scores or {}).items()}
    cold = {str(t).strip().lower() for t in (cold_tags or []) if str(t).strip()}
    # SCORED PER ENTRY, CARRIED POSITIONALLY. Deliberately not a {look_id: score} dict used as the
    # sort's lookup: two entries sharing a look_id — or two carrying none — collapse to one key, and
    # then BOTH sort on whichever was computed last. Measured on this branch before the fix: an
    # eliminated look at -10 read as 0.0 and led the feed. Reachable from `blended_feed(look_ids=…)`
    # with a repeated id, from a hand-edited set file (look_id uniqueness is not enforced anywhere),
    # and from any caller building entries without one. A silent zero in the one mechanism this pass
    # exists to make trustworthy is exactly the class of defect it was opened to remove.
    # THE COMPLETENESS GATE — a look whose REQUIRED roles did not all resolve does not ship.
    #
    # This replaces the spare candidate. Production used to resolve `looks_count + 1` and rank on
    # `set_coherence`, a post-resolution grade, so a badly-resolved look could lose its slot to the
    # runner-up. Selection is a pre-resolution ranking now and resolves exactly what it ships, so
    # ordering can no longer protect anything: with two candidates for two slots, both ship
    # whatever came back. `_look_taste_score`'s `min(taste, 0.0)` clamp for `complete is False` is
    # a SINK, and a sink needs somewhere to sink to.
    #
    # So the check is explicit, deterministic, and reads the field the resolver already computes
    # (`looks_resolver`: `complete = len(required_covered) == len(required)`). No grade, no model
    # call. A look with a missing required piece is not an outfit, and an incomplete outfit is
    # worse than one less card — the same M1 ship-short reasoning `_serve_nothing` applies one
    # level up. `complete` absent (a direct caller building entries by hand) is NOT treated as
    # incomplete: only an explicit False withholds, so every existing caller is unchanged.
    _withheld_incomplete = sum(1 for le in look_entries if le.get("complete") is False)
    look_entries = [le for le in look_entries if le.get("complete") is not False]
    scored = [(le, round(_look_taste_score(le, scores, cold), 4)) for le in look_entries]
    # ONE SUMMED KEY, not a lexicographic tuple. Taste and quality are now commensurable — a -3
    # tilts and can lose to a much better-resolved look, a -10 sinks regardless. The old tuple made
    # any taste hit, at any magnitude, beat every quality difference.
    #
    # The sort REORDERS and never filters, and `[:looks_count]` is a ceiling, so a sunk look still
    # ships when it is the only candidate — G9 ("tags demote, never drop") and R1 hold structurally
    # here rather than by convention. `_serve_nothing` below is the one exception, and it is gated.
    ranked = sorted(scored, key=lambda p: (-(_look_coherence(p[0]) + p[1]), _look_rank_tiebreak(p[0])))[
        : max(0, looks_count)
    ]
    looks = [le for le, _ in ranked]
    # R4 Pass B (B5): the profile has a resolved lane when the COLD channel produced tags — the
    # declared onboarding aesthetic plus the profile taste, which is exactly what CD's ruling says to
    # score against.
    #
    # NOT `cold or scores`, and a test caught the difference. The warm ledger says the user has
    # REACTED to something; it does not say we know their lane. A user whose only ledger entry is one
    # negative ("stop showing me streetwear") has no positive lane at all, so a positive floor is
    # unmeetable and empties the look slot — which broke the ratified mixed case where one acceptable
    # look still leads (`test_serve_nothing_honours_an_elimination_when_the_flag_is_on`). Reading the
    # cold channel alone keeps the floor tied to knowledge about the user rather than to the mere
    # existence of feedback.
    #
    # Derived here rather than taken as a flag so a direct caller cannot desynchronize the predicate
    # from the values it predicates on.
    _floor_fired = bool(looks) and _serve_nothing(ranked, has_lane=bool(cold))
    if _floor_fired:
        looks = []
    # The REPORT view. Lossy when two entries share a look_id, which is acceptable here and is not
    # acceptable above: a duplicate id makes one report row ambiguous, but it made the SORT wrong.
    buckets = {str(le.get("look_id") or ""): s for le, s in scored}

    # THE LOOK SEEDS DEDUP, NOT THE FAMILY CAPS. This REVERSES R5 Pass C §22d.
    #
    # §22d seeded `per_brand`, `per_garment` and `per_cat` with the chosen look's pieces, so a
    # garment family the look had used was closed to the standalone mix. It was written to stop a
    # measured duplicate (four arcs on disk: a Filson belt in the look and a belt in the grid; a
    # look trainer and a grid sneaker; ALD in both halves). Its own comment predicted the cost —
    # "THIS SHRINKS FEEDS" — and named a floor that had to be in place first. That floor was §22a,
    # a per-need re-query floor inside the engine. There has never been a feed-SIZE floor.
    #
    # What it actually cost, measured on the prod config (`max_per_garment=1`) with pool depth
    # swept 1 -> 30 products per query:
    #     with a look in the drop     3 of 7 items    short={brand_cap 1, garment_cap 3}
    #     with no look in the drop    7 of 7 items    short={}
    # Flat at 3 regardless of depth, and identical on a second drop with the whole first drop in the
    # no-repeat window — so this was never retrieval and never the window. A look carrying five
    # pieces closed four garment families and five brands, and NOTHING refilled the slots: a need's
    # reserves share its garment, so the backfill refused them at its own admit gate (12
    # `reserve_garment_cap` refusals against 3 lost slots, `backfilled={}` every run).
    #
    # One look card — a single tile in a horizontal strip BELOW the grid, not a grid card — cost
    # four grid cards. The product ruling is that these are two surfaces with two jobs: the grid is
    # the personalized surface the user shapes through feedback, the look strip is editorial and
    # only has to fit the user's aesthetic or sit adjacent to it. They must not compete for slots.
    #
    # What CROSSES the boundary is dedup and only dedup: `in_looks` (exact product) and
    # `in_look_variants` (colourway). Those catch the actual duplicate — the same jacket twice —
    # and cost no slots in measurement. What no longer crosses is the FAMILY cap: a look may carry
    # boots while the grid shows different boots. That is the accepted trade, and the fallback if it
    # reads badly is a demote rather than a drop.
    in_looks: set[tuple[str, str]] = set()
    chosen: list[dict[str, Any]] = []
    per_brand: dict[str, int] = {}
    per_garment: dict[str, int] = {}
    # R6 C2: the variant twin of `in_looks`. A standalone piece that is a COLOURWAY of something
    # already inside a chosen look is the same duplicate the exact-key dedup exists to stop.
    in_look_variants: set[tuple[str, str]] = set()
    for le in looks:
        for it in le.get("items", []) or []:
            in_looks.add(_identity(it))
            vk = _variant_identity(it)
            if vk[0] and vk[1]:
                in_look_variants.add(vk)
    deferred: list[dict[str, Any]] = []  # brand-capped — reconsidered in the backfill below
    skip_looks = skip_exclude = skip_garment = skip_slot = 0
    per_slot: dict[str, int] = {}
    # R6 C2: variant keys of what this drop has already taken — the same-drop half of the fix.
    chosen_variants: set[tuple[str, str]] = set()
    for it in sorted(item_entries, key=_item_rank):
        if len(chosen) >= max(0, standalone_count):
            break
        vk = _variant_identity(it)
        keyed = bool(vk[0] and vk[1])
        if dedup and (_identity(it) in in_looks or (keyed and vk in in_look_variants)):
            skip_looks += 1
            continue
        # CD #212 no-repeat: shown in a prior drop. R6 C2 adds the variant channel — a terminal
        # rejection covers the colourway, and a variant already taken THIS drop is a duplicate.
        if _identity(it) in exclude or (keyed and (vk in exclude_variants or vk in chosen_variants)):
            skip_exclude += 1
            continue
        brand = (it.get("brand") or "").strip().lower()
        if brand and max_per_brand and per_brand.get(brand, 0) >= max_per_brand:
            # CD #207 P2-A: brand already at its cap — skip to a different brand.
            # CD Pass C: HOLD it rather than lose it; the backfill below may re-admit it
            # as a last resort rather than let the feed ship short.
            deferred.append(it)
            continue
        gkey = it.get("garment")
        if gkey and max_per_garment and per_garment.get(gkey, 0) >= max_per_garment:
            # R2 Pass A: this garment family already filled its slot. DROP, don't defer —
            # `deferred` means "brand-capped, tier-3 relaxable", and the garment cap is never
            # relaxed. An empty `gkey` (no garment noun in the title) is never capped.
            skip_garment += 1
            continue
        # Gate 2c: one bottom per drop. DROP rather than defer, for the same reason the garment
        # cap does — a composition rule that the backfill can relax is not a composition rule.
        if role_composition and _role_slot(it) == "bottom" and per_slot.get("bottom", 0) >= 1:
            skip_slot += 1
            continue
        chosen.append(it)
        slot = _role_slot(it)
        if slot:
            per_slot[slot] = per_slot.get(slot, 0) + 1
        if keyed:
            chosen_variants.add(vk)
        if brand:
            per_brand[brand] = per_brand.get(brand, 0) + 1
        if gkey:
            per_garment[gkey] = per_garment.get(gkey, 0) + 1

    # Board 57 ruling 2: filled in place by `_backfill`, sparse — a refusal that did not happen is
    # not a reason, same contract as `short_reasons` below.
    reserve_refusals: dict[str, int] = {}
    backfilled = _backfill(
        chosen,
        per_brand,
        reserves=reserves,
        deferred=deferred,
        in_looks=in_looks,
        exclude=exclude,
        # R6 C2: the backfill admits from a DIFFERENT pool (reserves, then brand-capped deferrals),
        # so it needs both variant channels or a colourway the main pass just rejected walks back
        # in through the refill door.
        in_look_variants=in_look_variants,
        exclude_variants=exclude_variants,
        chosen_variants=chosen_variants,
        standalone_count=standalone_count,
        max_per_brand=max_per_brand,
        max_per_category=max_per_category,
        max_per_garment=max_per_garment,
        dedup=dedup,
        enabled=backfill,
        role_composition=role_composition,
        per_slot=per_slot,
        refusals=reserve_refusals,
    )

    # Gate 2c, second half — FOOTWEAR PRESENCE, which a cap cannot express.
    #
    # "At most one bottom" is a ceiling and a skip-rule enforces it. "Footwear present" is a
    # FLOOR, and no amount of skipping candidates produces one: 47.2% of drops in the live
    # baseline shipped with nothing on the feet, and the bottom cap did not move that number at
    # all because it was never the kind of rule that could. I shipped the cap and reported the
    # floor as unchanged; this is the missing half.
    #
    # A SWAP, NOT AN EXTRA SLOT. The drop size is a product decision (`MART_STANDALONE_COUNT`
    # is 8 so the two-up grid has no orphan row), so this trades a card rather than adding one.
    # It gives up the LOWEST-RANKED card that is not itself a bottom or footwear — a bottom is
    # already unique by the cap above and taking it would empty a slot the outfit needs.
    #
    # Only when a footwear candidate actually exists. A feed with no footwear in its whole pool
    # ships without footwear and says so in the telemetry, rather than the constraint inventing
    # one.
    if role_composition and not per_slot.get("footwear"):
        pool = [it for it in item_entries if it not in chosen and _role_slot(it) == "footwear"]
        giveable = [it for it in reversed(chosen) if _role_slot(it) is None]
        if pool and giveable:
            drop_it = giveable[0]
            take = pool[0]
            chosen[chosen.index(drop_it)] = take
            per_slot["footwear"] = 1
            skip_slot += 0  # accounted separately below, as a swap rather than a refusal
            footwear_swapped = True
        else:
            footwear_swapped = False
    else:
        footwear_swapped = False

    # Gate 2c telemetry. Reported whether the flag is on or off, because the pre-flag baseline
    # is the number the fix is judged against and it has to come off the same field.
    composition = {
        "bottoms": sum(1 for e in chosen if _role_slot(e) == "bottom"),
        "footwear": sum(1 for e in chosen if _role_slot(e) == "footwear"),
        "role_composition": bool(role_composition),
        "skipped_bottom_slot": skip_slot,
        "footwear_swapped": footwear_swapped,
    }

    feed = [*looks, *chosen]  # looks lead, then loose pieces (CD #189)
    target = max(0, looks_count) + max(0, standalone_count)
    short_reasons = {
        k: v
        for k, v in (
            ("brand_cap", len(deferred)),
            ("garment_cap", skip_garment),
            ("in_looks", skip_looks),
            ("exclude", skip_exclude),
            # Board 57 ruling 2. The refill pass's own garment-cap losses, which cost a slot exactly
            # as the main pass's do. `widened_garment_cap` is lifted OUT of here by
            # `build_blended_feed` and reported on the widening line instead, so one number never
            # prints under two names.
            *sorted(reserve_refusals.items()),
        )
        if v
    }
    return {
        "looks_count": looks_count,
        "standalone_count": standalone_count,
        "looks_included": len(looks),
        "standalone_included": len(chosen),
        "ratio": f"{len(looks)}:{len(chosen)}",
        "size": len(feed),
        "target_size": target,
        # `thin` IS ABOUT THE GRID. It used to be `len(feed) < target` over the summed blend, which
        # made a withheld look strip — now a deliberate, correct outcome when nothing fits the
        # user's aesthetic — indistinguishable from a grid that failed to fill. Two independent
        # halves cannot share one coverage signal, and the grid is the half a shortfall is a defect
        # in. `looks_short` carries the other half separately, so neither can mask the other.
        "thin": len(chosen) < max(0, standalone_count),
        # Gate 2c. Always present, flag on or off: the pre-flag baseline (72.9% of drops with
        # competing bottoms, 38.5% with no footwear) has to be readable off the same field the
        # post-flag number comes from, or the comparison is between two different measurements.
        "composition": composition,
        "looks_short": max(0, looks_count) - len(looks),
        # WHY the look half came up short, because the count alone cannot say. Three causes reach
        # this number and they mean different things: the taste FLOOR withholding the strip is the
        # mechanism working, a look resolving INCOMPLETE is a retrieval problem, and an empty
        # candidate POOL is a data problem (no authored look for this gender/taste). Sparse, same
        # contract as `short_reasons` — a cause that did not happen is not a cause.
        **(
            {
                "looks_short_reasons": (
                    {"floor": max(0, looks_count)}
                    if _floor_fired
                    else {
                        k: v
                        for k, v in (
                            ("incomplete", _withheld_incomplete),
                            (
                                "pool_empty",
                                max(0, max(0, looks_count) - len(look_entries) - _withheld_incomplete),
                            ),
                        )
                        if v
                    }
                )
            }
            if (max(0, looks_count) - len(looks)) > 0
            else {}
        ),
        "short_reasons": short_reasons,  # CD Pass C: which stage cost the standalone mix a slot
        "backfilled": backfilled,  # CD Pass C: slots recovered ({} when backfill is off)
        # R3 Pass F (item 1): the taste bucket per CANDIDATE look (not just the chosen ones) — the
        # losers are the half of the decision the report never showed.
        "look_buckets": buckets,
        "feed": feed,
        "looks": looks,
        "items": chosen,
    }


# ---------------------------------------------------------------------------
# Orchestrate — resolve looks (origin 3) + build standalone (origin 2) + blend
# ---------------------------------------------------------------------------


async def build_blended_feed(
    profile: dict[str, Any],
    looks: list[Any] | None = None,
    *,
    looks_count: int = BLEND_LOOKS_DEFAULT,
    standalone_count: int = BLEND_STANDALONE_DEFAULT,
    budget_tier: str = "accessible",
    config: str | Any = "brand_gate_filtered_sourced",  # CD #207 P0-A: standalone feed sources graph-first
    look_config: str | Any | None = None,
    # DEFAULT OFF since the look/grid decoupling. `grade_look_set` costs one LLM call per candidate
    # look per drop, and it graded the LEAST personalized surface in the feed. Its `set_coherence`
    # was load-bearing for ORDERING, and ordering is no longer where look quality is decided:
    # selection ranks on aesthetic fit before resolution, and the `complete` gate below withholds a
    # look whose roles did not resolve. `_look_coherence` already falls back to `set_score` (mean
    # role engine score), so ordering still works and costs nothing. The parameter stays so the
    # harness reports can still ask for a grade.
    grade_looks: bool = False,
    with_taste: bool = True,
    dedup: bool = True,
    # Board 42. Same opt-in shape as assemble_blend's `backfill`: production widens, and a
    # direct caller keeps the ship-short semantics its tests pin.
    widen: bool = True,
    resolve_links: bool = True,
    exclude: set[tuple[str, str]] | None = None,  # CD #212/#229 no-repeat window: exact ids to keep out
    # R6 C2: the TERMINAL-only variant twin of `exclude` — a rejected product's other colourways.
    # Never carries the neutral window (`variant_key` docstring says why).
    exclude_variants: set[tuple[str, str]] | None = None,
    soft_demote_brands: set[str] | None = None,  # CD #229 D4: prior drop's brands, soft-demoted in rotation
    # R3 Pass C (C5): (brand, garment) families a dislike implies — sunk in rotation, never excluded.
    demote_keys: set[tuple[str, str]] | None = None,
    # `terminal_exclude` (R5 Pass D 31a) was REMOVED, not defaulted to None. It existed for exactly
    # one purpose — carrying the gesture-rejected subset of `exclude` to the LOOK half, which must
    # never see the neutral N-week window (CD #229 D2) — and the look half no longer takes per-card
    # channels at all. Keeping it as an accepted-and-ignored parameter would be the silent no-op its
    # own wiring test was written to catch.
    # injectable seams (offline tests / A-B) ----------------------------------
    search_fn: Any = None,
    need_completer: Any = None,
    grade_completer: Any = None,
    judge_fn: Any = None,
    link_resolver: Any = None,
    use_vision: bool = True,
    vision_fn: Any = None,
    # CD Pass D (D0): per-candidate diagnostics into `standalone_diag.per_need`. OFF by default
    # because this blend is persisted to `users.mart_state` — see build_feed's `diagnostics` note.
    diagnostics: bool = False,
    # R4 Pass B (Issue 2): pin the drop's need CATEGORIES to the prior drop's, so a typed signal
    # re-plans each slot's query rather than re-planning which slots exist. Empty tuple (every
    # caller but a nudge regen) leaves the generation prompt byte-identical.
    hold_categories: tuple[str, ...] = (),
) -> dict[str, Any]:
    """One blended feed end to end for a simulated user.

    ORIGIN 3 — each `Look` in `looks` is resolved IN PARALLEL through the resolver
    (`look_config`, default the resolver ship engine) at the persona's `budget_tier`,
    optionally graded, and kept WHOLE as a container entry. `looks` are the CANDIDATES
    to consider (the registry / caller selects which fit the persona); the ratio trims
    to `looks_count`. Empty/absent `looks` -> a standalone-only blend (honest for v1 —
    looks land on disk via the open review PR, so on `main` the file reads as []).

    ORIGIN 2 — need_generator -> build_feed produces the standalone gap/affinity/
    enhancement pieces (`config`, the standalone ship engine), capped at
    `standalone_count`. (ORIGIN 1, explicit user-stated needs, is Marcus's lane and is
    NOT wired here yet; it joins as more item entries when that read exists.)

    `with_taste` controls the taste-judge across BOTH sides (and gates the look judge);
    set False + inject `search_fn`/`need_completer` for a fully offline run. Selection
    and scoring are unchanged from the underlying resolver/feed, so this never moves the
    frozen measurement."""
    from services.mart.harness.engine import resolve_config
    from services.mart.harness.feed import build_feed
    from services.mart.harness.looks_resolver import SHIP_CONFIG
    from services.mart.harness.looks_resolver import resolve_look as _resolve_look
    from services.mart.harness.need_generator import generate_needs

    # Inline profiles carry a plain `taste` key instead of `taste_identity` (same gap fixed in
    # need_generator + the report renderer, R2 Pass E). Without this fallback the look-selection
    # taste string is empty for inline profiles, so select_looks_for_taste falls back to ALL looks
    # and a techwear user leads with an Old-Money Weekend look.
    taste_identity = profile.get("taste_identity") or profile.get("taste") or ""
    gender = profile.get("gender", "men")
    look_cfg = look_config or SHIP_CONFIG

    # CD Pass C (C1/C2): narrow the candidate look pool BEFORE resolving (so only survivors
    # pay the per-role SerpAPI cost). This is the convergence fix — production's build_mart
    # already taste-filters via select_looks_for_taste, but this harness/direct path passed the
    # full set, so a streetwear user led with an old-money look. Two filters, different fall-back
    # semantics on purpose:
    #   - taste: falls back to ALL looks on no match (a taste-adjacent look beats no look);
    #   - gender: NO fall-back (a wrong-gender look is worse than no look) -> [] means the blend
    #     runs standalone-only (looks_count effectively 0).
    # looks_count stays a CEILING: if the taste filter leaves 1 candidate, the feed carries 1 look.
    look_trace: dict[str, Any] = {}
    if looks:
        from services.mart.harness.looks import filter_looks_by_gender
        from services.mart.mart_factory import select_looks_for_taste

        # R3 Pass F (item 4, defect N5): GENDER FIRST, then taste. The order used to be reversed,
        # which is inert on today's four all-mens looks and wrong the moment the pool is mixed:
        # the candidate cap would consume looks of the wrong gender before the gender filter saw
        # them, and the taste filter's fallback would fall back to EVERYONE's looks rather than to
        # this user's. Ava is unchanged — the gender filter empties her pool and the `if not looks`
        # guard in `select_looks_for_taste` returns [] either way.
        looks = filter_looks_by_gender(looks, gender)
        # R3 Pass F (item 1): this is now the SINGLE narrowing point — `build_mart` hands over the
        # whole set — so `look_trace` describes the real pool rather than an already-narrowed one.
        # Allocated per build, never on the Mart: a Mart lives across a whole arc, so a trace it
        # owned would render week 0's numbers on week 7's report.
        # R5 Pass D (30a): the live tag ledger reaches SELECTION, not just the ranker below. Read
        # off the profile here rather than from the `scores` local further down — that local is
        # computed after the looks have already been resolved, and a selector that reads its input
        # from a variable defined 120 lines later is a refactor away from silently reading {}.
        # `limit=looks_count` — RESOLVE EXACTLY WHAT SHIPS. Production used to select
        # MART_LOOK_CANDIDATES (3), fully resolve all three (a per-role SerpAPI sweep plus a judge
        # call per role, ~5-15 searches each) and then trim to 2 at the blend. The spare existed
        # because ranking read `set_coherence`, a POST-resolution quality score, so the third
        # candidate was insurance against one resolving badly.
        #
        # Selection is now a pure pre-resolution ranking on aesthetic fit, so the spare buys
        # nothing that ordering does not already decide — a third of the look half's retrieval cost
        # for a candidate that was going to lose. Resolution quality is still guarded, downstream
        # and deterministically: an incomplete look does not ship (see the `complete` gate at the
        # blend). Tied to `looks_count` rather than a constant so the property is structural.
        looks = select_looks_for_taste(
            looks,
            taste_identity,
            limit=max(0, looks_count),
            tags=profile.get("resolved_taste_tags"),
            trace=look_trace,
            tag_scores=(profile.get("mart_scores") or {}).get("tag"),
        )

    # --- origin 3: resolve (+ grade) the candidate looks, concurrently --------
    async def _resolve_one(look: Any) -> dict[str, Any]:
        resolved = await _resolve_look(
            look,
            taste_identity=taste_identity,
            tier=budget_tier,
            gender=gender,
            config=look_cfg,
            search_fn=search_fn,
            with_taste=with_taste,
            judge_fn=judge_fn,
            resolve_links=resolve_links,
            link_resolver=link_resolver,
            use_vision=use_vision,
            vision_fn=vision_fn,
            # CD #207 P0-C for looks: the same reaction signals that rotate WHICH looks appear
            # (assemble_blend's taste sort below) now also shape each look's PIECES — a rejected
            # brand is dropped from the role candidates instead of surviving into the set.
            mart_signals=profile.get("mart_signals") or {},
            # R3 Pass F (item 7, defect N1): and so does the CONTINUOUS ledger. Without this a
            # look resolved its roles with empty brand/tag scores, so an eliminated brand could
            # still ship as a look piece while the standalone half of the same drop dropped it.
            mart_scores=profile.get("mart_scores") or {},
            # R5 Pass F (4b) — the stated ceiling reaches the look half, same door.
            budget_ceilings=profile.get("budget_ceilings") or {},
            # THE PER-CARD CHANNELS STOP HERE. `exclude` (R5 Pass D 31a, terminal excludes),
            # `exclude_variants` (R6 C2, their colourway twin) and `demote_keys` were threaded into
            # the look half so it would honour the same gestures the grid does. Under the split
            # those are GRID feedback: a thumbs-down is a judgment about a product card, and the
            # look strip is editorial — it only has to fit the user's aesthetic or sit adjacent to
            # it. A piece can also read differently inside a styled outfit than it does alone.
            #
            # What is KEPT above is every HARD signal: `mart_signals` carries stated rejections
            # (`drop` / `drop_exact` -> the rejection block in `engine._apply_taste_sourcing`),
            # `mart_scores` carries the brand elimination band, and `budget_ceilings` carries the
            # stated price ceiling. Those are identity-level statements about the user and they
            # apply everywhere; a per-card tap is not.
            #
            # ACCEPTED CONSEQUENCE, stated so it is a decision rather than an oversight: a product
            # the user thumbed down on a previous drop is no longer barred from a look's roles. If
            # that reads wrong in practice, the narrow restore is `exclude=` fed from
            # `Mart._terminal_excludes()` — that method is still live for the standalone half — and
            # it does not require the variant or demote channels back with it.
        )
        grade = None
        if grade_looks:
            from services.mart.harness.looks_grader import grade_look_set

            grade = await grade_look_set(resolved, completer=grade_completer, with_judge=with_taste)
        return look_to_feed_entry(resolved, grade)

    look_entries = list(await asyncio.gather(*[_resolve_one(lk) for lk in looks])) if looks else []

    # =========================================================================
    # ORIGIN 1 — explicit user-stated NEEDS — NOT WIRED (Marcus's lane).
    # =========================================================================
    # THE GOAL (founder #182): a need the user actually told Eura ("I need a winter
    # coat", "looking for wedding shoes") should LEAD the feed. Those needs live in a
    # `user_needs` lifecycle table Marcus owns (board #188: status open|fulfilled|
    # expired, captured at session-end distillation). The mart only CONSUMES that
    # read — it does NOT extract needs (that's the coaching/memory lane).
    #
    # WHEN MARCUS'S READ LANDS, wire it HERE: read the user's OPEN needs, turn each
    # into a ProductSpec (origin="explicit"), resolve them through the SAME path as
    # the generated needs below, and let them LEAD the standalone mix (prepend to
    # `item_entries`). That closes the loop the founder is after: view_feed at the
    # END of a session -> the next feed reflects what the user just said they need,
    # so the feed gets visibly better each interaction, and fulfilled/expired needs
    # drop out on their own. Until then the standalone side is gap/affinity/
    # enhancement only (origin 2). See board #186/#187 for the trace + the table shape.
    # =========================================================================

    # --- origin 2: gap/affinity/enhancement standalone pieces -----------------
    knowledge_rules = resolve_config(config).knowledge_rules
    # R3 Pass G: how each `toward` term resolved. Allocated PER BUILD for the same reason `look_trace`
    # is (F9) — a Mart lives across a whole arc, so a trace it owned would render week 0's resolution
    # on week 7's report.
    needgen_trace: dict[str, Any] = {}
    needs = await generate_needs(
        profile,
        completer=need_completer,
        n=max(standalone_count, 7),
        knowledge_rules=knowledge_rules,
        trace=needgen_trace,
        hold_categories=hold_categories,
    )
    standalone = await build_feed(
        needs,
        config,
        search_fn=search_fn,
        with_taste=with_taste,
        judge_fn=judge_fn,
        max_size=standalone_count,
        resolve_links=resolve_links,
        link_resolver=link_resolver,
        # CD #229 L1 rotation: rotate each need's PRODUCT at the source (skip windowed/terminal
        # ids, soft-demote the prior drop's brands) so a need keeps its slot with a fresh product
        # instead of the blend dropping it to an empty slot. assemble_blend's `exclude` stays as a
        # final guard below.
        exclude=exclude,
        # R6 C2: and the variant twin, so the rotation picks a genuinely different product rather
        # than a colourway the blend would then reject — which would cost the need its slot.
        exclude_variants=exclude_variants,
        soft_demote_brands=soft_demote_brands,
        demote_keys=demote_keys,
        # CD Pass C (P6): carry each need's next-best products so the blend can refill a slot
        # the brand cap would otherwise delete. Free — no extra SerpAPI calls.
        reserve_per_need=_RESERVE_PER_NEED,
        diagnostics=diagnostics,
        # Real-engine builds only (no injected search_fn): the feed, the daily cron. See build_feed.
        empty_need_retry_delay_s=(_empty_need_retry_delay() if search_fn is None else 0.0),
    )
    # R5 Pass A (Problem 15, second half). A product with NO USABLE NAME is dropped, not served.
    # `8438` and `8533` (schott n.y.c.) shipped as cards whose entire title was a bare SKU — a card
    # reading 8438 has no product identity at all, which is worse than a missing card.
    #
    # HERE, and not in the renderer: `_display_title` is display-only by construction and its
    # everything-peeled fallback deliberately returns the raw title rather than nothing. Dropping is
    # a decision about what the feed CONTAINS, so it belongs where products become feed entries —
    # before `assemble_blend`, which means an unnamed product is never a candidate. That is upstream
    # of the ranker and the resolver and touches neither.
    #
    # RESERVES ARE FILTERED BY THE SAME RULE, which is what makes this cost a slot only when the
    # pool is genuinely exhausted: `assemble_blend` already backfills from reserves for brand-cap
    # displacements, so the dropped card refills through the existing door at no extra SerpAPI cost.
    item_entries, unnamed_dropped = _drop_unnamed([_item_entry(x) for x in standalone.get("feed", [])])
    reserve_entries, _ = _drop_unnamed([_item_entry(x) for x in standalone.get("reserves", [])])
    # R3 Pass C (C1): how many of this drop's standalone items carry NO garment key. An empty key
    # silently bypasses `max_per_garment` entirely, which is how a feed ships two sneakers from one
    # drop — measured at 27.9% of 215 drops on disk carrying at least one, and 8.4% carrying two or
    # more (the only population where the cap can actually be defeated). `_item_entry` has logged
    # these at debug all along; nothing read the log, so the bypass was invisible on the report.
    #
    # C2 splits the read: `garment_key_empty` is the RESIDUAL bypass (no garment noun AND no
    # category to fall back to), `garment_key_from_category` is how often the fallback carried the
    # cap. C2's gate is the first number falling, and it is only legible next to the second.
    garment_key_empty = sum(1 for e in item_entries if not e["garment"])
    garment_key_from_category = sum(1 for e in item_entries if str(e["garment"]).startswith("cat:"))

    # R3 Pass F (item 5): looks rotate on the CONTINUOUS ledger (`mart_scores`, set by
    # Mart.effective_profile) plus the cold-start tag overlap. Absent for a plain profile -> both
    # terms are 0.0 and ordering is pure quality, so a direct build_blended_feed call is unchanged.
    scores = profile.get("mart_scores") or {}
    # R4 Pass B (B4) — the COLD channel now takes the taste STRING resolved to graph tags, unioned
    # with any stored extraction. Stored tags alone were the shipped source and they are empty for
    # almost every profile that exists: one persona on an eleven-persona roster declares them, and in
    # production `services/closet/profile.py` did not project them at all until B1, so
    # `LOOK_COLD_WEIGHT` has been multiplying an empty set since it shipped. The candidate filter has
    # resolved the string through `_parse_taste` all along (`mart_factory._select` tier 1.5); reading
    # the same value here is what lets the RANKER separate two candidates the filter could only
    # order. Without it Richard's Rugged-Casual Fall survives selection at rank 2 and then wins wk0
    # on grader quality, which is the whole of Problem 2.
    #
    # Union, not fallback: a stored extraction and the anchor string are both real evidence about the
    # same user and neither supersedes the other. Deduped by `assemble_blend`'s own normalizer.
    from services.mart.harness.brand_gate import _parse_taste

    cold_tags = [*(profile.get("resolved_taste_tags") or []), *sorted(_parse_taste(taste_identity))]
    blend = assemble_blend(
        look_entries,
        item_entries,
        looks_count=looks_count,
        standalone_count=standalone_count,
        dedup=dedup,
        exclude=exclude,
        exclude_variants=exclude_variants,
        tag_scores=scores.get("tag"),
        cold_tags=cold_tags,
        reserves=reserve_entries,
        backfill=True,  # CD Pass C: the brand cap displaces an item, it never deletes a slot
        # R2 Pass A: one item per garment family in the standalone mix. Production opts in here;
        # direct assemble_blend callers keep the uncapped behavior their tests pin.
        max_per_garment=1,
    )

    # --- board 42: widen the NEED SET when the caps emptied a slot -------------------
    #
    # THE SEAM IS HERE and nowhere else, because this is the only place that knows BOTH the
    # shortfall (which exists only after the caps run) and how to retrieve (search_fn/config are
    # still in scope). CD scoped a widened retrieval call; measurement said that cannot work — the
    # dominant shortfall is `garment_cap`, and a wider QUERY on a garment-capped need returns more
    # of the garment the cap just refused. Its own reserves are rejected for exactly that reason
    # (the R2 Pass A finding in `_backfill`). So the lever is the NEED SET, not the query.
    #
    # The widened candidates enter as RESERVES, not as primary items, and the blend is then
    # re-assembled. That is what makes this FILL rather than DISPLACE: the main pass picks the same
    # primaries from the same unchanged `item_entries`, and only the slots still empty draw from the
    # enlarged reserve pool. Every widened candidate goes through the same `_admit` as everything
    # else — no cap is relaxed and nothing previously rejected is re-admitted.
    # STANDALONE shortfall only. `target_size - size` also counts unfilled LOOK slots, so an 8/8 grid
    # with no looks "widened" for items it could never place — a need-gen call and searches for nothing.
    shortfall = int(blend.get("standalone_count", 0)) - int(blend.get("standalone_included", 0))
    widening: dict[str, Any] = {}
    if widen and shortfall > 0:
        widening = {"shortfall": shortfall, "k_max": WIDEN_MAX_K}
        # THE CEILING CLAMPS, IT DOES NOT REFUSE.
        #
        # It used to `break` out of widening entirely when `shortfall > WIDEN_MAX_K`, which
        # inverted the mechanism: the further short a drop was, the less the system tried. Measured
        # on the prod config with the look seeding the garment cap, EVERY short drop reported
        # `ceiling_hit` at shortfall=5 and widened by nothing — the one repair path was dark in
        # exactly the population it exists for.
        #
        # `k_max` was never a statement that a bigger hole is not worth filling. It bounds the COST
        # of one widening pass (one need-gen call plus `k` searches), and a bound on cost is a
        # clamp, not a veto. So ask for `min(shortfall, k_max)` categories and report the clamp:
        # `capped_at` says the pass was bounded, and `still_short` below says what it did not reach.
        want = min(shortfall, WIDEN_MAX_K)
        if want < shortfall:
            widening["capped_at"] = want
            logger.info("widen_capped shortfall=%d k_max=%d asked=%d", shortfall, WIDEN_MAX_K, want)
        categories = _widen_categories(blend, needs, want)
        widening["categories"] = categories
        # Board 57 ruling 3: `saturated_garments`, not `saturated`. It reports GARMENT keys
        # while `categories` beside it reports category nouns — two vocabularies on one line,
        # and the bare name gave no hint which was which. The namespace is the point.
        widening["saturated_garments"] = sorted(_saturated_garments(blend, 1))
        widened_entries: list[dict[str, Any]] = []
        if categories:
            widened_needs = await generate_needs(
                profile,
                completer=need_completer,
                n=len(categories),
                knowledge_rules=knowledge_rules,
                # Reuse of EXISTING machinery, not a new prompt behaviour: hold_categories pins
                # the generator to a named shape, which is exactly "give me needs in these
                # categories". The inverse (an exclude) would have been a new parameter.
                hold_categories=tuple(categories),
            )
            widening["needs"] = [str(getattr(n, "category", "")) for n in widened_needs]
            if widened_needs:
                widened_feed = await build_feed(
                    widened_needs,
                    config,
                    search_fn=search_fn,
                    with_taste=with_taste,
                    judge_fn=None,  # the judge scores the DROP; a fill candidate is not a drop
                    max_size=len(categories),
                    resolve_links=False,  # resolved below, only if one is actually promoted
                    exclude=exclude,
                    exclude_variants=exclude_variants,
                    soft_demote_brands=soft_demote_brands,
                    demote_keys=demote_keys,
                    # Each widened need's runner-ups too: with one candidate per category, a single
                    # cap refusal left the slot empty with nothing behind it.
                    reserve_per_need=_RESERVE_PER_NEED,
                )
                widened_entries, _ = _drop_unnamed(
                    [_item_entry(x) for x in [*widened_feed.get("feed", []), *widened_feed.get("reserves", [])]]
                )
                for we in widened_entries:
                    # Board 57 ruling 2: the marker `_backfill` counts refusals by, so a widened
                    # candidate the garment cap turns away is countable apart from an ordinary
                    # reserve. Stripped below alongside `immersive_token`, for that same reason —
                    # a promoted reserve's shape must match a normal item's.
                    we["_widened"] = True
        widening["candidates"] = len(widened_entries)
        if widened_entries:
            before = blend["size"]
            blend = assemble_blend(
                look_entries,
                item_entries,
                looks_count=looks_count,
                standalone_count=standalone_count,
                dedup=dedup,
                exclude=exclude,
                exclude_variants=exclude_variants,
                tag_scores=scores.get("tag"),
                cold_tags=cold_tags,
                reserves=[*reserve_entries, *widened_entries],
                backfill=True,
                max_per_garment=1,
            )
            widening["admitted"] = blend["size"] - before
            # Board 61 ruling 2. The missing half of `admitted 0`: WHICH DOOR turned the widened
            # candidates away. POPPED out of `short_reasons` rather than copied, so a number
            # appears exactly once and on the line that explains it.
            #
            # SUPERSEDES `garment_cap_refused` (board 57), which named one door because only one
            # was instrumented. A fixed name for a variable answer would have to be read as
            # "refused by the garment cap, or by something unnamed" — which is the reading that
            # cost a trace on Richard's chino. Present even when EMPTY: `refused_by {}` beside
            # `admitted 0` says the candidates were never judged at all (the pool filled first),
            # which is a different finding from every door reporting zero.
            sr = blend.get("short_reasons") or {}
            widening["refused_by"] = {
                k[len("widened_") :]: sr.pop(k) for k in [k for k in sr if k.startswith("widened_")]
            }
        else:
            widening["admitted"] = 0
        # Still short AFTER widening is a legitimate terminal state, and a different one from
        # the ceiling above. Both ship short; only one of them tried.
        widening["still_short"] = int(blend.get("standalone_count", 0)) - int(blend.get("standalone_included", 0))

    # A promoted reserve never went through build_feed's link pass (that runs on the assembled
    # items only, BEFORE the blend), so it would ship the raw Google intermediate URL. Resolve
    # just the promoted ones — typically 0 or 1 — rather than paying for every reserve. Then
    # strip the token so a promoted reserve's shape matches a normal item's.
    promoted_link_calls = 0
    if resolve_links and blend["items"]:
        promoted = [it for it in blend["items"] if (it.get("immersive_token") or "").strip()]
        if promoted:
            from services.mart.retailer_links import default_link_resolver, resolve_retailer_links

            resolver = link_resolver or default_link_resolver()
            if resolver:
                promoted_link_calls = len(promoted)  # one Immersive call each — the added cost
                await resolve_retailer_links(promoted, resolver=resolver)
    for it in blend["items"]:
        it.pop("immersive_token", None)
        it.pop("_widened", None)  # board 57: internal marker, never part of a shipped item's shape

    # Provenance + cost metadata (mirrors build_feed's reporting shape).
    blend["profile"] = profile
    blend["looks_requested"] = looks_count
    blend["looks_available"] = len(look_entries)
    # R3 Pass F (item 1). `looks_available` counts what SURVIVED selection; it says nothing about
    # what the selector saw or why it cut. This is the missing half.
    blend["look_selection"] = look_trace
    # R3 Pass G. PRESENT-ONLY, following `shopify_local` and `coverage`: `_record_taste_resolution`
    # writes nothing when the profile carries no `toward` terms, so a cold / persona / eval feed keeps
    # a byte-identical dict — which matters here more than usual, because this dict IS `Mart.feed` and
    # `ledger["feed"]` is what prod persists to `users.mart_state`.
    if needgen_trace.get("taste_resolution"):
        blend["taste_resolution"] = needgen_trace["taste_resolution"]
    # R5 Pass F (F5) — same present-only treatment, same reason.
    if needgen_trace.get("adjacency_resolution"):
        blend["adjacency_resolution"] = needgen_trace["adjacency_resolution"]
    # Board id 14 — the one line the user reads above the drop, written by need-gen in the SAME
    # call that planned the needs (no extra model call). Present-only for the same reason as the
    # two above, and it matters most here: this dict is persisted whole into `users.mart_state`,
    # and a stored drop from before this change simply has no summary rather than a null one.
    if needgen_trace.get("drop_summary"):
        blend["drop_summary"] = needgen_trace["drop_summary"]
    blend["origins"] = {
        "looks": blend["looks_included"],
        **{
            o: sum(1 for it in blend["items"] if it.get("origin") == o)
            for o in ("gap", "affinity", "enhancement")
            if any(it.get("origin") == o for it in blend["items"])
        },
    }
    blend["standalone_meta"] = {
        "needs_total": standalone.get("needs_total"),
        "needs_covered": standalone.get("needs_covered"),
        "serp_calls": standalone.get("serp_calls"),
        # build_feed's link pass runs pre-blend, so a promoted reserve's resolution is an ADDED
        # Immersive call it never counted. Sum both or the cost telemetry silently undercounts.
        "link_calls": (standalone.get("link_calls") or 0) + promoted_link_calls,
        # R3 Pass B (Step 17) — carry build_feed's gating state through, so a `link_calls=0` on the
        # BLEND is as legible as one on the standalone feed. Without this the blend is where the
        # disambiguation gets lost, which is exactly the layer the reports are written from.
        "links_enabled": bool(standalone.get("links_enabled")),
        "link_resolver": bool(standalone.get("link_resolver")),
        "tokened_items": standalone.get("tokened_items") or 0,
        # CD Pass C: stage attribution for a short mix, from BOTH assembly layers, plus what
        # the backfill recovered. build_feed's own losses (zero-result need, junk resale, dedup,
        # per-category cap) and the blend's (brand cap, no-repeat window) are named separately.
        # R5 Pass A (Problem 15): `unnamed_dropped` is its OWN key, not folded into `pool_empty`.
        # Stage attribution stays sparse (a reason that did not happen is not a reason), so it only
        # appears when something was actually dropped. This is the number that says an underfill
        # came from the name rule rather than from the pool — the Problem 7 surface Pass C owns, and
        # one this must never be able to masquerade as.
        "short_reasons": {
            **(standalone.get("short_reasons") or {}),
            **(blend.get("short_reasons") or {}),
            **({"unnamed_dropped": unnamed_dropped} if unnamed_dropped else {}),
        },
        "backfilled": blend.get("backfilled") or {},
        # Board 42. Sparse like `short_reasons` — absent when there was no shortfall at all, so
        # its PRESENCE means "the feed came up short, and here is what we did about it".
        #
        # `need_widening`, NOT `widening`. standalone_meta["catalog"]["widening"] already exists
        # and counts something else entirely — the retriever's per-need QUERY widening. Two
        # different mechanisms under one name on the same report line is the defect the
        # coverage_thin rename just cleared up (c03141f2); naming this one after the thing it
        # widens keeps them apart at a glance.
        **({"need_widening": widening} if widening else {}),
        **({"empty_need_retry": standalone["empty_need_retry"]} if standalone.get("empty_need_retry") else {}),
        # R3 Pass C (C1, revised) — the ALWAYS-PRESENT diagnostic block, carried up from
        # build_feed and extended with the blend-layer garment counters. Zeros included: see
        # build_feed's note on why these are separate from `short_reasons`.
        "coverage": {
            **(standalone.get("coverage") or {}),
            "garment_key_empty": garment_key_empty,
            "garment_key_from_category": garment_key_from_category,
        },
        # R3 Pass D (P-D2) — carried up UNCHANGED from build_feed, and conditionally, so the
        # key's PRESENCE keeps meaning "the local index ran for this drop". Merging it into
        # `coverage` was the alternative and is wrong: `coverage` is always-present by contract,
        # and folding a sometimes-present block inside it would force either a fabricated zero
        # or a ragged shape on the one structure whose regularity is the point.
        **({"shopify_local": standalone["shopify_local"]} if standalone.get("shopify_local") else {}),
        # R3 Pass E (C1) — carried up UNCHANGED from build_feed, same conditional contract as
        # `shopify_local` directly above. Caught by the C1 arc itself: the rollup was wired into
        # build_feed's meta and this dict is an EXPLICIT KEY LIST, so the blend layer silently
        # dropped it and every drop rendered `signal_effect` as absent — a clean zero that would
        # have read as "the fallback never fired" when the truth was "the counter never arrived".
        # That is the render-nowhere class reproducing itself inside the fix for it.
        **({"signal_effect": standalone["signal_effect"]} if standalone.get("signal_effect") else {}),
        # R5 Pass A (Problem 13) — carried up UNCHANGED, same conditional contract as the two
        # blocks above. This dict is an EXPLICIT KEY LIST, which is precisely how `signal_effect`
        # was silently dropped at this layer for a whole round while build_feed emitted it
        # correctly. Not making that mistake a second time in the same function.
        **({"catalog": standalone["catalog"]} if standalone.get("catalog") else {}),
    }
    if blend["thin"]:
        # Reports the GRID, because that is what `thin` now means. Logging the summed size against
        # the summed target would fire this warning for a look strip the floor deliberately
        # withheld, which is the conflation the split exists to remove.
        logger.warning(
            "feed_short: items=%d/%d reasons=%s backfilled=%s",
            blend["standalone_included"],
            blend["standalone_count"],
            blend["standalone_meta"]["short_reasons"] or "unattributed",
            blend["standalone_meta"]["backfilled"] or "none",
        )
    if blend.get("looks_short"):
        # Not a warning. A withheld look strip is usually the floor working — nothing in the pool
        # fit the user's aesthetic, or a look resolved incomplete — so it is reported at info and
        # counted separately rather than folded into the grid's coverage signal.
        logger.info(
            "looks_short: %d of %d slots unfilled — %s",
            blend["looks_short"],
            blend["looks_count"],
            blend.get("looks_short_reasons") or "unattributed",
        )
    # Per-need provenance the ITEM entries don't carry on their own — the SerpAPI queries Eura
    # actually fired + the brand-gate diagnostics (ceiling / selected brands), keyed by need
    # spec_id. build_feed computes these but drops them when it flattens to item entries; the
    # persistent-sandbox arc report joins item.need -> this row to show the query + brand register
    # behind each pick (CD #305). Purely additive metadata — selection/scoring/order are untouched,
    # so the frozen measurement is unaffected.
    blend["standalone_diag"] = {
        "per_need": standalone.get("per_need") or [],
        "queries": standalone.get("queries") or [],
    }
    return blend
