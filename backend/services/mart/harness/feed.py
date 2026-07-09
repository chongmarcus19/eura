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
from typing import Any

from services.mart.harness import runner
from services.mart.harness.engine import SearchFn, _is_junk_resale
from services.mart.harness.specs import ProductSpec

FEED_MIN = 5
FEED_MAX = 10


def _identity(p: dict[str, Any]) -> tuple[str, str]:
    """Dedup key: the same product can be returned by two different Needs."""
    return ((p.get("title") or "").strip().lower(), (p.get("source") or "").strip().lower())


def _rotate_picks(
    products: list[dict[str, Any]],
    per_need: int,
    exclude: set[tuple[str, str]],
    soft_demote_brands: set[str],
) -> list[dict[str, Any]]:
    """L1 rotation (CD #229): from a need's RANKED candidates pick the top `per_need` NOT in
    `exclude` — the need slot persists, its product rotates. `soft_demote_brands` (prior drop's
    brands) sinks below fresh-brand candidates of equal rank (stable, soft). If EVERY candidate is
    excluded the need yields nothing this drop (the slot stays empty rather than force a windowed
    repeat) — with a real candidate pool + an N-week window that's rare; the window resurfaces the
    product a drop or two later. Both empty -> byte-identical to `products[:per_need]`."""
    if not products:
        return []
    ranked = products
    if soft_demote_brands:
        ranked = sorted(products, key=lambda p: (p.get("brand") or "").strip().lower() in soft_demote_brands)
    if exclude:
        ranked = [p for p in ranked if _identity(p) not in exclude]
    return ranked[:per_need]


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
        # Present only when the retailer link was resolved (board #133) — lets the
        # report show resolved-vs-fallback. None when enrichment was off or fell back.
        "retailer_url": p.get("retailer_url"),
    }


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
    soft_demote_brands: set[str] | None = None,
    max_concurrency: int = 8,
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
    `link_resolver` to inject a fake in tests."""
    per_need_rows: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    all_queries: list[dict[str, Any]] = []  # the actual searches Eura fired (cost + tuning)
    serp_calls = 0
    exclude = exclude or set()
    soft_demote_brands = soft_demote_brands or set()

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
            return await runner.run_spec(need, config, search_fn=search_fn, with_taste=with_taste, judge_fn=judge_fn)

    results = await asyncio.gather(*[_run(need) for need in needs])

    for need, res in zip(needs, results):
        picks = _rotate_picks(res["products"], per_need, exclude, soft_demote_brands)
        counters = res.get("counters") or {}
        fired = counters.get("queries") or []
        serp_calls += counters.get("search_calls", 0)
        for q in fired:
            all_queries.append({"need": need.spec_id, "category": need.category, **q})
        # Diagnostics (board #107): the budget ceiling + selected/eliminated brands the
        # gate computed, and how many items each post-fetch floor dropped — so the report
        # can show WHY a Need's brands were chosen, not just the resulting items.
        gate = counters.get("brand_gate") or {}
        floors = {
            k: counters[k]["dropped"]
            for k in ("constraint_filter", "legitimacy_filter", "knowledge_filter", "gender_filter")
            if counters.get(k, {}).get("dropped")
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
                "serp_calls": counters.get("search_calls", 0),
                "fired_queries": [q.get("query") for q in fired],
                "ceiling": gate.get("budget_ceiling"),
                "ceiling_source": gate.get("ceiling_source"),
                "selected_brands": gate.get("ranked") or [{"brand": b} for b in (gate.get("selected") or [])],
                "eliminated_by_ceiling": gate.get("eliminated_by_ceiling") or [],
                "substitutions": gate.get("substitutions") or [],
                "floors": floors,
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
    candidates = non_resale if non_resale else candidates
    seen: set[tuple[str, str]] = set()
    per_cat: dict[str, int] = {}
    feed: list[dict[str, Any]] = []
    for c in candidates:
        pid = _identity(c["product"])
        if pid in seen or per_cat.get(c["category"], 0) >= max_per_category:
            continue
        if len(feed) >= max_size:
            break
        seen.add(pid)
        per_cat[c["category"]] = per_cat.get(c["category"], 0) + 1
        feed.append(c)

    # Board #133: resolve real retailer links (+ footwear thumbnails) on ONLY the
    # final assembled items. Post-select decoration — selection/scoring already done
    # above, so this never touches the gate measurement. Token-gated + graceful.
    link_calls = 0
    if resolve_links and feed:
        from services.mart.retailer_links import default_link_resolver, resolve_retailer_links

        final_products = []
        for c in feed:
            prod = c["product"]
            prod.setdefault("category", c["category"])  # for the footwear heuristic
            final_products.append(prod)
        resolver = link_resolver or default_link_resolver()
        if resolver:
            # one Immersive Product API call per tokened final item — the added cost.
            link_calls = sum(1 for p in final_products if (p.get("immersive_token") or "").strip())
            await resolve_retailer_links(final_products, resolver=resolver)

    scores = [c["score"] for c in feed if c["score"] is not None]
    return {
        "size": len(feed),
        "thin": len(feed) < FEED_MIN,  # coverage-gap signal (per board #45)
        "categories": sorted({c["category"] for c in feed}),
        "mean_item_score": round(sum(scores) / len(scores), 4) if scores else None,
        "needs_total": len(needs),
        "needs_covered": sum(1 for r in per_need_rows if r["covered"]),
        "serp_calls": serp_calls,  # SerpAPI search calls this feed cost (track over time)
        "link_calls": link_calls,  # board #133: extra Immersive API calls (retailer-link enrichment)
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
        "per_need": per_need_rows,
    }
