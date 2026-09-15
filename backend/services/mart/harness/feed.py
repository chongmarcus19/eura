"""Feed assembly — turn a SET of Needs into one curated, scored board.

The FEED is the proactive surface: given what Eura knows about a user (a profile +
the Needs that fall out of it), run each Need through the shipping engine and
assemble a coherent 5-10 item board. This is the mart side of the coaching<->mart
contract — coaching emits Needs, mart fulfills + assembles (board #59-63).

Assembly is deliberately DUMB (top pick per Need -> dedup -> per-category cap ->
size cut) until measurement shows it needs more. The holistic "would a stylist send
this" feed judge is a later step (board #63 Q3); here each item just inherits its
Need's per-set score as a proxy, and `thin` flags a coverage gap.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from services.mart.garment_vocab import canonical_garment
from services.mart.harness import runner
from services.mart.harness.engine import SearchFn, _is_junk_resale
from services.mart.harness.identity import normalize_key, product_identity
from services.mart.harness.specs import ProductSpec
from services.mart.harness.variant_key import variant_key

logger = logging.getLogger(__name__)

FEED_MIN = 5
FEED_MAX = 10


def _identity(p: dict[str, Any]) -> tuple[str, str]:
    """Dedup key: the same product can be returned by two different Needs.

    R3 Pass C (C3): one shared normalizer across every identity site — see `harness/identity`."""
    return product_identity(p)


def _variant_identity(p: dict[str, Any]) -> tuple[str, str]:
    """R6 C2 colourway-blind key — see `harness/variant_key`. A SECOND key, never a replacement:
    `_identity` above is one of the six `IDENTITY_SITES` and is untouched."""
    return variant_key(p)


def _rotate_picks(
    products: list[dict[str, Any]],
    per_need: int,
    exclude: set[tuple[str, str]],
    soft_demote_brands: set[str],
    demote_keys: set[tuple[str, str]] | None = None,
    *,
    brand_of: Any = None,
    # R6 C2: the variant twin of `exclude`. Threaded HERE and not only at the blend, because this is
    # where a need's product actually rotates: excluded at the blend alone, the rotation would keep
    # handing up a colourway of a rejected item and the blend would keep dropping it, costing the
    # need its slot. Here it simply picks the next genuinely different candidate.
    exclude_variants: set[tuple[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """L1 rotation (CD #229): from a need's RANKED candidates pick the top `per_need` NOT in
    `exclude` — the need slot persists, its product rotates. `soft_demote_brands` (prior drop's
    brands) sinks below fresh-brand candidates of equal rank (stable, soft). If EVERY candidate is
    excluded the need yields nothing this drop (the slot stays empty rather than force a windowed
    repeat) — with a real candidate pool + an N-week window that's rare; the window resurfaces the
    product a drop or two later. Both empty -> byte-identical to `products[:per_need]`.

    Returns `(picks, stats)`. R3 Pass C (C1): `stats` carries the two numbers that decide whether a
    short feed was the window's doing or the pool's — `considered` (how deep this need's ranked pool
    actually was) and `excluded` (how much of it the no-repeat window took). Measured offline, a need
    loses its slot ONLY when the exclusion covers its ENTIRE ranked list: at 50% excluded, every pool
    depth from 1 to 10 still ships 7/7 needs covered. Underfill from exclusion is a CLIFF on pool
    depth, not a slope on exclusion-set size — so the exclusion-set size that was the suspected root
    cause of Problem 12 is the wrong variable, and `considered` is the right one.

    `demote_keys` (R3 Pass C, C5) is the Problem 6 mechanism: `(brand, canonical_garment)` families
    the user has rejected an item from. A matching candidate SINKS below fresh ones and is never
    removed — Marcus R1. It rides the same stable-boolean sort key `soft_demote_brands` already
    uses, ordered FIRST because a rejected variant is a stronger signal than "this brand filled the
    slot last week". Empty/None -> byte-identical to before.

    Demote, not drop, is what makes this safe next to the pool-depth cliff above: when a need's pool
    is one candidate deep, a drop would delete the slot, and a demote still ships it.

    `brand_of` (R5 Pass D, 31b) resolves a candidate's brand for the demote comparison. Default is
    today's raw `p["brand"]`, which is correct HERE because `build_feed` passes `resolve_brands=True`
    to `run_spec`, so a standalone candidate's brand field already holds the real brand by the time
    this runs. THE LOOK PATH DOES NOT, and that is why this hook exists: a look role's candidates
    still carry the retailer-as-brand value ("Lord & Taylor" for a Brunello Cucinelli trouser,
    OBSERVED in the Pass B ledger), so the demote key would never match and the whole wiring would
    report as live while doing nothing.

    The look path passes `normalize_key(resolve_brand(p))` — resolve_brand WITHOUT the `brand_slug`
    step, which is what `Mart._demote_key` writes the key with. NOT `engine._score_slug`: that
    returns "" for anything off-graph, so every off-graph demote key would normalise to the empty
    string and match nothing — silently, on precisely the merchant class these keys exist for.

    Turning `resolve_brands=True` on for the look path instead was considered and rejected: it
    rewrites `p.brand` BEFORE the look path's own `_apply_source_quality` runs, and `classify_source`
    falls back to display-name matching over (source, brand, title) because live SerpAPI hands back
    a Google-redirect URL. Rewriting the field there deletes the merchant-name signal the source
    tier is derived from — the exact ordering hazard `engine._score_slug` documents."""
    if not products:
        return [], {"considered": 0, "excluded": 0}
    _brand_key = brand_of or (lambda p: normalize_key(p.get("brand")))
    ranked = products
    if soft_demote_brands or demote_keys:
        keys = demote_keys or set()
        brands = soft_demote_brands or set()

        def _sink(p: dict[str, Any]) -> tuple[bool, bool]:
            brand = _brand_key(p)
            # R3 Pass E (G5). A STRONGLY-scored brand is exempt from the prior-drop rotation demote.
            # Without this the whole score model is capped: `_prior_drop_brands` is FEED-WIDE, this
            # boolean outranks everything the engine's sort computed, and it is applied before the
            # `[:per_need]` slice — so any brand that shipped last drop is sunk in EVERY need this
            # drop, and no score, however large, can produce more than alternating appearances.
            # `variant_rejected` deliberately stays dominant: a rejection of a specific
            # (brand, garment) is item-level evidence and outranks a brand-level like.
            if p.get("taste_tier", 0) >= 2:
                return (bool(demote_keys) and (brand, canonical_garment(str(p.get("title") or ""))) in keys, False)
            # `canonical_garment` on the raw title, NOT a stamped field — the same item-intrinsic
            # rule the ledger writes with (`Mart._demote_key`), so the key matches itself. Candidates
            # here are engine dicts and carry no `garment` field at all, which is the other half of
            # why the blend layer was the wrong place for this.
            variant_rejected = bool(keys) and (brand, canonical_garment(str(p.get("title") or ""))) in keys
            return (variant_rejected, brand in brands)

        ranked = sorted(products, key=_sink)
    excluded = 0
    if exclude or exclude_variants:
        _ev = exclude_variants or set()

        def _keep(p: dict[str, Any]) -> bool:
            if _identity(p) in exclude:
                return False
            vk = _variant_identity(p)
            return not (_ev and vk[0] and vk[1] and vk in _ev)

        kept = [p for p in ranked if _keep(p)]
        # `excluded` stays ONE number covering both channels. It feeds the pool-depth read that
        # established underfill is a cliff on `considered` rather than a slope on exclusion size,
        # and splitting it would silently change what that measurement means.
        excluded = len(ranked) - len(kept)
        ranked = kept
    return ranked[:per_need], {"considered": len(products), "excluded": excluded}


def _gate_offgraph_pool(
    pool: list[dict],
    *,
    category: str | None,
    gender: str = "",
    breadth: dict[str, set[str]] | None = None,
) -> tuple[list[dict], dict[str, Any] | None]:
    """Apply the admission bar to a need's WHOLE pool, so it reaches the PRIMARY pick (G1).

    THE HOLE THIS CLOSES. `_reserve_offgraph_slot` only ever rewrites the last RESERVE, which was
    deliberate — it must never displace a need's best candidate. The consequence is that the bar
    that rejected Dressmezee and Valmont has never looked at `ranked[0]`, the card the user
    actually sees first. Every off-graph product that wins a primary slot today does so having
    passed `source_quality`, `legitimacy` and the scam filter, and NOT merchant breadth, geography
    or the score.

    TWO SEVERITIES, and the split is the same one the rest of this workstream uses:

      HARD GATES DROP. Wrong garment, cannot be bought, implausible price. These are
      impossibilities — a need is better off short than shipping one, and dropping them cannot
      cost a slot that was ever legitimately fillable.

      THE SCORE DEMOTES, it does not drop. A stable sink below everything that passes. This is
      the standalone feed's floor convention (`_apply_source_quality` runs `allow_backfill=True`
      here precisely because a filled slot beats an empty one) and it is the opposite of the look
      path's. So a need whose ONLY candidate is an unproven off-graph brand still ships it — it
      just loses to anything better. Dropping on score would trade feed size for brand quality
      on a surface that has already ruled the other way.

    GRAPH BRANDS ARE UNTOUCHED. A human vouched for them; this bar exists to judge what nobody
    has vouched for.
    """
    import utils.config as cfg

    if not getattr(cfg, "EURA_CATALOG_DUAL_CALL", False) or not pool:
        return pool, None

    from services.mart.harness.admission import admit_offgraph, hard_gates
    from services.mart.harness.engine import _score_slug

    passed: list[dict] = []
    sunk: list[dict] = []
    dropped: list[dict[str, Any]] = []
    for p in pool:
        if _score_slug(p):  # curated — vouched by a human, not this bar's business
            passed.append(p)
            continue
        ok, trace = hard_gates(p, category=category, gender=gender)
        if not ok:
            dropped.append({"brand": p.get("brand"), **trace})
            continue
        admitted, _ = admit_offgraph(p, category=category, gender=gender, breadth=breadth)
        (passed if admitted else sunk).append(p)
    return [*passed, *sunk], (
        {"dropped": dropped[:5], "sunk": len(sunk), "kept": len(passed)} if (dropped or sunk) else None
    )


def _reserve_offgraph_slot(
    pool: list[dict],
    ranked: list[dict],
    per_need: int,
    reserve_per_need: int,
    *,
    category: str | None = None,
    gender: str = "",
    breadth: dict[str, set[str]] | None = None,
) -> tuple[list[dict], dict[str, Any] | None]:
    """Give ONE of the reserve slots to a quality-and-fit candidate the graph does not contain.

    WHY THIS EXISTS, AND WHY IT IS HERE AND NOT IN THE BLEND LAYER.

    The brand-provenance audit traced the mart's 86% brand-graph share to the Catalog router,
    and the obvious fix — reserve a slot at `feed_blend._admit` — is a no-op, because by the time
    `_admit` runs there is nothing off-graph left to admit. `_rotate_picks` above cuts the pool to
    `per_need + reserve_per_need` (1 + 2 = 3) and the ranking that feeds it sorts on
    `(-taste_tier, not in_graph, retailer_rank, i)` — `not in_graph` is axis 2, so every graph
    brand outranks every off-graph one at the same taste tier. The widened half is discarded three
    stages before the blend. MEASURED: reserves are drawn from the same gated response, and only
    10 of 88 gated needs had any genuine off-graph candidate at all.

    So the reservation has to happen HERE, against the full pre-cut pool, or the dual call
    (`EURA_CATALOG_DUAL_CALL`) widens retrieval and changes nothing that ships.

    QUALITY AND FIT, NEVER AN OFF-GRAPH QUOTA. "Brand does not resolve in the graph" is the
    diagnostic, not the goal — optimising it directly admits a characterless reputable brand as
    readily as an interesting one, which trades a concentration problem for a blandness problem.
    A candidate qualifies only if it ALSO clears the bars a curated brand would have to clear:
    a clean or brand-direct retailer rank (so no marketplace, resale, low-credibility or thin
    storefront), and a real price. Graph membership is then the TIE-BREAK among qualifying
    candidates, not the gate.

    NEVER DISPLACES THE PRIMARY PICK. It only ever rewrites the last reserve slot, so the need's
    best candidate is untouched and the change can at worst cost one reserve. A no-op when the
    pool holds no qualifying off-graph candidate, when reserves are disabled, or when a reserve
    slot already holds one.
    """
    import utils.config as cfg

    if not getattr(cfg, "EURA_CATALOG_DUAL_CALL", False) or reserve_per_need < 1 or len(ranked) < per_need + 1:
        return ranked, None

    from services.mart.harness.admission import admit_offgraph
    from services.mart.harness.engine import _score_slug

    def _off_graph(p: Any) -> bool:
        # `_score_slug` is the engine's own brand resolver and returns "" for a brand the graph
        # does not contain. Using it rather than a bare `p["brand"]` lookup matters: `resolve_brand`
        # under-attributes graph brands about a third of the time on the gated path (BAPE arriving
        # as `us.bape.com`), and every one of those would otherwise be miscounted as diversity.
        return not _score_slug(p)

    if any(_off_graph(p) for p in ranked[per_need:]):
        return ranked, None  # a reserve already carries one

    # THE ADMISSION BAR IS A POSITIVE ONE (S2). The first cut asked `_retailer_rank == 0` plus a
    # real price — which means "not on a blocklist", and a blocklist cannot gate an open
    # population: it admitted every storefront nobody had named yet. See `harness/admission`.
    seen = {id(p) for p in ranked}
    rejected: list[dict[str, Any]] = []
    candidate = None
    for p in pool:
        if id(p) in seen or not _off_graph(p):
            continue
        ok, trace = admit_offgraph(p, category=category, gender=gender, breadth=breadth)
        if ok:
            candidate = p
            candidate_trace = trace
            break
        rejected.append({"brand": p.get("brand"), **trace})
    if candidate is None:
        # REPORTED, INCLUDING EMPTY. A reserved slot that silently stays unfilled is
        # indistinguishable from one that had no candidate to fill it, and the two mean opposite
        # things about whether the bar is calibrated.
        return ranked, ({"admitted": None, "rejected": rejected[:5]} if rejected else None)
    logger.info(
        "offgraph_reserve promoted brand=%r source=%r signals=%s",
        candidate.get("brand"),
        candidate.get("source"),
        candidate_trace.get("signals"),
    )
    return [*ranked[:-1], candidate], {
        "admitted": {"brand": candidate.get("brand"), **candidate_trace},
        "rejected": rejected[:5],
    }


def _catalog_snapshot() -> dict[str, int] | None:
    """The Catalog retriever's CUMULATIVE counters right now, or None when Catalog is not the
    engine. Paired with `_catalog_delta` to turn a process-lifetime counter into a per-drop read.

    R5 Pass A (Problem 13). `factory` memoises the retriever per engine value, process-wide and
    deliberately — a per-need retriever made `stats_summary` per-need and therefore useless as the
    measurement the tier decision depends on. The consequence nobody had to face until now is that
    the counters are cumulative across every drop in the process, so rendering them straight into a
    per-drop block would ship Problem 12 (cumulative numbers presented as this week's) inside the
    fix for Problem 13.

    Reads the flag rather than the retriever's type, and does NOT call `get_retriever` under
    SerpAPI: that path constructs a fresh instance per call, which would be pure waste here.
    """
    import utils.config as cfg
    from services.mart.retrieval.base import ENGINE_CATALOG

    engine = (getattr(cfg, "EURA_RETRIEVAL_ENGINE", "") or "").strip().lower()
    if engine not in (ENGINE_CATALOG, "hybrid"):
        return None
    from services.mart.retrieval.factory import get_retriever

    stats = getattr(get_retriever(), "stats", None)
    return dict(stats) if isinstance(stats, dict) else None


def _catalog_delta(before: dict[str, int] | None) -> dict[str, Any] | None:
    """THIS DROP's tier-split counters, as `after - before`.

    Absent (None) unless Catalog is the engine AND it actually served this drop. The second half
    matters: a harness run that injects its own `search_fn` never touches the retriever, and a
    fabricated block of zeros there would read as "Catalog ran and found nothing" — the exact
    ambiguity the presence-is-the-signal contract exists to prevent. `needs` moves on every search
    the retriever performs, so it is the honest liveness check.

    `fallback_rate_pct` is RECOMPUTED from the delta rather than carried from `stats_summary`,
    which reports the run-to-date rate. Same complement-of-served derivation as the original, and
    for the same reason: summing named reasons undercounts the moment a new reason string is added,
    and this is the number the tier decision gets made against.
    """
    after = _catalog_snapshot()
    if after is None or before is None:
        return None
    d = {k: int(after.get(k, 0)) - int(before.get(k, 0)) for k in set(after) | set(before)}
    needs = d.get("needs", 0)
    if needs <= 0:
        return None
    tier2_served = d.get("tier2_served_branch_a", 0) + d.get("tier2_served_branch_b", 0)
    served = d.get("served_by_catalog", 0) + tier2_served
    return {
        "needs": needs,
        "served_by_catalog_tier1": d.get("served_by_catalog", 0),
        "served_by_catalog_tier2": tier2_served,
        "tier2_served_branch_a": d.get("tier2_served_branch_a", 0),
        "tier2_served_branch_b": d.get("tier2_served_branch_b", 0),
        "tier2_calls": d.get("tier2_calls", 0),
        "tier2_products": d.get("tier2_products", 0),
        "tier2_guard_drops": d.get("tier2_guard_drops", 0),
        "fallback_rate_pct": round(100.0 * (needs - served) / needs, 1),
        # BGX — the OPEN REQUERY's own line, kept OUT of `why` and out of every counter above.
        # A widening pull is a second call inside a need, so it is neither a need nor a fallback
        # reason; folding it into either would corrupt the two numbers this block exists to
        # report. Sparse for the same reason `why` is: widening fired 0 of 7 on both BGX
        # validation drops, and a permanent zero row would read as a mechanism that ran and
        # found nothing rather than one that was never triggered.
        **(
            {
                "widening": {
                    k[len("widening_") :]: d.get(k, 0)
                    for k in (
                        "widening_calls",
                        "widening_served_tier2",
                        "widening_served_serpapi",
                        "widening_tier2_skipped_unmapped",
                    )
                    if d.get(k, 0)
                }
            }
            if d.get("widening_calls", 0)
            else {}
        ),
        # R5 Pass A (CD board id 7) — WHY A ZERO HAPPENED, not just that it did. CD's slice read
        # `tier2 calls 0` on every drop and the block could not say which of four things caused it:
        # the taxonomy gate, a tier-2 transport failure, a tier-1 transport failure (which returns
        # to SerpAPI WITHOUT offering the need to tier 2), or no Catalog-routable brand at all.
        # Shipping eight counters that show a zero without showing why is the same instrument
        # failure this pass exists to fix, one counter over.
        "why": {
            k: d.get(k, 0)
            for k in (
                "tier2_skipped_unmapped",
                "tier2_error",
                "catalog_error",
                "no_catalog_brand",
                "taxonomy_unmapped",
            )
            # ATTRIBUTION, so sparse — the same split `short_reasons` keeps from `coverage`. A
            # reason that did not happen is not a reason, and five permanent zeros beside the
            # always-on counters would make a healthy drop read as though five things went wrong.
            if d.get(k, 0)
        },
    }


def _local_rollup(per_need_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """R3 Pass D (P-D2): the feed-level local-index read, summed from the per-need traces.

    `lane_unresolved` is the number the whole instrument exists for: needs whose taste resolved
    to no lane at all. Before P-D1 that meant the gate returned NOTHING even though the index
    held matching rows, which is the one cause of `injected: 0` indistinguishable from "the index
    is empty". Since P-D1 it means the need fell through to the Constraint 3 fallback — still
    worth seeing (it is how many users the tag resolution failed to reach) but no longer a
    zeroing. RENAMED from `lane_zeroed` with the fix that made that name a lie: a counter naming
    a behaviour the code can no longer perform is the stale instrument this pass exists to kill.

    `tiers` counts needs by which resolver opened the gate (CD review M1). Reported as a
    histogram rather than a single value because needs within one drop can differ, and because a
    drop reading 100% `parse_taste` is itself the finding — it says every need went through the
    substring matcher that P-D1 replaces.
    """
    rows = [r["shopify_local"] for r in per_need_rows if "shopify_local" in r]
    tiers: dict[str, int] = {}
    # `not_run` is NOT a fourth resolver tier — it is a need whose query names no garment noun, so
    # `query_local_products` returned before the gate was ever reached and no tier was set. It is
    # already counted as `no_garment_key`; naming it `unknown` invited it to be read as a
    # resolution state nobody could account for (CD board id 14).
    for t in (str(r.get("tier") or "not_run") for r in rows):
        tiers[t] = tiers.get(t, 0) + 1
    # The resolved tags themselves, unioned across needs. Constant within a drop today (one
    # user_context per drop), but unioned rather than assumed so a future per-need resolution
    # does not silently report only the last one.
    resolved: list[str] = []
    for r in rows:
        for t in r.get("tags") or []:
            if t not in resolved:
                resolved.append(t)
    confidences = [float(r["tag_confidence"]) for r in rows if isinstance(r.get("tag_confidence"), (int, float))]
    # A swallowed injection error reads as `injected: 0` at every layer above it. Surfaced by
    # NAME (the exception type, not a message) so it is greppable and carries no user data.
    errors = sorted({str(r["error"]) for r in rows if r.get("error")})
    return {
        **({"errors": errors} if errors else {}),
        # Present only when the tag resolver actually produced something, so key presence stays
        # the computed/not-computed signal and a tier-2 drop renders no fabricated empty list.
        **({"tags": sorted(resolved)} if resolved else {}),
        **({"tag_confidence": max(confidences)} if confidences else {}),
        "injected": sum(int(r.get("injected") or 0) for r in rows),
        "survived": sum(int(r.get("survived") or 0) for r in rows),
        "matched": sum(int(r.get("matched") or 0) for r in rows),
        "lane_gated": sum(int(r.get("lane_gated") or 0) for r in rows),
        "lane_unresolved": sum(1 for r in rows if r.get("lane_unresolved")),
        "no_garment_key": sum(int(r.get("no_garment_key") or 0) for r in rows),
        "needs": len(rows),
        "tiers": tiers,
    }


def _spec_scores(need: Any) -> dict[str, float]:
    """The non-zero taste scores a Need carried, flattened to `brand:slug` / `tag:name` /
    `cat:category` keys.

    Flattened rather than nested because this lands in the persisted per-need row and a reviewer
    reads it as a list of "what was weighing on this need" — the channel split is already legible
    from the prefix, and nested dicts would render as three mostly-empty objects.

    Only non-zero values: a decayed-to-nothing target is not a signal, and printing it would make a
    faded ledger look active.

    R4 Pass D. `cat` joins the two shipped channels, and this line is why it had to: the channel was
    written, reached `effective_profile`, reached the Need — and was dropped HERE, by a hardcoded
    two-tuple, one layer below the report. The first validation arc could not tell a category
    affinity that never fired from one that fired and was never rendered. Derived from the payload's
    own keys rather than from a widened literal, so the next channel cannot repeat it.
    """
    scores = (getattr(need, "user_context", None) or {}).get("mart_scores") or {}
    out: dict[str, float] = {}
    for kind, targets in scores.items():
        for k, v in (targets or {}).items():
            if v:
                out[f"{kind}:{k}"] = round(float(v), 2)
    return out


def _signal_effect_rollup(per_need_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """R3 Pass E (C1): the feed-level read on what the taste signals actually DID, summed from the
    per-need traces. Render-only per CD Ruling 5 — every value here was already computed.

    `requeried` is the number this instrument exists for. The open-web fallback (engine.py:1106)
    fires when the GATED SerpAPI call comes back with fewer than `requery_below` SerpAPI rows, and
    it re-issues the search with `brands=None`, then REPLACES the product set with the result. The
    away prune is the thing that empties a gated pool, so the prune reliably triggers its own undo
    and the replacement set is not lane-filtered. Pass E Step 0 named that as the mechanism behind
    Problem 4, on control-flow reading alone; this is the counter that confirms or refutes it.

    `reason` matters as much as the count. `empty_gated_result` is the prune-triggered case;
    `thin_result` is an ordinary sparse pull that would have re-queried regardless. A design
    decision that conflates them would attribute normal backfill to the away prune.

    `reordered` is the honest limit of what the rerank counter can say: whether the taste sort
    changed the order AT ALL. It cannot say by how much or on which axis, because `graph_prefer`
    records a bool. Reported as needs-reordered over needs-reranked so a permanent 0/7 reads as
    "the rerank ran and never moved anything" rather than "the rerank did not run".

    `pool_excluded` is the union of brands the gate kept OUT of the query. It is a brand-level
    count by construction and can never become candidate-level: the excluded brands' products were
    never fetched, so the candidates it removed do not exist to be counted.
    """
    reasons: dict[str, int] = {}
    for r in per_need_rows:
        f = r.get("gate_open_fallback") or {}
        if f:
            reasons[str(f.get("reason") or "unknown")] = reasons.get(str(f.get("reason") or "unknown"), 0) + 1
    excluded: list[str] = []
    for r in per_need_rows:
        for slug in r.get("eliminated_by_rejection") or []:
            if slug not in excluded:
                excluded.append(slug)
    reranked = [r for r in per_need_rows if r.get("graph_prefer")]
    # R3 Pass E — what the ELIMINATION actually did. Brand-level and per-need, because a brand can
    # be eliminated on one need's pool and simply absent from another's. Same presence-is-the-signal
    # contract as everything else here: absent when nothing was eliminated, never a fabricated zero.
    elim_brands: list[str] = []
    elim_dropped = 0
    for r in per_need_rows:
        ts = r.get("taste_sourcing") or {}
        elim_dropped += int(ts.get("eliminated_dropped") or 0)
        for b in ts.get("eliminated_brands") or []:
            if b not in elim_brands:
                elim_brands.append(b)
    # The scores in play this drop, unioned across needs (constant within a drop today — one
    # user_context — but unioned so a future per-need resolution does not silently report the last).
    active: dict[str, float] = {}
    for r in per_need_rows:
        for k, v in (r.get("mart_scores") or {}).items():
            active.setdefault(k, v)
    # R5 Pass E (board id 72) — THE BRAND-LEDGER ROLLUP. Unioned across needs and kept SEPARATE
    # from `pool_excluded` (the lane's), because "the user dialled down a direction this brand sits
    # in" and "the user rejected this brand three times" are different facts and the accumulation
    # curve is only readable if they can be told apart on the page.
    brand_elim: dict[str, float] = {}
    brand_seen: dict[str, float] = {}
    for r in per_need_rows:
        for row in r.get("eliminated_by_brand_score") or []:
            brand_elim.setdefault(str(row.get("brand")), float(row.get("score") or 0.0))
        for row in r.get("below_brand_gate") or []:
            brand_seen.setdefault(str(row.get("brand")), float(row.get("score") or 0.0))
    return {
        "needs": len(per_need_rows),
        **({"scores": dict(sorted(active.items(), key=lambda kv: -abs(kv[1])))} if active else {}),
        **({"brand_eliminated": dict(sorted(brand_elim.items(), key=lambda kv: kv[1]))} if brand_elim else {}),
        **({"brand_below_gate": dict(sorted(brand_seen.items(), key=lambda kv: kv[1]))} if brand_seen else {}),
        "requeried": sum(1 for r in per_need_rows if r.get("gate_open_fallback")),
        **({"requery_reasons": reasons} if reasons else {}),
        "reranked": len(reranked),
        "reordered": sum(1 for r in reranked if (r.get("graph_prefer") or {}).get("reordered")),
        **({"pool_excluded": sorted(excluded)} if excluded else {}),
        **({"eliminated": sorted(elim_brands), "eliminated_dropped": elim_dropped} if elim_brands else {}),
    }


def _flat(p: dict[str, Any]) -> dict[str, Any]:
    return {
        # product_id is what the APP keys bookmarks (mart_bookmarks PK), analytics, and
        # MartProduct on (§4.1c). SerpAPI provides it (search_service.py:249) and
        # Product.to_dict carries it (engine.py:90) — it was silently dropped here. Carry
        # it (+ currency/rating/reviews) through so the REST serializer has a real id;
        # additive, so every existing by-key consumer + the frozen A/B measurement is
        # untouched. See docs/plans/EURA_MART_SLICE1_RESPONSE_CONTRACT.md.
        "product_id": p.get("product_id"),
        "title": p.get("title"),
        "brand": p.get("brand"),
        "price": p.get("price"),
        "price_currency": p.get("price_currency"),
        "rating": p.get("rating"),
        "reviews": p.get("reviews"),
        "source": p.get("source"),
        "url": p.get("product_url") or p.get("url"),
        "image_url": p.get("image_url"),
        "image_urls": p.get("image_urls") or [],
        # Present only when the retailer link was resolved (board #133) — lets the
        # report show resolved-vs-fallback. None when enrichment was off or fell back.
        "retailer_url": p.get("retailer_url"),
        # Retrieval provenance. This is the THIRD fixed-field boundary the fields have to
        # cross — retriever dict, then Product, then this display dict — and each one
        # silently drops what it does not name. The retrieval contract test and the Product
        # test both passed while every feed row still read engine=None, because the loss
        # happened here. Under Branch B a single need's pool is mixed-engine, so without
        # this a graded-bad product cannot be attributed to the engine that produced it.
        "engine": p.get("engine") or "",
        "seller_domain": p.get("seller_domain") or "",
        "need_category": p.get("need_category"),
        # BGX — WHICH CATALOG TIER SERVED THIS ROW. 1 gated, 2 ungated, None for SerpAPI. The
        # FOURTH field to cross this boundary for exactly the reason the note above gives: the
        # stamp has ridden Product since R5 Pass E and `to_dict` has carried it, but this dict
        # names a fixed field list and drops everything else — so three board posts running, the
        # tier was present on every row in memory and absent from every report on disk.
        "catalog_tier": p.get("catalog_tier"),
    }


def _tier_label(p: dict[str, Any] | None) -> str | None:
    """A row's served tier as the report speaks it: "1", "2", or "serpapi".

    None for no row at all (a need that shipped nothing), which is distinct from "serpapi" —
    the same present-versus-zero rule the coverage block is built on. A row that came back with
    no stamp reads `serpapi` because that is what an unstamped row IS: both engines emit
    `catalog_tier` (base.PRODUCT_FIELDS) and SerpAPI's is explicitly None."""
    # `is None`, not falsiness. An empty dict is a degenerate ROW, not the absence of one, and
    # `not p` would report it as "did not serve" — the one distinction this function exists for.
    if p is None:
        return None
    tier = p.get("catalog_tier")
    return str(int(tier)) if tier in (1, 2) else "serpapi"


async def build_feed(
    needs: list[ProductSpec],
    config: str | Any = "brand_gate_filtered",
    *,
    search_fn: SearchFn | None = None,
    with_taste: bool = True,
    judge_fn: Any = None,
    per_need: int = 1,
    max_per_category: int = 2,
    max_size: int = FEED_MAX,
    resolve_links: bool = True,
    link_resolver: Any = None,
    exclude: set[tuple[str, str]] | None = None,
    # R6 C2: TERMINAL-only variant twin of `exclude` — a rejected product's other colourways.
    # Empty default keeps every existing caller byte-identical.
    exclude_variants: set[tuple[str, str]] | None = None,
    soft_demote_brands: set[str] | None = None,
    demote_keys: set[tuple[str, str]] | None = None,
    max_concurrency: int = 8,
    reserve_per_need: int = 0,
    diagnostics: bool = False,
    empty_need_retry_delay_s: float = 0.0,
) -> dict[str, Any]:
    """Run each Need through `config`, take its top `per_need` pick(s), then assemble:
    dedup identical products, cap per category, cut to `max_size` — keeping the
    highest-scoring Need's pick when something has to drop.

    L1 rotation (CD #229): `exclude` is the set of exact product ids `(title, source)` shown in
    the no-repeat WINDOW (+ terminal liked/disliked). The need SLOT persists but its PRODUCT
    rotates — each need takes its top-ranked candidate NOT in `exclude` instead of the absolute
    top pick, so the feed stays fresh without dropping the slot (the anti-starvation fix). Both
    default `None` -> every existing caller is byte-identical. `soft_demote_brands` (the prior
    drop's brands) is a SOFT reorder: a need prefers a different brand two drops running when an
    on-taste alternative exists — not an exclusion, so the same brand still wins if it's the only
    on-taste option.

    `resolve_links` (board #133, default ON) repoints the final items' URLs from
    Google's intermediate page to the real retailer (Immersive Product API) and swaps
    a side-profile thumbnail for footwear. It runs ONLY on the assembled items, is
    token-gated + graceful (no token / failure -> keep the Google link), and never
    affects selection or scoring — so the frozen gate measurement is untouched. Pass
    `link_resolver` to inject a fake in tests.

    `reserve_per_need` (CD Pass C, P6): also carry each Need's next-best `k` products as
    RESERVES. They cost nothing — `_rotate_picks` already ranks the full result list and
    discards everything past the pick — and let `assemble_blend` refill a slot its brand cap
    would otherwise delete. Reserves never enter THIS feed; they ride out on the `reserves`
    key, already filtered of junk resale. Default 0 -> every existing caller byte-identical.

    `diagnostics` (CD Pass D, D0, default OFF) adds the PER-CANDIDATE detail a precision
    investigation needs: each Need's full ranked candidate list and the titles every post-fetch
    stage dropped. It is OFF by default because `per_need` is not a throwaway report structure —
    it rides `standalone_diag` into `Mart.state["ledger"]["feed"]`, which prod persists to
    `users.mart_state` and hydrates on every feed open. An unbounded per-candidate array does not
    belong in a hot-path DB column. The eval/report caller (mart_mcp) turns it on; production
    leaves it off and still gets the cheap scalars (fit_default, rules_applied, stage drop
    COUNTS) that were always there."""
    per_need_rows: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    reserves: list[dict[str, Any]] = []
    all_queries: list[dict[str, Any]] = []  # the actual searches Eura fired (cost + tuning)
    serp_calls = 0
    exclude = exclude or set()
    exclude_variants = exclude_variants or set()
    soft_demote_brands = soft_demote_brands or set()
    demote_keys = demote_keys or set()

    # Needs are INDEPENDENT (`exclude`/`soft_demote_brands` are read-only inputs; every result
    # is accumulated below, in need order), so run them CONCURRENTLY. Serially this was one
    # SerpAPI search + one taste-judge LLM call per need, back to back — a real first build
    # measured 83s against the iOS client's 60s timeout. The semaphore keeps the SerpAPI burst
    # bounded (same pattern as retailer_links). Results are consumed in `zip(needs, results)`
    # order, so per_need/queries/candidates ordering — and therefore the assembled feed and the
    # frozen A/B measurement — are byte-identical to the sequential version.
    sem = asyncio.Semaphore(max(1, max_concurrency))

    async def _run(need: ProductSpec) -> dict[str, Any]:
        async with sem:
            # resolve_brands=True (CD R2 Pass D2): resolve retailer-as-brand to the real brand
            # before max_per_brand/dedup see it, so one brand can't exceed its cap via two
            # different retailers (Taylor Stitch via taylorstitch.com + via Huckberry).
            return await runner.run_spec(
                need,
                config,
                search_fn=search_fn,
                with_taste=with_taste,
                judge_fn=judge_fn,
                resolve_brands=True,
                local_policy="alternate",  # standalone feed: C1 per-need alternation (CD board id 37)
            )

    # R5 Pass A (Problem 13): bracket the whole retrieval phase, so the block below is THIS DROP's
    # numbers and not the process's. Taken here rather than at function entry because everything
    # above is pure assembly setup and cannot touch the retriever.
    catalog_before = _catalog_snapshot()
    results = await asyncio.gather(*[_run(need) for need in needs])

    # EMPTY NEEDS GET ONE MORE TRY, at the end of the build (2026-09-15). One need is one slot, and
    # a need came back empty whenever SerpAPI answered a false "no results" or timed out — clothing,
    # watches and jewelry alike, and a Catalog-less category (watches, jewelry) has nothing else
    # behind it. Re-running straight away hits the same failure; after a pause, a timed-out search
    # has usually finished (and is served from SerpAPI's cache), and a false empty is re-sent fresh
    # (search_service's no_cache memory). Off by default: callers that inject a search_fn — the
    # frozen harness, fixtures and tests — keep a byte-identical, sleep-free build.
    empty_need_retry: dict[str, Any] = {}
    empty_idx = [i for i, r in enumerate(results) if not r.get("products")]
    if empty_need_retry_delay_s > 0 and empty_idx:
        logger.info("empty_need_retry needs=%d delay_s=%.0f", len(empty_idx), empty_need_retry_delay_s)
        await asyncio.sleep(empty_need_retry_delay_s)
        retried = await asyncio.gather(*[_run(needs[i]) for i in empty_idx])
        recovered: list[str] = []
        for i, again in zip(empty_idx, retried):
            if again.get("products"):
                # Keep the first attempt's spend on the meter: the retry replaces the result, not the cost.
                first_calls = (results[i].get("counters") or {}).get("search_calls", 0)
                again.setdefault("counters", {})
                again["counters"]["search_calls"] = again["counters"].get("search_calls", 0) + first_calls
                results[i] = again
                recovered.append(needs[i].category)
            else:
                first_calls = (results[i].get("counters") or {}).get("search_calls", 0)
                results[i].setdefault("counters", {})
                results[i]["counters"]["search_calls"] = first_calls + (again.get("counters") or {}).get(
                    "search_calls", 0
                )
        empty_need_retry = {"retried": [needs[i].category for i in empty_idx], "recovered": recovered}
    catalog = _catalog_delta(catalog_before)

    # MERCHANT BREADTH IS A CROSS-NEED FACT (S2). A storefront selling 15 unrelated categories is
    # a white-label signal and a single product row cannot show it, so it is computed ONCE here
    # over every need's pool — the only point in the drop that sees all of them — and handed down
    # to the per-need admission check. Costs nothing: these candidates are already fetched.
    from services.mart.harness.admission import merchant_breadth

    breadth = merchant_breadth([r["products"] for r in results])
    offgraph_reserve: list[dict[str, Any]] = []

    primary_gate: list[dict[str, Any]] = []
    for need, res in zip(needs, results):
        # G1 — THE BAR REACHES THE PRIMARY PICK. Applied to the pool BEFORE rotation, so the
        # rotation, the picks and the reserves all see one gated set rather than three different
        # opinions about what is admissible. Off-graph only; hard gates drop, the score sinks.
        _need_gender = str((getattr(need, "user_context", None) or {}).get("gender") or "")
        res["products"], _pg = _gate_offgraph_pool(
            res["products"], category=need.category, gender=_need_gender, breadth=breadth
        )
        if _pg:
            primary_gate.append({"need": need.spec_id, "category": need.category, **_pg})
        # One ranked slice, split: the first `per_need` are the feed's picks, the rest are
        # reserves. Ranking already applied the no-repeat window + brand soft-demote, so a
        # reserve inherits both for free.
        ranked, rot_stats = _rotate_picks(
            res["products"],
            per_need + max(0, reserve_per_need),
            exclude,
            soft_demote_brands,
            demote_keys,
            exclude_variants=exclude_variants,
        )
        ranked, _og_trace = _reserve_offgraph_slot(
            res["products"],
            ranked,
            per_need,
            reserve_per_need,
            category=need.category,
            gender=str((getattr(need, "user_context", None) or {}).get("gender") or ""),
            breadth=breadth,
        )
        if _og_trace:
            offgraph_reserve.append({"need": need.spec_id, "category": need.category, **_og_trace})
        picks = ranked[:per_need]
        counters = res.get("counters") or {}
        fired = counters.get("queries") or []
        serp_calls += counters.get("search_calls", 0)
        for q in fired:
            all_queries.append({"need": need.spec_id, "category": need.category, **q})
        # Diagnostics (board #107): the budget ceiling + selected/eliminated brands the
        # gate computed, and how many items each post-fetch floor dropped — so the report
        # can show WHY a Need's brands were chosen, not just the resulting items.
        gate = counters.get("brand_gate") or {}
        rules = counters.get("knowledge_rules") or {}
        _stages = (
            "gender_filter",
            "constraint_filter",
            "legitimacy_filter",
            "knowledge_filter",
            "fit_guard",
            "source_quality",
            "audience_age",  # R4 Pass A (8c)
        )
        floors = {k: counters[k]["dropped"] for k in _stages if counters.get(k, {}).get("dropped")}
        # BGX — PER-NEED TIER ATTRIBUTION. The retrieval counters are a flat process-level Counter
        # (`CatalogRetriever.stats`) and `_catalog_delta` reduces them to drop-level scalars, so
        # for three board posts running nothing could say WHICH category broadened to tier 2 or
        # WHICH one fell to the open web — the exact per-category input the authoring ruling
        # needs. The stamp was on every product the whole time; nothing summarised it per need.
        #
        # BOTH numbers, because one cannot stand in for the other. `served_tier` is what SHIPPED
        # (the top pick's tier), `pool_tiers` is what the need had to CHOOSE from. Under Branch B
        # a single need's pool is mixed — Catalog survivors plus a tier-2 or SerpAPI extension —
        # so collapsing to the winner's tier would report a broadened need as a clean tier-1 one.
        #
        # Bounded on purpose: a scalar and a three-key int dict. `per_need` rides `standalone_diag`
        # into `Mart.state["ledger"]["feed"]` and prod persists that to `users.mart_state`, so this
        # follows the same rule as the `diagnostics` block below — cheap scalars unconditionally,
        # nothing unbounded. That is also why it is NOT gated on `diagnostics`: production is
        # exactly where a per-category tier read is worth having, and it costs three ints.
        pool_tiers: dict[str, int] = {"1": 0, "2": 0, "serpapi": 0}
        for _p in res["products"]:
            pool_tiers[_tier_label(_p) or "serpapi"] += 1
        # CD Pass D (D0) — instrument before optimizing. A per-stage DROP COUNT tells you a slot
        # lost an item; it can't tell you the baggy trouser survived and the straight one didn't.
        # The engine already ranks the full candidate list and `_rotate_picks` throws away
        # everything past picks+reserves, so the evidence for a precision miss was discarded.
        #
        # Gated: this is the only UNBOUNDED part of `per_need`, and `per_need` is persisted (see
        # the `diagnostics` note in the signature). Nothing here feeds selection or scoring.
        heavy: dict[str, Any] = {}
        if diagnostics:
            # `picks` is _rotate_picks output — reordered by the brand soft-demote and filtered
            # by the no-repeat window — so a candidate's position in `res["products"]` says
            # nothing about whether it was picked. Match on identity, not index.
            picked_ids = {_identity(p) for p in picks}
            heavy = {
                "stage_drops": {
                    k: counters[k]["dropped_titles"] for k in _stages if counters.get(k, {}).get("dropped")
                },
                "candidates": [
                    {
                        "rank": i,
                        "title": p.get("title"),
                        "brand": p.get("brand"),
                        "price": p.get("price"),
                        "source": p.get("source"),
                        "picked": _identity(p) in picked_ids,
                    }
                    for i, p in enumerate(res["products"])
                ],
            }
        per_need_rows.append(
            {
                "need": need.spec_id,
                "category": need.category,
                "query": need.query,
                "intent": need.intent,
                "origin": need.origin or None,
                "rationale": need.rationale or None,
                "overall": res["aggregate"]["overall"],
                "n_results": res["n_results"],
                "covered": bool(picks),
                # R3 Pass C (C1). `n_results` counts what the SEARCH returned; these count what
                # ROTATION had left to choose from after the post-fetch stages and the no-repeat
                # window. A need with n_results=12 and considered=1 is one bad pull away from
                # shipping short, and nothing on the report could previously say so.
                "candidates_considered": rot_stats["considered"],
                "candidates_excluded": rot_stats["excluded"],
                # BGX. `served_tier` is absent (not "serpapi") on a need that shipped nothing —
                # key presence separates "did not serve" from "served off the open web", the same
                # rule the coverage block states.
                **({"served_tier": _tier_label(picks[0])} if picks else {}),
                "pool_tiers": pool_tiers,
                "serp_calls": counters.get("search_calls", 0),
                "fired_queries": [q.get("query") for q in fired],
                "ceiling": gate.get("budget_ceiling"),
                "ceiling_source": gate.get("ceiling_source"),
                "selected_brands": gate.get("ranked") or [{"brand": b} for b in (gate.get("selected") or [])],
                "eliminated_by_ceiling": gate.get("eliminated_by_ceiling") or [],
                "eliminated_by_zero_fit": gate.get("eliminated_by_zero_fit") or [],
                # Board 67. The gender cut was computed, persisted in the gate debug, and rendered
                # NOWHERE — so the supporting check in our own gender verification plan ("confirm
                # eliminated_by_gender is empty on a men's drop") could not be read off the
                # artifact. Third instance of the render-nowhere class in this thread, and the
                # first one we wrote into a verification plan before noticing.
                #
                # PRESENT-ONLY, like `retrieval` below: a spec with no gender keeps a byte-identical
                # per-need row, which matters because this row is persisted into `users.mart_state`.
                **({"gender_filter": gate["gender_filter"]} if gate.get("gender_filter") else {}),
                **({"eliminated_by_gender": gate["eliminated_by_gender"]} if gate.get("eliminated_by_gender") else {}),
                # Board 76. The RESOLVED LANE — `_parse_taste(taste_identity)`, the thing the gate
                # ranks on and, since board 73, the thing that drives signal counting and feed
                # narrowing too. `select_brands` has emitted it as `debug["taste_tags"]` since R4
                # Pass B and NOTHING has ever read it: computed, persisted, printed nowhere, across
                # every report in the archive. Same shape as `short_reasons` and `backfilled` before
                # them, and CD could not prove from two reports which commit a drop was running
                # because no line named a taste token.
                #
                # Present-only, like the two above and for the same reason: this row persists into
                # `users.mart_state`, so a spec with no lane keeps a byte-identical row.
                **({"taste_tags": gate["taste_tags"]} if gate.get("taste_tags") else {}),
                # Board 106. The FIT FLOOR's own trace, and the fourth field this hand-maintained
                # copy would have swallowed. CD read a drop where the floor had visibly rewritten
                # the feed and could not find a single number saying where it fired — the behaviour
                # was unmistakably live and the instrument rendered nowhere. Ninth instance.
                **({"fit_floor": gate["fit_floor"]} if gate.get("fit_floor") else {}),
                "substitutions": gate.get("substitutions") or [],
                "floors": floors,
                # R3 Pass B (I1) — the Problem 7 acceptance instrument, BOTH halves of the ledger:
                # `away` terms resolve in the gate, `drop` terms resolve post-fetch in
                # _apply_taste_sourcing, and a criterion that reads only one of them passes
                # vacuously for the other. Bounded (a handful of terms), unlike the `diagnostics`-
                # gated per-candidate arrays, so this is safe in the persisted mart_state ledger.
                "rejection_resolution": gate.get("rejection_resolution") or {},
                "taste_sourcing": counters.get("taste_sourcing") or {},
                # R4 Pass B (rebase): which ENGINE served this need, and how much of the steer
                # Catalog could reach. Present-only, following `shopify_local` directly below, so a
                # pre-hybrid config keeps a byte-identical per_need row — and that matters more than
                # usual here, because this row is persisted into `users.mart_state`.
                **({"retrieval": counters["retrieval"]} if counters.get("retrieval") else {}),
                # R3 Pass E (C1) — RENDER-ONLY wiring, authorized by CD Ruling 5. No stage logic
                # changes; these three values have been emitted by the engine since they were
                # written and reach NO consumer. `graph_prefer` (engine.py:1202) is the ONLY rerank
                # counter that exists. `gate_open_fallback` (engine.py:1113) records the open-web
                # requery that fires with brands=None and REPLACES the gated product set — the
                # mechanism Pass E Step 0 identified as the likely cause of Problem 4, which nobody
                # could see fire. `eliminated_by_rejection` is the away/lexicon pool exclusion, and
                # it is the one brand_gate debug key the copy above never took.
                #
                # Present-only, following the `shopify_local` convention directly below: a config
                # with graph_prefer=False and no requery keeps a BYTE-IDENTICAL per-need row, so
                # the persisted mart_state ledger is unchanged wherever these did not run.
                # R3 Pass E Step 6 — the SCORES this need actually sorted on. Bounded (a handful of
                # targets) and only the non-zero ones, so this is safe in the persisted per_need row
                # alongside `rejection_resolution`, and unlike the `diagnostics`-gated per-candidate
                # arrays it is always on. Without it the score model is uncertifiable: `reordered`
                # is a bool, so a reviewer can see THAT the sort moved and never WHY.
                **({"mart_scores": _spec_scores(need)} if _spec_scores(need) else {}),
                **({"graph_prefer": counters["graph_prefer"]} if counters.get("graph_prefer") else {}),
                **(
                    {"gate_open_fallback": counters["gate_open_fallback"]} if counters.get("gate_open_fallback") else {}
                ),
                **(
                    {"eliminated_by_rejection": list(gate["eliminated_by_rejection"])}
                    if gate.get("eliminated_by_rejection")
                    else {}
                ),
                # R3 Pass G — the away lane's new majority outcome. Present-only, same contract as
                # the line above. Without it the ruling would be invisible in the artifact: after
                # the change `eliminated_by_rejection` is usually EMPTY, which reads identically to
                # "the rejection did nothing" — the exact ambiguity this pass keeps closing.
                # Bounded (a handful of brands per need), so it is safe beside the rest.
                **(
                    {"demoted_by_rejection": list(gate["demoted_by_rejection"])}
                    if gate.get("demoted_by_rejection")
                    else {}
                ),
                # R5 Pass E (board id 72) — THE BRAND LEDGER'S OWN TWO OUTCOMES. E-c computed these
                # keys specifically so the accumulation curve would be readable, and then did not
                # carry them out of the gate debug onto the row the report rolls up — so CD's curve
                # arc could observe a brand leaving the feed and could not say whether the channel
                # did it. Third instance of this shape in the round, and the first inside a commit
                # whose stated purpose was making a measurement possible.
                # Present-only and bounded, same contract as the two lines above.
                **(
                    {"eliminated_by_brand_score": list(gate["eliminated_by_brand_score"])}
                    if gate.get("eliminated_by_brand_score")
                    else {}
                ),
                **({"below_brand_gate": list(gate["below_brand_gate"])} if gate.get("below_brand_gate") else {}),
                # D0 diagnostics — cheap scalars, always on (bounded: one fit word, 1-2 rule ids).
                "fit_default": rules.get("fit_default"),
                "rules_applied": rules.get("applied") or [],
                "fit_suppressed_by_taste": rules.get("fit_suppressed_by_taste") or [],
                **heavy,
                # Shopify Local Index (board #1): the per-need injected/survived counts, so the
                # report can separate gate-filtered from lost-on-merit. Present ONLY when the
                # feature ran (run_spec sets counters["shopify_local"] under the flag), so the
                # flag-OFF per_need row — which prod persists to Mart.state ledger — is byte-identical.
                **({"shopify_local": counters["shopify_local"]} if counters.get("shopify_local") else {}),
            }
        )
        for p in picks:
            candidates.append(
                {
                    "category": need.category,
                    "need": need.spec_id,
                    "origin": need.origin or None,
                    "rationale": need.rationale or None,
                    "score": res["aggregate"]["overall"],
                    "product": p,
                }
            )
        # Reserves are emitted FLAT (same shape as a feed item, so the blender can promote one
        # straight into the mix). Junk resale is dropped outright — no min_results floor, since
        # an empty reserve list is fine. `immersive_token` rides along so a promoted reserve can
        # still have its retailer link resolved; build_blended_feed strips it after.
        for rank, p in enumerate(ranked[per_need:], start=per_need):
            if _is_junk_resale(p):
                continue
            reserves.append(
                {
                    "category": need.category,
                    "need": need.spec_id,
                    "origin": need.origin or None,
                    "rationale": need.rationale or None,
                    "score": res["aggregate"]["overall"],
                    "rank": rank,
                    "immersive_token": p.get("immersive_token"),
                    **_flat(p),
                }
            )

    # Best Needs first, so a dedup/cap/size drop sheds the weakest pick.
    candidates.sort(key=lambda c: (c["score"] is None, -(c["score"] or 0.0)))
    # CD Pass A — AGGREGATE junk-resale hard-drop. The per-need `_apply_source_quality` floor
    # (engine.py, min_results=3) can BACKFILL a P2P-resale pick (eBay/Poshmark/Depop) when a single
    # niche need's search pool is thin, and `build_feed` otherwise surfaces it straight into the feed
    # (the Depop camp-cap leak). The shop path already re-drops resale on its aggregated pool
    # (recommend.py, EURA_SHOP_SOURCE_QUALITY); this mirrors that pass for the feed. DROP-ONLY —
    # candidates are already score-sorted and assemble_blend re-sorts by score downstream, so order is
    # preserved. The floor is the WHOLE feed (never empty it), deliberately STRICTER than the shop's
    # per-need floor: a proactive feed is Eura CHOOSING to surface an item, a higher trust bar than a
    # user-initiated search, so junk resale rides along only if it is literally all there is.
    non_resale = [c for c in candidates if not _is_junk_resale(c["product"])]
    drop_junk = (len(candidates) - len(non_resale)) if non_resale else 0
    candidates = non_resale if non_resale else candidates
    seen: set[tuple[str, str]] = set()
    per_cat: dict[str, int] = {}
    feed: list[dict[str, Any]] = []
    # CD Pass C (P6 phase 1): dedup and the per-category cap used to share one `continue`,
    # so a short feed couldn't be attributed to either. Split + counted; behavior identical
    # (the checks run in the same order, and `max_size` still breaks after both).
    drop_dedup = drop_cat = drop_size = 0
    for i, c in enumerate(candidates):
        pid = _identity(c["product"])
        if pid in seen:
            drop_dedup += 1
            continue
        if per_cat.get(c["category"], 0) >= max_per_category:
            drop_cat += 1
            continue
        if len(feed) >= max_size:
            drop_size = len(candidates) - i
            break
        seen.add(pid)
        per_cat[c["category"]] = per_cat.get(c["category"], 0) + 1
        feed.append(c)

    # Board #133: resolve real retailer links (+ footwear thumbnails) on ONLY the
    # final assembled items. Post-select decoration — selection/scoring already done
    # above, so this never touches the gate measurement. Token-gated + graceful.
    # R3 Pass B (Step 17). `link_calls` used to be assigned INSIDE `if resolver:`, so 0 conflated
    # three unrelated states: resolution disabled, no API key, and a pool carrying no tokens. That
    # ambiguity is not hypothetical — 36 consecutive drops on disk read `link_calls=0` and were
    # read as evidence that retailer-link enrichment was dead feed-wide, when in fact the harness
    # tool simply defaults `resolve_links=False` for cost. Count the tokens unconditionally and
    # report the two gating states separately, so the number means one thing.
    final_products = [c["product"] for c in feed]
    tokened = sum(1 for p in final_products if (p.get("immersive_token") or "").strip())
    resolver = None
    if resolve_links and feed:
        from services.mart.retailer_links import default_link_resolver, resolve_retailer_links

        # `category` is stamped ONLY on this path — it exists for the footwear thumbnail heuristic
        # and nothing else reads it. Counting tokens above needs no mutation, so keeping the
        # setdefault inside the resolve branch leaves the resolve_links=False path (the harness
        # default, and every frozen-fixture run) writing nothing to the product dicts, exactly as
        # before this change.
        for c in feed:
            c["product"].setdefault("category", c["category"])
        resolver = link_resolver or default_link_resolver()
        if resolver:
            await resolve_retailer_links(final_products, resolver=resolver)
    # One Immersive call per tokened item, but only when resolution actually ran.
    link_calls = tokened if (resolve_links and resolver) else 0

    # CD Pass C (P6 phase 1) — WHY a feed shipped short, attributed per stage. `thin` only
    # trips below FEED_MIN, so a 6-of-7 feed was previously invisible. Instrument before
    # optimizing: this lands (and is read) before the reserve-pick backfill changes selection.
    # R3 Pass C (C1) — SPLIT `zero_need`. An uncovered need has two completely different causes and
    # they were one number: M1 ship-short (a declared rejection matched every candidate, so the need
    # yields nothing BY DESIGN — `taste_sourcing.floor_fired`) versus a genuine pool exhaustion. M1
    # has been ratified since Pass B and has never once been observable on a report, because both
    # landed in the same bucket. `zero_need` is kept as their sum so no existing reader breaks.
    uncovered = [r for r in per_need_rows if not r["covered"]]
    rejection_short = sum(1 for r in uncovered if (r.get("taste_sourcing") or {}).get("floor_fired"))
    pool_empty = len(uncovered) - rejection_short
    # How many needs were one candidate away from shipping short — the leading indicator for the
    # pool-depth cliff `_rotate_picks` documents. Counted over COVERED needs too: a need that
    # shipped on its last surviving candidate is the interesting case, not the one that already died.
    needs_at_pool_depth_le_1 = sum(1 for r in per_need_rows if (r.get("candidates_considered") or 0) <= 1)
    # R4 Pass C (C0b) — WHICH declared rejections resolved to nothing, rolled up over the drop.
    #
    # The per-need trace has existed since R3 Pass B and is already persisted into
    # `users.mart_state` (see the `taste_sourcing` note on the per-need row above). Nothing outside
    # `mart_mcp`'s HTML report has ever read it, so the ONLY way to learn that a rejection is inert
    # was to open a harness report and read one summary line. That is how Pass C found 8 of the
    # roster's 13 rejection terms sitting unenforceable across two full validation rounds — by
    # accident, and two rounds late.
    #
    # A rejection the system accepts and then silently no-ops is not a filter bug. The user stated a
    # preference, it was taken, and the rejected thing comes back; that inverts the compounding
    # promise, and the honesty principle that governs capability probes applies here too. So this is
    # a WARNING, not a debug line, and it names the terms.
    #
    # Rolled up the same way `mart_mcp._rejection_rollup` does — a term counts as resolved if ANY
    # need resolved it — so the report and this counter can never disagree about a term.
    #
    # R5 PASS C §24 — THE SCORE CHANNEL COUNTS HERE TOO, or this counter and the report disagree.
    # Step 24 taught `mart_mcp._rejection_rollup` to read `eliminated_brands`, because a term with
    # no lexicon row can still be enforced by crossing SCORE_DROP_AT and the report was calling
    # that "NOT ENFORCEABLE". Teaching only the report would have left this warning naming the
    # same term as unresolved on the same drop — which is the two-channels-disagreeing defect
    # step 24 exists to close, reproduced one layer up. Matched on the SLUG, because that is what
    # the engine eliminates on while both rollups are keyed on the user's own words.
    _resolved_any: dict[str, bool] = {}
    _eliminated: set[str] = set()
    for r in per_need_rows:
        ts = r.get("taste_sourcing") or {}
        _eliminated.update(ts.get("eliminated_brands") or [])
        for term, d in (ts.get("drop_resolution") or {}).items():
            _resolved_any[term] = _resolved_any.get(term, False) or bool(d.get("resolved"))
    if _eliminated:
        from services.fashion.brand_graph import brand_slug

        for term, ok in list(_resolved_any.items()):
            if ok:
                continue
            try:
                slug = brand_slug(term)
            except Exception:  # a counter must never be the thing that raises
                slug = ""
            if slug and slug in _eliminated:
                _resolved_any[term] = True
    rejections_unresolved = sorted(t for t, ok in _resolved_any.items() if not ok)
    if rejections_unresolved:
        # "unresolved" is MECHANISM-level and deliberately narrow: no lexicon row, no graph brand, no
        # taste tag. It does NOT mean "enforced nothing" — since C1 a declared attribute term also
        # has a LITERAL path, so `logos` can drop "Box Logo Tee" while sitting on this list. Saying
        # "enforce nothing" here was measured wrong on exactly that case. The distinction is the
        # point: these are the terms with no authored meaning, which is what the C3 worklist needs.
        logger.warning(
            "rejections_unresolved: %d of %d declared terms resolve to no lexicon row, graph brand or "
            "taste tag (a literal attribute match may still apply): %s",
            len(rejections_unresolved),
            len(_resolved_any),
            ", ".join(rejections_unresolved),
        )
    short_reasons = {
        k: v
        for k, v in (
            ("zero_need", len(uncovered)),
            ("pool_empty", pool_empty),
            ("rejection_short", rejection_short),
            ("junk_resale", drop_junk),
            ("dedup", drop_dedup),
            ("category_cap", drop_cat),
            ("max_size", drop_size),
        )
        if v
    }
    expected = min(max_size, len(needs) * max(1, per_need))
    if len(feed) < expected:
        logger.warning(
            "feed_short: size=%d expected=%d reasons=%s", len(feed), expected, short_reasons or "unattributed"
        )

    scores = [c["score"] for c in feed if c["score"] is not None]
    return {
        "size": len(feed),
        # RENAMED from `thin` (board 42). Two different questions wore one name: this one asks
        # "is this drop so small it signals a COVERAGE gap" against a fixed FEED_MIN, while
        # assemble_blend's `thin` asks "did we deliver what the user was promised" against the
        # requested target. Marcus's 5-item drop was thin by one and not the other, which is not
        # a state a report should be able to be in. The blend's target is the floor the widening
        # work targets; this stays, under a name that says which question it answers.
        "coverage_thin": len(feed) < FEED_MIN,  # coverage-gap signal (per board #45)
        "short_reasons": short_reasons,  # stage attribution when size < expected
        # R3 Pass C (C1, revised) — DIAGNOSTIC COUNTERS, ALWAYS PRESENT, ZEROS INCLUDED.
        #
        # Deliberately NOT folded into `short_reasons`. That map is sparse stage ATTRIBUTION —
        # a reason that did not happen is not a reason, and permanent zeros there would make a
        # perfectly full feed read as if four things went wrong. These are measurements, which is
        # a different thing, and a measurement of zero is a result.
        #
        # The distinction this exists to preserve: a counter suppressed at zero cannot be told
        # apart from a counter that was never computed. RUN 2 reads the pool_empty and
        # garment_key rates over five drops, so a clean arm would have rendered nothing and been
        # indistinguishable from a broken instrument — the Pass B failure mode wearing a new hat.
        # Key PRESENCE is what separates the two: a report written before this block simply has
        # no `coverage`, and the renderer stays silent rather than inventing a zero.
        # THE ADMISSION BAR'S OWN READ (S2). Sparse — absent when no off-graph candidate was
        # considered at all. Present with `admitted: null` when candidates WERE considered and
        # every one was rejected, and the reasons ride along: a reserved slot that silently stays
        # empty is indistinguishable from one that had nothing to fill it, and those two mean
        # opposite things about whether the bar is calibrated. Same discipline as `coverage`
        # below — a computed zero has to be present.
        **({"offgraph_reserve": offgraph_reserve} if offgraph_reserve else {}),
        # G1's own read: what the bar removed or sank before the pick was taken. Sparse, same
        # discipline as `offgraph_reserve` — absent when the bar had no opinion.
        **({"primary_gate": primary_gate} if primary_gate else {}),
        "coverage": {
            "pool_empty": pool_empty,
            "rejection_short": rejection_short,
            "needs_at_pool_depth_le_1": needs_at_pool_depth_le_1,
            # R4 Pass A (8d) — the age gate's own read, summed over needs from the per-need
            # `floors` rows. Lives in `coverage` because that block is always-present and IS
            # rendered: a drop that only exists in a log is the render-nowhere class this round
            # has corrected five times, and shipping a sixth inside the fix for the fifth would
            # be its own joke. Zero is a result here — it says the gate ran and found nothing.
            "age_dropped": sum(int((r.get("floors") or {}).get("audience_age") or 0) for r in per_need_rows),
            # R4 Pass C (C0b). Two values, and the DENOMINATOR is the load-bearing one. This block's
            # contract is that a suppressed zero cannot be told from a counter that never ran — and
            # an unresolved-rejection count has exactly that ambiguity built in, because zero means
            # either "every declared rejection enforces" (the state Pass C is trying to reach, and
            # one the roster has never once been in) or "nothing was declared" (nothing to compute).
            # `rejections_declared` separates them, so neither reading has to be inferred.
            #
            # The list rather than a bare count because the count alone cannot be acted on: the
            # authoring worklist reads straight off a run. Bounded at a handful of terms, so it is
            # safe in the persisted mart_state ledger alongside `rejection_resolution`.
            "rejections_declared": len(_resolved_any),
            "rejections_unresolved": rejections_unresolved,
        },
        # R3 Pass D (P-D2) — the local-index read, aggregated from the per-need rows. Same
        # presence-is-the-signal contract as `coverage` above: the key exists ONLY when the
        # feature actually ran (the flag is off -> no per-need row carries it -> absent here ->
        # the renderer stays silent rather than printing a fabricated zero).
        #
        # This block is the whole Pass D finding made visible. `injected: 0` reached the per-need
        # row and the persisted ledger from the day the local index shipped, and rendered
        # NOWHERE — so the local path was inert on the control profile for a full round and no
        # report a reviewer read could say so. The counters below split the three causes that
        # were previously one silent zero: no garment key in the need, nothing in the index, or
        # the lane gate discarding rows that existed (`lane_zeroed`).
        **({"shopify_local": _local_rollup(per_need_rows)} if any("shopify_local" in r for r in per_need_rows) else {}),
        # R5 Pass A (Problem 13) — the tier-split read, same presence-is-the-signal contract as
        # `shopify_local` directly above. The Shopify Catalog hybrid is the PRIMARY retrieval
        # engine and shipped without its observability: `stats_summary` has emitted all eight of
        # these since the day it was written, and its only caller anywhere in the tree is
        # `scripts/validate_catalog_hybrid.py`. Nothing on the feed path had ever read it, so two
        # of the three numbers a full validation run was asked to answer — branch_a vs branch_b,
        # and guard drops against the gated rate — were structurally unanswerable off a report.
        # Sixth instance of the render-nowhere class, and this one on the primary engine.
        **({"catalog": catalog} if catalog else {}),
        # R3 Pass E (C1) — the signal-effect read, same presence-is-the-signal contract. The key
        # exists only when at least one need carried one of the three counters, so a config that
        # never reranked and never re-queried renders nothing rather than a fabricated zero.
        #
        # This is the fifth instance of the render-nowhere class Pass D corrected four times, and
        # it landed on the worst possible counter: `gate_open_fallback` is the exact event Problem
        # 4 turns on. It has been emitted since the fallback was written and rendered nowhere, which
        # is why a structural re-admission loop was read for three rounds as signal decay.
        **(
            {"signal_effect": _signal_effect_rollup(per_need_rows)}
            if any(
                k in r for r in per_need_rows for k in ("graph_prefer", "gate_open_fallback", "eliminated_by_rejection")
            )
            else {}
        ),
        "categories": sorted({c["category"] for c in feed}),
        "mean_item_score": round(sum(scores) / len(scores), 4) if scores else None,
        "needs_total": len(needs),
        "needs_covered": sum(1 for r in per_need_rows if r["covered"]),
        # SEARCH calls, not SerpAPI calls — the name predates the retrieval router and is kept
        # because it is persisted in `users.mart_state` and parsed out of report TEXT by
        # `mart_mcp` (a rename is a data + parser change, not a rename). It counts every
        # `search_fn(...)` invocation regardless of which engine backed it, so under
        # EURA_RETRIEVAL_ENGINE=hybrid most of these are SHOPIFY CATALOG calls, not SerpAPI.
        # For the actual engine split read `standalone_meta["catalog"]`
        # (served_by_catalog_tier1 / tier2 / fallback_rate_pct).
        "serp_calls": serp_calls,  # total search calls this feed cost (track over time)
        "link_calls": link_calls,  # board #133: extra Immersive API calls (retailer-link enrichment)
        # R3 Pass B (Step 17): what `link_calls=0` actually MEANS. `links_enabled` is the caller's
        # flag (the harness tool defaults it OFF for cost; prod passes True), `link_resolver` is
        # whether a resolver existed at all (no SerpAPI key -> None), and `tokened_items` is how
        # many finals could have been resolved. Reading link telemetry without these three is what
        # made a cost default look like a dead subsystem.
        "links_enabled": bool(resolve_links),
        "link_resolver": resolver is not None,
        "tokened_items": tokened,
        "queries": all_queries,  # the actual searches Eura fired
        "origins": {
            o: sum(1 for c in feed if c.get("origin") == o)
            for o in ("gap", "affinity", "enhancement")
            if any(c.get("origin") == o for c in feed)
        },
        "feed": [
            {
                "category": c["category"],
                "need": c["need"],
                "origin": c.get("origin"),
                "rationale": c.get("rationale"),
                "score": c["score"],
                **_flat(c["product"]),
            }
            for c in feed
        ],
        # CD Pass C: next-best products per need, for assemble_blend's slot backfill. [] unless
        # `reserve_per_need` was asked for. Never link-resolved here (only promoted ones are).
        "reserves": reserves,
        "per_need": per_need_rows,
        # Present only when an empty need was re-run: which categories, and which came back.
        **({"empty_need_retry": empty_need_retry} if empty_need_retry else {}),
    }
