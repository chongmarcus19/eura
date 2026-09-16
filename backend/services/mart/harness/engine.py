"""Engine — runs a ProductSpec through Mart's real search path under a named
EngineConfig, returning normalized Product rows.

The EngineConfig abstraction is what makes the harness's headline use case (A/B
the engine) possible: the SAME spec runs through different configs and the grader
compares deltas. Phase 1 ships exactly one real config — RAW_SERPAPI, the current
engine as-is — which becomes the baseline. The W1 refinements (brand-gate, taste
rerank, affiliate wrap) are scaffolded here as config flags but GUARDED: enabling
one before Phase 3 implements it raises, so no one can A/B a stage that doesn't
exist yet.

Tap point: services.mart.search_service.SearchService.search_products — the actual
engine W1 modifies, NOT the closet-gap /mart/feed wrapper (out of scope per the
harness spec). The search call is injectable so the deterministic grader and the
pipeline can be unit-tested without a network.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from services.fashion.rejection_lexicon import rejected_names
from services.mart.audience import drop_age_items
from services.mart.harness.domains import (
    NO_NUMBER_WIDENING,
    ORDINARY_ENGLISH_NAMES,
    _alnum_phrase,
    _matches_name_set,
    classify_domain,
    classify_source,
    domain_of,
    is_known_dropship,
    is_thin_storefront,
    matches_attribute,
    normalize_tokens,
    parse_price,
)

logger = logging.getLogger(__name__)

# A search function: (query, brands, max_results, start, max_price=None) -> raw rows.
# max_price is an optional budget cap honored at the source. Defaults to the real
# SearchService; tests inject a fake. (Callers pass max_price as a keyword.)
SearchFn = Callable[..., "list[dict[str, Any]]"]


@dataclass
class Product:
    """A single normalized search result. Mirrors SearchService._parse_product
    output plus a parsed price and a source domain."""

    product_id: str
    title: str
    brand: str
    raw_price: str
    price_amount: float | None
    price_currency: str | None
    image_url: str
    product_url: str
    source: str  # raw merchant string from SerpAPI (e.g. "Nike", "nordstrom.com")
    domain: str  # parsed host of product_url (may be the Google Shopping host)
    image_urls: list[str] = field(default_factory=list)
    # R3 Pass E: the bucketed taste tier this candidate sorted at, stamped by
    # `_apply_taste_sourcing`. Carried so `feed._rotate_picks` can exempt a strongly-scored brand
    # from the prior-drop demote — that boolean outranks the engine's whole sort, so without a
    # stamp the rotation caps the score model at alternating drops. 0 when no scores were present,
    # which is every non-Mart caller.
    taste_tier: int = 0
    rating: float | None = None
    reviews: int | None = None
    # Structured attribute chips from Google Shopping (e.g. ["Black", "Cotton"]) — board
    # #163. Color frequently lives here when the title omits it; the look resolver scores
    # palette on these + the title. Empty on mock/fixture data.
    extensions: list[str] = field(default_factory=list)
    # Immersive Product API token (board #133) — carried through so the post-select
    # retailer-link enrichment can resolve the real store URL. Empty on mock/fixture
    # data, which is exactly what makes enrichment a no-op offline.
    immersive_token: str = ""
    # Pre-resolved destination URL. SerpAPI leaves this None and the post-select enrichment
    # fills it; local (Shopify) products carry their direct brand URL here at emit
    # (row_to_feed_dict) since `url` IS the destination — so the frontend reads one field
    # across both sources instead of special-casing local (CD board id 28, F2 mirror).
    retailer_url: str | None = None
    # Retrieval provenance. Branch B puts BOTH engines into a single need's pool, so without
    # this a graded-bad product cannot be attributed to an engine, and max_per_brand now spans
    # two brand-attribution mechanisms that work completely differently (Catalog's structural
    # shop-GID gate versus SerpAPI's title substring match).
    #
    # These three live on the dataclass rather than only on the raw dict because `from_raw`
    # reads a FIXED field list — anything not named here is silently discarded at this
    # boundary. The retrieval contract test asserts both engines EMIT them; that test passed
    # while the feed still showed engine=None on every row, because the drop happens one layer
    # below where it looks. Named here, they survive to the feed and the reports.
    engine: str = ""
    seller_domain: str = ""
    need_category: str | None = None
    # R5 Pass E (Marcus, board id 74) — which Catalog tier served this row: 1 gated, 2 ungated,
    # None for SerpAPI. Named HERE for the reason the three fields above are: `from_raw` reads a
    # FIXED field list, so a key it does not name is silently discarded at this boundary and
    # `resolve_brand` would see None on every row and exempt nothing.
    catalog_tier: int | None = None

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> Product:
        amount, currency = parse_price(raw.get("price"))
        product_url = raw.get("product_url", "") or ""
        return cls(
            product_id=str(raw.get("product_id", "")),
            title=raw.get("title", "") or "",
            brand=raw.get("brand", "") or "",
            raw_price=str(raw.get("price", "") or ""),
            price_amount=amount,
            # Fall back to SerpAPI's declared currency field, then the symbol parse.
            price_currency=(raw.get("currency") or currency),
            image_url=raw.get("image_url", "") or "",
            image_urls=list(raw.get("image_urls") or []),
            product_url=product_url,
            source=raw.get("source", "") or "",
            domain=domain_of(product_url),
            rating=raw.get("rating"),
            reviews=raw.get("reviews"),
            extensions=list(raw.get("extensions") or []),
            immersive_token=raw.get("immersive_token", "") or "",
            retailer_url=raw.get("retailer_url"),
            engine=raw.get("engine", "") or "",
            seller_domain=raw.get("seller_domain", "") or "",
            need_category=raw.get("need_category"),
            catalog_tier=raw.get("catalog_tier"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "product_id": self.product_id,
            "title": self.title,
            "brand": self.brand,
            "price": self.raw_price,
            "price_amount": self.price_amount,
            "price_currency": self.price_currency,
            "image_url": self.image_url,
            "image_urls": self.image_urls,
            "product_url": self.product_url,
            "source": self.source,
            "domain": self.domain,
            "rating": self.rating,
            "reviews": self.reviews,
            "extensions": self.extensions,
            "immersive_token": self.immersive_token,
            "retailer_url": self.retailer_url,
            "taste_tier": self.taste_tier,
            "engine": self.engine,
            "seller_domain": self.seller_domain,
            "need_category": self.need_category,
            "catalog_tier": self.catalog_tier,
        }


@dataclass
class EngineConfig:
    """A named engine configuration. Phase-3 flags default off and are guarded."""

    name: str
    max_results: int = 10
    brand_gate: bool = False  # W1.1 — bias the query to selected brand-graph slugs
    constraint_filter: bool = False  # W1.1b — post-fetch drop of over-budget/off-color items
    legitimacy_filter: bool = False  # W1.1c — post-fetch drop of scam/junk sources (the floor)
    brand_match: bool = False  # W1.1d — enforce steered brands; floor-fallback when they don't come back
    budget_cap: bool = False  # W1.2b — cap the SEARCH at the budget (live prices, google_shopping max_price)
    knowledge_rules: bool = False  # board #88 — shape query + drop results from knowledge-layer fit rules
    budget_substitution: bool = (
        False  # board #114 — over-budget on-taste brand -> its value counterpart (cut-or-substitute)
    )
    # CD Pass D (D1) — symmetric fit guard: drop results whose title names a cut contradicting
    # the one the query asked for (the LOOSE side too, not just the trend rules' tight side).
    # Reads `fit_default`, which only exists under knowledge_rules, so it's a no-op without it.
    # Flagged separately so `brand_gate_filtered_nofitguard` can roll it back on its own.
    fit_guard: bool = False
    # CD Pass D (D2) — lane purity: rank brands by the SHARE of their distinctiveness that is
    # on the user's lane, instead of by total tag mass (which rewarded breadth), plus a
    # backfilled zero-fit floor. Changes which brands make the max_brands cut — the only part
    # of the OR-list that has any search effect. OFF until the mandatory A/B.
    lane_purity: bool = False
    # CD #207 P0-A/P0-C (board #207) — post-fetch taste-aware sourcing: REORDER the results
    # graph-brand-FIRST (open web backfills), DEMOTE items on an `away` taste direction, and
    # hard-DROP explicitly rejected brands. Reads the user's mart signals off
    # spec.user_context['mart_signals'] (absent -> graph-first reorder only, no taste effect).
    # The proactive mart feed sources from the curated graph; the gate only BIASED the query,
    # it never preferred graph brands in the RESULTS — this does.
    graph_prefer: bool = False
    # CD #233 item 1 — source-quality stage: floor-backed DROP of pure-P2P resale
    # (Poshmark/eBay/Grailed) + retailer-rank demote of factory/outlet + mixed marketplaces.
    # Gated like graph_prefer so the frozen A/B configs (brand_gate_filtered, raw_serpapi,
    # ..._budget) stay byte-identical — only brand_gate_filtered_sourced (the mart feed) sets
    # it; the shop + look paths invoke `_apply_source_quality` directly, off their own flags.
    source_quality: bool = False
    # R4 Pass A (8c) — audience AGE hard-drop. `_apply_gender_filter` is the only audience
    # removal this engine has and it carries no age dimension, so a Timberland Pre-School Field
    # Boot cleared every gate and served into an adult men's feed (CD board #31, Dev wk4). The
    # rule itself lives in `services.mart.audience`, shared with the conversational shop path.
    #
    # Gated for exactly the reason `source_quality` is: the frozen A/B configs (brand_gate_filtered,
    # raw_serpapi, ..._budget) must stay byte-identical, and `brand_gate_filtered` is ALSO the
    # coaching shop config — which applies the same drop itself, one layer up in recommend.py. Only
    # the mart-feed configs set this.
    audience_age: bool = False
    # R4 Pass A (7a) — Marcus's ruling on the low_credibility policy question. The question was
    # whether "blocked" means moving SHEIN to a junk tier or accepting the ratified demote. Neither:
    # the SEMANTICS become config-conditional. low_credibility keeps demote-and-keep in the base
    # config, so nothing ratified is contradicted; the shipping config just has a higher floor.
    # Same gating discipline as `source_quality` — the frozen A/B configs stay byte-identical.
    drop_low_credibility: bool = False
    rerank: bool = False  # Phase 3 / W1.2 — taste-rerank pass
    affiliate_wrap: bool = False  # Phase 3 / W1.3 — Skimlinks/Sovrn wrapping
    # Append the knowledge rule's fit hint ("straight fit") to the search string. The shop path
    # turns it off when the user NAMED a brand: brand + fit hint is a near-zero-result query,
    # and SerpAPI's zero-result searches are its slowest. Excludes and the fit guard still run.
    # Not in describe(): every registered config keeps the default, so fixtures are unchanged.
    fit_query_hint: bool = True

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "max_results": self.max_results,
            "brand_gate": self.brand_gate,
            "constraint_filter": self.constraint_filter,
            "legitimacy_filter": self.legitimacy_filter,
            "brand_match": self.brand_match,
            "budget_cap": self.budget_cap,
            "knowledge_rules": self.knowledge_rules,
            "budget_substitution": self.budget_substitution,
            "fit_guard": self.fit_guard,
            "lane_purity": self.lane_purity,
            "graph_prefer": self.graph_prefer,
            "source_quality": self.source_quality,
            "rerank": self.rerank,
            "affiliate_wrap": self.affiliate_wrap,
        }


# Named configs the MCP / runner can select by string. raw_serpapi is the Phase 1
# baseline and stays the default. brand_gate is the W1.1 selection ranker (vouched
# intent only; open intent bypasses to identical raw behavior). brand_gate_filtered
# is the SHIP config: gate + post-fetch constraint pass (W1.1b) + gender construction
# + knowledge-layer fit rules (board #103) + budget substitution (board #121).
# rerank/affiliate_wrap remain Phase 3 and guarded.
ENGINE_CONFIGS: dict[str, EngineConfig] = {
    "raw_serpapi": EngineConfig(name="raw_serpapi"),
    "brand_gate": EngineConfig(name="brand_gate", brand_gate=True),
    # SHIP config (board #103 + #121): brand gate + per-product constraint filter +
    # knowledge-layer fit rules + budget substitution. knowledge_rules ALSO makes
    # need-generation rule-aware (mart_mcp _run_feed reads it off the resolved config), so
    # the whole pipeline — generation AND search — flips on one flag. budget_substitution
    # (board #114) routes an over-budget on-taste brand DOWN to its value counterpart;
    # promoted to ship after the Theo A/B (board #121: substitution fired correctly across
    # lanes with the all-104 edges, item quality 0.85->0.87, no-harm elsewhere).
    "brand_gate_filtered": EngineConfig(
        name="brand_gate_filtered",
        brand_gate=True,
        constraint_filter=True,
        knowledge_rules=True,
        budget_substitution=True,
        fit_guard=True,  # CD Pass D (D1)
    ),
    # Rollback / regression baseline for the fit guard (CD Pass D): ship minus fit_guard.
    # Same role `brand_gate_filtered_norules` plays for knowledge_rules and `_nosub` for
    # substitution — point here to roll D1 back, or to re-measure the guard's lift.
    "brand_gate_filtered_nofitguard": EngineConfig(
        name="brand_gate_filtered_nofitguard",
        brand_gate=True,
        constraint_filter=True,
        knowledge_rules=True,
        budget_substitution=True,
    ),
    # Rollback / debug baseline (board #103): the pre-rules ship config (gate + filter,
    # NO knowledge_rules). Roll the fit rules back by pointing at this; it also stays the
    # frozen gate-vs-raw baseline whose recorded fixtures predate query-shaping, so the
    # locked +0.083/+0.075 stays measurable without a billable re-record.
    "brand_gate_filtered_norules": EngineConfig(
        name="brand_gate_filtered_norules", brand_gate=True, constraint_filter=True
    ),
    # W1.1d — brand_gate_filtered + brand-match: enforce the steered brands, and when
    # too few come back (thin cell) fall back to an honest open-web requery.
    "brand_gate_matched": EngineConfig(
        name="brand_gate_matched", brand_gate=True, constraint_filter=True, brand_match=True
    ),
    # W1.2b — brand_gate_filtered + source-side budget cap: constrain the search to
    # in-budget items at the source (live prices), targeting the knitwear regression.
    "brand_gate_budget": EngineConfig(
        name="brand_gate_budget", brand_gate=True, constraint_filter=True, budget_cap=True
    ),
    # Look-resolution ship config (board #160, Fix 3): the full ship engine
    # (brand_gate_filtered = gate + constraint_filter + knowledge_rules +
    # budget_substitution) PLUS budget_cap, so a look role's price ceiling is enforced at
    # the SOURCE. Distinct from brand_gate_budget, which would DROP knowledge_rules and
    # budget_substitution — and substitution is exactly the over-budget-on-taste -> value
    # counterpart routing the taste!=budget look case needs. So looks keep all ship
    # behavior and add the cap.
    "brand_gate_filtered_budget": EngineConfig(
        name="brand_gate_filtered_budget",
        brand_gate=True,
        constraint_filter=True,
        knowledge_rules=True,
        budget_substitution=True,
        fit_guard=True,  # CD Pass D (D1)
        budget_cap=True,
    ),
    # Rollback / regression baseline for substitution (board #121): the PRE-substitution
    # ship config (gate + filter + knowledge_rules, NO budget_substitution). The old
    # `brand_gate_filtered` — point here to roll substitution back, or to re-measure the
    # substitution lift (ship vs this). `brand_gate_filtered_substitution` was REMOVED
    # (it is now identical to ship); a call with that name errors, same as the #244
    # `brand_gate_filtered_rules` removal.
    "brand_gate_filtered_nosub": EngineConfig(
        name="brand_gate_filtered_nosub", brand_gate=True, constraint_filter=True, knowledge_rules=True
    ),
    # MART-FEED ship config (CD #207 P0-A/P0-C): the full ship engine PLUS graph_prefer —
    # the proactive feed sources from the curated graph FIRST (open web backfills), demotes
    # `away` taste directions, and drops explicitly-rejected brands. Distinct from plain
    # `brand_gate_filtered` so the COACHING conversational-shop path (recommend.py) and the
    # frozen gate-vs-raw A/B measurement keep their exact behavior — only the mart feed
    # (build_blended_feed / the Mart object) points here.
    "brand_gate_filtered_sourced": EngineConfig(
        name="brand_gate_filtered_sourced",
        brand_gate=True,
        constraint_filter=True,
        knowledge_rules=True,
        budget_substitution=True,
        fit_guard=True,  # CD Pass D (D1)
        graph_prefer=True,
        source_quality=True,  # CD #233: floor-drop resale before the graph_prefer reorder
        audience_age=True,  # R4 Pass A (8c): the feed had no age dimension at all
        drop_low_credibility=True,  # R4 Pass A (7a): Marcus's ruling — SHEIN never reaches the shelf
    ),
    # MART-FEED SHIP CONFIG since 2026-09-16: `brand_gate_filtered_sourced` PLUS the source-level
    # budget cap. Every need carries a ceiling, and an uncapped search spent itself above it: a $150
    # knitwear need fetched 12 products at $188-$295 and the post-fetch filter dropped all 12, while
    # in-budget merino crewnecks existed one filter away. Registered separately because the name
    # above is a frozen A/B arm whose recorded baselines must not move.
    "brand_gate_filtered_sourced_capped": EngineConfig(
        name="brand_gate_filtered_sourced_capped",
        brand_gate=True,
        constraint_filter=True,
        knowledge_rules=True,
        budget_substitution=True,
        fit_guard=True,
        graph_prefer=True,
        source_quality=True,
        audience_age=True,
        drop_low_credibility=True,
        budget_cap=True,
    ),
    # CD Pass D (D2) — the A/B arm for lane purity, against `brand_gate_filtered_sourced`
    # (the mart-feed ship config) on the four control personas. lane_purity changes brand
    # SELECTION for every persona x category, so it stays out of ship until that A/B runs.
    # Promote by setting lane_purity=True on `brand_gate_filtered_sourced` above.
    "brand_gate_filtered_sourced_purity": EngineConfig(
        name="brand_gate_filtered_sourced_purity",
        brand_gate=True,
        constraint_filter=True,
        knowledge_rules=True,
        budget_substitution=True,
        fit_guard=True,
        lane_purity=True,
        graph_prefer=True,
        source_quality=True,
        audience_age=True,  # tracks the ship config it A/Bs against
        drop_low_credibility=True,  # tracks the ship config it A/Bs against
    ),
}


def resolve_config(config: str | EngineConfig | dict[str, Any]) -> EngineConfig:
    """Accept a registered name, an EngineConfig, or a dict from an MCP caller."""
    if isinstance(config, EngineConfig):
        return config
    if isinstance(config, str):
        if config not in ENGINE_CONFIGS:
            raise ValueError(f"Unknown engine config {config!r}. Available: {sorted(ENGINE_CONFIGS)}")
        return ENGINE_CONFIGS[config]
    if isinstance(config, dict):
        name = config.get("name", "custom")
        known = {
            "name",
            "max_results",
            "brand_gate",
            "constraint_filter",
            "legitimacy_filter",
            "brand_match",
            "budget_cap",
            "knowledge_rules",
            "budget_substitution",
            "fit_guard",
            "lane_purity",
            "graph_prefer",
            "source_quality",
            "rerank",
            "affiliate_wrap",
        }
        unknown = set(config) - known
        if unknown:
            raise ValueError(f"Unknown EngineConfig fields: {sorted(unknown)}")
        return EngineConfig(**{**config, "name": name})
    raise TypeError(f"config must be str | EngineConfig | dict, got {type(config).__name__}")


def _guard_unimplemented(cfg: EngineConfig) -> None:
    """rerank / affiliate_wrap are Phase 3 and not built yet — refuse to silently
    no-op them, so an A/B can never compare against a stage that doesn't exist.
    brand_gate is implemented (W1.1) and intentionally NOT guarded."""
    enabled = [n for n in ("rerank", "affiliate_wrap") if getattr(cfg, n)]
    if enabled:
        raise NotImplementedError(
            f"EngineConfig {cfg.name!r} enables {enabled}, not implemented until Phase 3 (W1). "
            "Phase 1 ships raw_serpapi + brand_gate."
        )


def _build_query(
    spec: Any, cfg: EngineConfig, *, counters: dict[str, Any] | None = None, gender: str | None = None
) -> tuple[str, list[str] | None, bool]:
    """Map a spec to (query, brands, apply_floor) for the search call.

    raw_serpapi: pass the query through, no brand constraint.
    brand_gate: per-category gate_mode (see brand_graph_schema) — `steer` selects
    category-appropriate graph brands and biases the call toward them; `floor` keeps
    the raw query (open-web breadth) but flags the budget/color floor; `none` and
    open intent bypass to identical raw behavior. A steer category with no graph
    coverage falls through to an open-web requery (no off-category brands). The
    selection trace is stashed in counters['brand_gate']; `apply_floor` tells the
    caller to run the constraint filter even when cfg.constraint_filter is off.

    `gender` (board 26 piece 2) is the RESOLVED per-query gender, handed down so the gate filters
    the brand pool with the same value the search filters product with. It is passed, never
    re-derived: `resolve_query_gender` runs immediately above this call and owns the decision, and
    a second derivation here would disagree with it on the fluid case by construction. Omitted ->
    the gate falls back to the account gender, which is what every direct caller and test gets."""
    if not cfg.brand_gate:
        return spec.query, None, False
    from services.mart.harness.brand_gate import plan_brand_gate_query

    query, brands, debug = plan_brand_gate_query(
        spec, substitute=cfg.budget_substitution, lane_purity=cfg.lane_purity, gender=gender
    )
    if counters is not None:
        counters["brand_gate"] = debug
    return query, brands, bool(debug.get("apply_floor"))


def _search_brand_names(brands: list[str] | None) -> list[str] | None:
    """Graph slugs -> the names a search engine can actually match — R5 Pass F (symptom 3).

    One name per brand, preferring `full_name` and falling back to the slug with underscores turned
    into spaces, so a brand missing from the graph still reaches the query as words rather than as a
    token no merchant uses. Order and length are preserved: the OR-filter's membership is what
    reaches SerpAPI, and this changes how each member is SPELLED, not who they are.

    Returns the input unchanged when there is nothing to expand, so every caller without a brand
    steer is byte-identical.
    """
    if not brands:
        return brands
    graph = _safe_graph()
    out: list[str] = []
    for slug in brands:
        rec = (getattr(graph, "brands", {}) or {}).get(str(slug)) if graph is not None else None
        name = str((rec or {}).get("full_name") or "").strip()
        out.append(name or str(slug).replace("_", " ").strip())
    return out


def _call_search(
    search_fn: SearchFn,
    query: str,
    brands: list[str] | None,
    max_results: int,
    start: int,
    max_price: float | None,
    spec: Any = None,
    *,
    widening: bool = False,
    gender: str | None = None,
) -> list[dict[str, Any]]:
    """Invoke `search_fn`, passing `need_category` ONLY to engines that advertise it.

    The Catalog engine needs the need's category to pick a taxonomy filter and to stamp
    results. But `default_search_fn`, every frozen fixture, every recorded fake and every
    test double has the five-argument signature and would raise TypeError on an extra kwarg.

    So it is OPT-IN via an attribute the retrieval factory sets, rather than a try/except
    on TypeError — which would silently swallow a genuine TypeError raised from INSIDE a
    search_fn and turn a real bug into a silent empty result set.

    `widening` (BGX) marks the SECOND call inside one need — the open requery below, fired
    because the gated pool came back too thin. It rides the SAME opt-in discipline as
    `need_category` and for the same reason: only the Catalog retriever has anything to do
    with it, and a search_fn that does not advertise it must keep the five-argument call
    exactly. What it buys is on the retriever side (it must not count a deliberate widening
    as a coverage failure), but it has to be told, because the retriever cannot tell a
    second call apart from a first one.

    `gender` (board 26/27) rides the same opt-in for the third time, and it is the RESOLVED
    per-query value the caller already computed — never re-derived here. `resolve_query_gender`
    owns that decision (a woman asking for a "men's crewneck" gets men's), and deriving it a
    second time at this seam would be two readers for one question, which is the defect class
    this thread has spent itself on. What it buys is the Catalog `Target gender` filter; SerpAPI
    is unaffected because its gender is already in the query text via `_gender_query`.
    """
    # R5 PASS F (symptom 3) — SEND THE BRAND'S NAME, NOT ITS SLUG.
    #
    # `select_brands` returns graph slugs and `search_service` interpolates them verbatim as
    # `"carhartt_wip" OR "buck_mason" OR ...`. OBSERVED at board id 44: that string reached a
    # user-clickable Google URL on Cole's drop, because the card link on an unresolved item IS the
    # query the engine was handed. There is no separate render path to fix — one string, two
    # symptoms.
    #
    # THE ASYMMETRY IS THE ARGUMENT. `_brand_match_strings` already expands a slug to full_name plus
    # aliases, and its docstring says why: those are the "normalized names a RESULT must contain to
    # count as from this brand". The system knows a slug is not the brand's name. It knew it only on
    # the POST-fetch side, because a miss there was visible (a product failed to match) while a miss
    # here is silent — a query that returns products looks successful whatever it asked for.
    #
    # EXPANDED HERE AND NOT AT THE RETURN, deliberately. `select_brands`' slug list has two other
    # consumers — `_brand_match`, which keys on slugs, and the report's `selected_brands` — and
    # changing the return type would break both for a problem that belongs to the search boundary.
    sent = _search_brand_names(brands)
    if getattr(search_fn, "accepts_need_category", False):
        extra: dict[str, Any] = {}
        # Two independent opt-ins, checked separately. A retriever that knows about categories
        # but not about widening still gets the category — the alternative (one combined flag)
        # would make a half-migrated seam silently drop the field that already worked.
        if widening and getattr(search_fn, "accepts_widening", False):
            extra["widening"] = True
        if gender and getattr(search_fn, "accepts_gender", False):
            extra["gender"] = gender
        return search_fn(
            query,
            sent,
            max_results,
            start,
            max_price=max_price,
            need_category=(getattr(spec, "category", "") or None),
            **extra,
        )
    return search_fn(query, sent, max_results, start, max_price=max_price)


def _stage_counter(before: list[Product], after: list[Product]) -> dict[str, Any]:
    """Per-stage diagnostics: the before/after/dropped counts every stage already
    reported, plus WHICH titles the stage dropped (CD Pass D, D0). The titles are what
    make a precision miss diagnosable — a count says "one item was dropped", the title
    says "the baggy trouser survived and the straight one didn't".

    Identity is the Product object, not product_id: every filter returns a subset of the
    same objects (never copies), and mock/fixture rows carry an empty product_id."""
    kept = {id(p) for p in after}
    dropped = [p for p in before if id(p) not in kept]
    return {
        "before": len(before),
        "after": len(after),
        "dropped": len(dropped),
        "dropped_titles": [p.title for p in dropped],
    }


def price_uncomparable(p: Product, constraints: dict[str, Any]) -> bool:
    """True when a BUDGET is stated and this product's price cannot honestly be compared to it.

    R5 Pass C, board id 18 Ruling on the currency bug. The old rule was that an uncomparable
    currency is NOT a violation, and as a statement about comparison that is right — £87 against a
    $280 ceiling genuinely is not a comparison. What was wrong is where "cannot compare" resolved
    to: it resolved to ADMIT, and so the budget check was skipped for every non-USD row in the
    system.

    MEASURED. `need_generator` stamps `constraints={"currency": "USD"}` on every feed need, and
    `catalog_mapper` carries the seller's real currency onto the row. So:

        price_amount=34976.0  price_currency=INR   budget_max=280  currency=USD  -> violates False

    which is how "Men's Polished Leather Chelsea Boots" at a rendered 34976.00 was served to a
    profile whose whole identity is investment dressing at a controlled ceiling, on a need whose
    row reads ceiling 280.0 explicit, floors {constraint_filter: 5}. Marcus's Italian Shoes Company
    card at 52798.40 is the same defect. Both are INR minor units read as USD.

    IT WAS NEVER ONLY THE ABSURD ONES. Cordners at 87.00 GBP is a sensible price for the product
    and it bypassed the ceiling by the identical route. Magnitude had nothing to do with it.

    Kept as its OWN predicate rather than folded into `_violates_constraints`, because the two
    answer different questions and the backfill needs to ask this one separately: a violation may
    be re-admitted inside `_BACKFILL_CEILING_MULTIPLE`, and an uncomparable price cannot be
    compared to that cap either. Marking it a violation alone would have closed the hole for
    34976 (which fails 2x280) and left it open for 87 (which passes). Same bug, quieter.

    THIS REACHES THE CONVERSATIONAL SHOP PATH TOO, not only the feed, and that is intended rather
    than incidental. `recommend.py` sets `budget_max` AND `currency` together and only when the
    user actually stated a budget, so a non-USD result is excluded there on exactly the same
    reasoning — a price we cannot compare to the number he gave us is not a price we can promise
    him. Where he states no budget, nothing changes on either path.
    """
    if constraints.get("budget_max") is None or p.price_amount is None:
        return False
    spec_cur = (constraints.get("currency") or "").upper() or None
    return bool(spec_cur and p.price_currency and spec_cur != p.price_currency.upper())


def _violates_constraints(p: Product, constraints: dict[str, Any]) -> bool:
    """True if a product fails a checkable hard constraint (color / budget). Mirrors
    grader._check_constraints so the filter moves the constraint axis: 'unknown'
    (a missing price) is NOT a violation — only a real over-budget or wrong-color item is.

    R5 Pass C: an UNCOMPARABLE currency is now a violation rather than a pass. See
    `price_uncomparable` for why, and `_apply_constraint_filter` for the exclusion that follows.
    A missing price keeps its existing treatment, unchanged."""
    color = constraints.get("color")
    if color and normalize_tokens(color) not in normalize_tokens(p.title):
        return True
    if price_uncomparable(p, constraints):
        return True
    budget = constraints.get("budget_max")
    return budget is not None and p.price_amount is not None and p.price_amount > float(budget)


# R4 Pass B (Issue 1, Marcus's ruling). How far past a stated ceiling the constraint backfill may
# reach before the need ships short instead. 2x is the founder's line: "$600 on a $300 budget is
# aspirational, $1,195 is a different customer."
_BACKFILL_CEILING_MULTIPLE = 2.0


def _backfill_price_cap(budget_max: Any, *, source: Any = None) -> float | None:
    """The absolute price the constraint backfill may not exceed, or None when no usable budget was
    stated (in which case the backfill is uncapped, exactly as before).

    Defensive about the input because `budget_max` reaches here from `resolve_budget_ceiling` on the
    feed path but from a caller-supplied `constraints` dict on every other path, and a string or a
    zero must degrade to "no cap" rather than to a cap of 0.0 that would empty every backfill.

    R5 PASS F (4a) — A USER-STATED CEILING IS NOT STRETCHED. `source` is
    `constraints["budget_ceiling_source"]`, and `user_stated` takes a multiple of 1.0.

    THE 2x RULING WAS ABOUT A BAND, NOT ABOUT A NUMBER A PERSON SAID. Marcus's line at R4 Pass B is
    quoted in `_apply_constraint_filter` below: "$600 against a $300 budget is aspirational and is
    the stretch this backfill exists to allow". That $300 is a COLD-START BAND — a figure the system
    inferred — and stretching an inference is reasonable. "Nothing over a hundred dollars" is the
    user's own number, and stretching it to $200 is the precise thing they asked not to happen.

    MEASURED, and this is why it is a defect rather than a preference. CD's F2 probe on Cole stated a
    $100 ceiling and was served $125, then $120, $135 and $155 on the next drop — every one of them
    inside 2 x 100, and one of them on the ask drop itself. The pool was thin on all three drops
    (standalone 5, 4, 4 against target 7), and a thin pool is exactly the condition that fires the
    backfill, so the relaxation ran routinely rather than exceptionally.

    IT WAS PREDICTED. `looks_resolver` carries an ASSUMPTION RECORDED at CD's ask: the backfill "is
    safe at today's pool depths… If a later change thins the candidate pool — Pass C's source
    tiering is the live candidate — `ok` reaches 3 less often and this backfill fires more often.
    Revisit here." The trigger fired. This is that revisit.

    Beyond the cap the need SHIPS SHORT, which is the M1 principle `_apply_constraint_filter` already
    invokes: an empty slot is a coverage gap, an unaffordable pick is a trust failure, and they are
    not on the same scale. A pick the user explicitly ruled out is the second kind."""
    try:
        cap = float(budget_max)
    except (TypeError, ValueError):
        return None
    if cap <= 0:
        return None
    multiple = 1.0 if str(source or "").strip().lower() == "user_stated" else _BACKFILL_CEILING_MULTIPLE
    return cap * multiple


def _apply_constraint_filter(
    products: list[Product], spec: Any, *, min_results: int = 3, counters: dict[str, Any] | None = None
) -> list[Product]:
    """Post-fetch pass (W1.1b): the gate biases toward a BRAND but the items it
    returns can be over the user's stated budget (it filtered on the brand's ENTRY
    price, not the item's). Drop the over-budget / off-color items so a stated budget
    is a hard line — but never to an empty feed: if too few in-budget items remain,
    backfill with the CHEAPEST violations so the user still sees the closest pick.

    R4 Pass B (hybrid validation, Issue 1). The backfill was UNCAPPED, so "the closest pick" could
    be arbitrarily far away. OBSERVED: a $1,195 Drake's blazer served on an `accessible` tier whose
    cold-start ceiling for that category is $300. The filter fired correctly and then handed the
    slot back to the most expensive thing in the room, because cheapest-of-the-violations is only a
    relative rule — with nothing in budget and nothing near it, the cheapest violation is still four
    times the ceiling.

    Marcus's ruling: cap the backfill at `_BACKFILL_CEILING_MULTIPLE` x the ceiling. $600 against a
    $300 budget is aspirational and is the stretch this backfill exists to allow; $1,195 is a
    different customer. Beyond the cap the need SHIPS SHORT — the same M1 principle already applied
    at `_apply_taste_sourcing` and at `_apply_gender_filter`, and for the same reason: an empty slot
    is a coverage gap, an unaffordable pick is a trust failure, and they are not on the same scale.

    THE CAP IS ON PRICE, WHATEVER THE VIOLATION WAS. `_violates_constraints` covers colour as well
    as budget, but the question the cap asks is not "why is this item here", it is "can this user
    buy it" — and an item at 4x the ceiling is unaffordable whether it arrived off-budget or
    off-palette.

    IT REMOVES ONLY WHAT IT CAN PROVE IS OVER. An unpriced candidate keeps its existing treatment
    (eligible, sorted last behind `float("inf")`). Excluding it was tried and reverted: it is a
    behaviour change wider than the ruling, and it would not even reach the case it was aimed at —
    `_violates_constraints` treats a missing price as NOT a violation by design, so an unpriced item
    lands in `ok` and never sees this backfill at all. The only unpriced rows here are colour
    violations, and their price has nothing to do with why they were rejected.

    With no `budget_max` there is nothing to take a multiple of, so the backfill is unchanged and
    colour-only needs behave exactly as before.
    """
    constraints = spec.constraints or {}
    if not any(constraints.get(k) is not None for k in ("color", "budget_max")):
        return products  # nothing checkable to filter on
    ok = [p for p in products if not _violates_constraints(p, constraints)]
    # R5 Pass C — THE EXCLUSION (board id 18, option (b)), and it has to happen HERE as well as in
    # `_violates_constraints`. The backfill re-admits violations inside `_BACKFILL_CEILING_MULTIPLE`,
    # and an uncomparable price cannot be measured against that cap any more than against the
    # ceiling. Without this, 34976 INR stays out (it fails 2x280) and 87 GBP walks straight back in
    # — the same bug, one stage later and quieter.
    #
    # THE STAMP (option (c)), in the same commit as ruled. This is the number that tells Marcus what
    # the exclusion cost in coverage, and therefore whether an FX table is ever worth building. It
    # counts the population EXCLUDED, not the population uncomparable, because a row that was over
    # budget anyway was never going to serve.
    uncomparable = [p for p in products if price_uncomparable(p, constraints)]
    if uncomparable:
        if counters is not None:
            counters["price_uncomparable"] = {
                "excluded": len(uncomparable),
                "pool": len(products),
                "currencies": sorted({(p.price_currency or "?") for p in uncomparable}),
            }
        logger.info(
            "price_uncomparable: excluded %d of %d candidates (spec %s, currencies %s)",
            len(uncomparable),
            len(products),
            constraints.get("currency"),
            sorted({(p.price_currency or "?") for p in uncomparable}),
        )
    if len(ok) >= min_results:
        return ok
    bad = [p for p in products if _violates_constraints(p, constraints) and not price_uncomparable(p, constraints)]
    cap = _backfill_price_cap(
        constraints.get("budget_max"), source=constraints.get("budget_ceiling_source")
    )  # R5 Pass F (4a)
    if cap is not None:
        affordable = [p for p in bad if p.price_amount is None or p.price_amount <= cap]
        if len(affordable) < len(bad):
            logger.info(
                "constraint_backfill_capped: %d of %d violations above %.0f (%gx ceiling) — shipping short",
                len(bad) - len(affordable),
                len(bad),
                cap,
                _BACKFILL_CEILING_MULTIPLE,
            )
        bad = affordable
    bad.sort(key=lambda p: p.price_amount if p.price_amount is not None else float("inf"))
    return ok + bad[: max(0, min_results - len(ok))]


def _apply_knowledge_filter(
    products: list[Product], exclude_terms: tuple[str, ...], *, min_results: int = 3
) -> list[Product]:
    """Post-fetch pass (board #88): drop results whose title hits a knowledge rule's
    exclude_terms (e.g. a men's straight-default category dropping 'skinny' / 'slim'),
    with a backfill floor so the feed is never emptied if EVERYTHING came back excluded.
    Mirrors the constraint / legitimacy / gender floors."""
    from services.mart.harness.mart_rules import violates_exclude

    if not exclude_terms:
        return products
    ok = [p for p in products if not violates_exclude(p.title, exclude_terms)]
    if len(ok) >= min_results:
        return ok
    bad = [p for p in products if violates_exclude(p.title, exclude_terms)]
    return ok + bad[: max(0, min_results - len(ok))]


def _apply_fit_guard(products: list[Product], fit_default: str, *, min_results: int = 3) -> list[Product]:
    """Post-fetch pass (CD Pass D, D1): drop results whose TITLE names a cut that contradicts
    the cut the QUERY asked for — the loose side as well as the tight side.

    `_apply_knowledge_filter` above can only drop what a trend rule authored into its
    `exclude_terms`, and those lists are all tight-side (skinny/slim/spray-on) because they
    were written against the 2026 skinny problem. So Theo's "straight fit wool trousers"
    query happily returned a *baggy* trouser: in-brand, in-budget, right gender, and no stage
    read the fit word. This closes that, symmetrically, off `fit_default`.

    Contradiction is distance on the `fit_vocab` silhouette axis (tightest -> loosest), so
    ADJACENT cuts survive — a `straight` query keeps a `relaxed` result (a real straight-leg
    trouser is often listed as relaxed) and drops `wide`/`baggy` and `skinny`. Same
    `min_results` backfill floor as its sibling filters: a precision guard must never empty
    a slot."""
    from services.fashion.fit_vocab import contradicts_cut

    ok = [p for p in products if not contradicts_cut(p.title, fit_default)]
    if len(ok) >= min_results:
        return ok
    bad = [p for p in products if contradicts_cut(p.title, fit_default)]
    return ok + bad[: max(0, min_results - len(ok))]


def _is_scam(p: Product) -> bool:
    """Known-scam storefront (authored blocklist) — never surfaced, ever."""
    host = domain_of(p.product_url) or (p.source or "")
    return is_known_dropship(p.source, p.brand, host, p.title)


def _is_junk(p: Product) -> bool:
    """Junk marketplace (aliexpress/temu/...) — scam-seller risk. Dropped, but may
    backfill a thin feed (less-bad than a known scam). Mirrors the grader's 0.10
    legitimacy tier; 'value' / 'marketplace' / own-domain / graph are NOT junk."""
    verdict = classify_domain(p.source)
    if verdict == "unclassified":
        verdict = classify_domain(p.product_url)
    return verdict == "junk"


def _apply_legitimacy_filter(products: list[Product], *, min_results: int = 3) -> list[Product]:
    """Post-fetch pass (W1.1c — the floor's legitimacy guard): drop scam + junk
    sources so `floor` (open-web breadth, no allowlist bias) still can't surface
    garbage. Cheap-but-real 'value' brands are KEPT (recommendable with a caveat).
    Known scams are never surfaced; junk may backfill only to avoid an empty feed."""
    not_scam = [p for p in products if not _is_scam(p)]
    legit = [p for p in not_scam if not _is_junk(p)]
    if len(legit) >= min_results:
        return legit
    junk = [p for p in not_scam if _is_junk(p)]
    return legit + junk[: max(0, min_results - len(legit))]


# Gender is a per-account attribute. Eura constructs a gendered search from the user's
# intent ("everyday jeans" on a men's account -> a "mens everyday jeans" search), and a
# deterministic guard drops any wrong-gender items that still leak. Both genders
# supported; driven by user_context['gender'] ('men' | 'women'). The men's pattern can't
# match "women" ('men' sits mid-word in wo-men, no word boundary).
# The two patterns are DELIBERATELY SYMMETRIC. They were not: the men's pattern caught the bare
# singular/plural ("woman", and "women" via the optional s), while the women's pattern required
# the possessive and so read "Men's Nuptse" but not "Men Nuptse" / "Man's". Titles carry both
# forms, so a women's feed leaked exactly the rows a men's feed would have dropped.
_WRONG_GENDER = {
    "men": re.compile(r"\b(women'?s?|woman'?s?|ladies|girls?|girl'?s)\b", re.I),
    "women": re.compile(r"\b(men'?s?|man'?s?|boys?|boy'?s)\b", re.I),
}


def _gender(spec: Any) -> str | None:
    g = (getattr(spec, "user_context", None) or {}).get("gender")
    return g if g in ("men", "women") else None


# Cross-gender cue: an explicit possessive gender token in the user's own words.
# Word-bounded so "men" never matches inside "women" (no \b before the mid-word 'm'),
# and "boy" never matches inside "boyfriend" (a women's cut, not a men's request).
_MENS_CUE = re.compile(r"\bmen('?s)?\b", re.I)
_WOMENS_CUE = re.compile(r"\bwomen('?s)?\b", re.I)


def resolve_query_gender(query: str, account_gender: str | None) -> str | None:
    """Effective gender for THIS query. The account gender is the default prior; an
    EXPLICIT cross-gender cue in the request overrides it for this query only (a woman
    asking for a "men's crewneck" gets men's results, not womens-prepended + dropped).
    The fluid case: borrowing across genders is per-item, not a standing setting."""
    if account_gender not in ("men", "women"):
        return account_gender
    other = "men" if account_gender == "women" else "women"
    other_cue = _MENS_CUE if other == "men" else _WOMENS_CUE
    own_cue = _WOMENS_CUE if other == "men" else _MENS_CUE
    # Flip only on an unambiguous cross-gender cue (and not when they also named their
    # own gender, e.g. "men's and women's" — leave that on the account default).
    if other_cue.search(query or "") and not own_cue.search(query or ""):
        return other
    return account_gender


def _gender_query(query: str, gender: str | None) -> str:
    """Prepend the account gender so the SEARCH is constrained at the source — unless
    the query already names it."""
    if not gender or re.search(rf"\b{gender}('?s)?\b", query, re.IGNORECASE):
        return query
    return f"{'mens' if gender == 'men' else 'womens'} {query}"


def _retrieval_provenance(products: list[Product], brands: list[str] | None) -> dict[str, Any]:
    """WHICH ENGINE ACTUALLY SERVED THIS NEED, and how much of the steer Catalog could even reach.

    R4 Pass B (rebase onto the hybrid). `engine` already rides each Product and reaches the ITEM
    rows, so a reviewer can attribute a shipped CARD. The per-need diagnostics had none of it, which
    left B0's ordered funnel — whose entire job is "where did this need's candidates go" — blind to
    the layer underneath it. Under Branch B a single need's pool is mixed-engine, so the funnel would
    show a pool built by two engines and attribute it to neither.

    That is not a theoretical reviewing cost. The last validation round was misread for exactly this
    class of reason: an artifact that looked complete while the retrieval underneath it was not what
    anyone assumed, and nothing on the page said so.

    MEASURED, NOT RE-DECIDED. `engines` is counted off the products that came back — ground truth
    about what served, which captures Branch B for free (a mixed pool shows both) and cannot drift
    from the router the way a second copy of the routing rule would. The retriever is NOT touched:
    this reads a field it already stamps.

    `catalog_brands` is the other half, and it is a GRAPH FACT rather than a routing decision — how
    many of the gate's brands carry a usable shop GID, via the SAME `resolve_shop_gids` the router
    and its own precheck share (the router's docstring is explicit that one shared resolver is what
    keeps precheck and gate from disagreeing). It is what separates the two states that otherwise
    look identical on the report:

        engines {serpapi N}  catalog_brands 0/6   -> Branch A: nothing routable, no call spent
        engines {serpapi N}  catalog_brands 4/6   -> routable, but Catalog errored or came back
                                                    thin and SerpAPI took it
        engines {catalog 4, serpapi 6}            -> Branch B: both, and now legible as both

    Absent-safe throughout: a Product with no `engine` (every pre-hybrid fixture, and the local
    Shopify rows) counts under `""`, and a graph that will not load yields 0 routable rather than
    raising — retrieval provenance must never be able to fail a drop."""
    engines: dict[str, int] = {}
    for p in products:
        engines[getattr(p, "engine", "") or "none"] = engines.get(getattr(p, "engine", "") or "none", 0) + 1
    out: dict[str, Any] = {"engines": engines, "products": len(products)}
    if brands:
        try:
            from services.mart.retrieval.router import resolve_shop_gids

            _gids, resolved = resolve_shop_gids(brands, None)
            out["catalog_brands"] = len(resolved)
            out["gate_brands"] = len(brands)
        except Exception:  # the graph is optional everywhere else; it is optional here too
            pass
    return out


def _apply_gender_filter(products: list[Product], gender: str | None, *, min_results: int = 3) -> list[Product]:
    """Drop wrong-gender items — a men's account must not see women's. NO BACKFILL.

    R4 Pass B (B6 validation, M1 P0). This carried the same `min_results=3` re-admit floor its four
    sibling filters carry: when fewer than three items survived, it put the wrong-gender ones BACK,
    up to three. So the guard held right up until the pool was thin, and then inverted.

    OBSERVED, Marcus wk5 and again wk9 of the Pass B validation arcs: a Filson Women's
    Unconstructed Wool Blazer served into a men's feed, twice, on two separate short drops. R3
    scored this axis PASS across 33 drops because no drop was thin enough to trip it. Pass B's steer
    narrows the surviving set by construction, which is what made a latent floor into a live
    regression — the better the steer, the more often the guard reverses itself.

    SHIP SHORT INSTEAD. This is Marcus's M1 ruling, already ratified and already applied at
    `_apply_taste_sourcing` in R3 Pass B (which used to be `kept or products` and now yields
    nothing rather than re-admit a rejection): shipping short beats shipping something the user did
    not ask for. A feed missing a slot is a smaller failure than a feed that shows a man a women's
    blazer — the first is a coverage gap, the second is a trust failure, and they are not on the
    same scale.

    `min_results` IS KEPT IN THE SIGNATURE, unused, deliberately. Four sibling filters
    (`_apply_constraint_filter`, `_apply_knowledge_filter`, `_apply_fit_guard`,
    `_apply_legitimacy_filter`) still carry the identical re-admit shape and are still live; a
    reader comparing them needs to see that this one's floor was REMOVED rather than never present.
    Whether those four should follow is a product call per filter and is NOT taken here — a budget
    violation and a wrong-gender item are not the same kind of wrong. See the board post for the
    per-filter recommendation.

    ACCEPTS `Product` OBJECTS OR RESULT DICTS, via `_title_of` — the same dual shape
    `_apply_taste_sourcing` accepts and for the same reason: the LOOK RESOLVER runs its post-fetch
    passes on candidate dicts, and it needs this one. It never had it. OBSERVED, Richard wk0: a New
    Balance Women's 574 filled the look's FEET role and the grader flagged it only as off-palette,
    because look resolution applies source-quality and taste-sourcing and no gender pass at all.
    Distinct from the standalone regression above and not fixed by removing the floor — that path
    was never gated in the first place.
    """
    if not gender:
        return products
    pat = _WRONG_GENDER[gender]
    return [p for p in products if not pat.search(_title_of(p))]


# Below this share of in-brand results, the gate steered toward brands that didn't
# come back (Google substituted related brands / had no in-budget items) — the cell
# is thin, so fall back to an honest open-web requery instead of wrong-brand items.
# 0.6 is the natural break measured on core_v1 (a clean gap: a low cluster <=50% vs a
# high mass >=70%, nothing at 60%). See DESIGN_LOG (2026-06-17).
_FLOOR_ATTRIBUTION_THRESHOLD = 0.6


def _safe_graph() -> Any:
    try:
        from services.fashion.brand_graph import get_brand_graph

        return get_brand_graph()
    except Exception:  # graph optional; brand-match degrades to keep-all
        return None


def _brand_match_strings(slug: str, graph: Any) -> list[str]:
    """Normalized names a result must contain to count as 'from this brand':
    full_name, the slug as words, and any aliases."""
    rec = (graph.brands.get(slug) if graph is not None else None) or {}
    cand = [rec.get("full_name", ""), slug.replace("_", " ")] + (rec.get("aliases") or [])
    return [normalize_tokens(c) for c in cand if c and len(normalize_tokens(c)) >= 3]


def _brand_match(products: list[Product], selected: list[str], graph: Any) -> tuple[list[Product], float]:
    """Keep only products whose brand/title/source resolves to one of the SELECTED
    brands (the gate biased toward them; this ENFORCES them, killing the wrong-brand
    leak). Returns (matched, attribution_rate)."""
    if not selected or not products:
        return products, 1.0
    ms = [m for slug in selected for m in _brand_match_strings(slug, graph)]
    matched = [p for p in products if any(m in normalize_tokens(f"{p.brand} {p.title} {p.source}") for m in ms)]
    return matched, len(matched) / len(products)


# --- CD #207 P0-A/P0-C: post-fetch taste-aware sourcing -------------------------
# The proactive mart feed should source from the CURATED GRAPH first (the gate only
# biased the QUERY; Google still returns whatever it ranks, so raw retailers leaked
# in). This post-fetch stage REORDERS results graph-brand-first (open web backfills),
# DEMOTES items on an `away` taste direction (a dial-down, not a block — CD #207 D2),
# and hard-DROPS explicitly-rejected brands. Signals ride on spec.user_context.


def _graph_brand_index(graph: Any) -> list[tuple[list[str], set[str]]]:
    """(match_strings, taste_directions) for every graph brand — read-only. Used to test
    whether a result's brand is in the curated graph and, if so, what it leans toward."""
    out: list[tuple[list[str], set[str]]] = []
    for slug, rec in getattr(graph, "brands", {}).items():
        strings = _brand_match_strings(slug, graph)
        if not strings:
            continue
        td = {str(t).strip().lower() for t in (rec.get("taste_directions") or []) if isinstance(t, str)}
        out.append((strings, td))
    return out


def _resolve_taste_tags(terms: list[str]) -> tuple[set[str], list[str]]:
    """A free-text taste signal ('streetwear', 'old-money') -> (graph taste tags, raw
    keyword tokens). Tags match an in-graph brand's taste_directions; the raw tokens are
    a title/brand keyword fallback for results whose brand isn't in the graph."""
    from services.mart.harness.brand_gate import _parse_taste

    tags: set[str] = set()
    raw: list[str] = []
    for t in terms or []:
        tl = str(t).strip().lower()
        if not tl:
            continue
        tags |= _parse_taste(tl)
        kw = normalize_tokens(tl)
        if len(kw) >= 3:
            raw.append(kw)
    return tags, raw


_OUTLET_RE = re.compile(r"\b(factory|outlet)\b", re.I)


# The feed/shop paths carry Product dataclasses; the look resolver carries plain dicts
# (runner.run_spec output). These accessors let the ONE source-quality definition below
# serve both, so "what counts as resale" lives in exactly one place (domains.classify_source).
def _src_of(p: Any) -> str:
    return (p.get("source") if isinstance(p, dict) else getattr(p, "source", "")) or ""


def _url_of(p: Any) -> str:
    if isinstance(p, dict):
        return (p.get("product_url") or p.get("url")) or ""
    return getattr(p, "product_url", "") or ""


def _brand_of(p: Any) -> str:
    return (p.get("brand") if isinstance(p, dict) else getattr(p, "brand", "")) or ""


def _title_of(p: Any) -> str:
    return (p.get("title") if isinstance(p, dict) else getattr(p, "title", "")) or ""


def _source_class(p: Any) -> str:
    """junk/junk_resale/curated_resale/value/marketplace/ok for a Product or a result dict.
    Combines DOMAIN and merchant-NAME signals (CD #240) — SerpAPI gives display-name sources
    + Google-redirect URLs, so a domain-only check misses resale entirely (#237)."""
    return classify_source(_src_of(p), _url_of(p), _brand_of(p), _title_of(p))


def _brand_price_min(p: Any) -> float | None:
    """The curated graph's ENTRY price for this product's brand, or None when the brand is
    off-graph / unpriced.

    Resolves the brand for itself rather than reading `p.brand`, because inside the engine the
    brand is still SerpAPI's raw retailer-as-brand value — `runner.run_spec` only rewrites it via
    `resolve_brand` AFTER the engine returns. Reading `p.brand` here would look up "Huckberry"
    instead of "Taylor Stitch" and silently never match.
    """
    try:
        from services.fashion.brand_graph import _normalize_lookup_key, get_brand_graph
        from services.mart.harness.brands import resolve_brand

        g = get_brand_graph()
        key = _normalize_lookup_key(resolve_brand(p))
        rec = g.brands.get(key) or g.brands.get(g.aliases.get(key, ""))
        pmin = (rec or {}).get("price_min")
        return float(pmin) if isinstance(pmin, (int, float)) else None
    except Exception:  # graph optional throughout this module; degrade to "no lift"
        return None


def _lift_discount_rank(p: Any, ceiling: float | None) -> bool:
    """Marcus D1 — should this discount-tier product SKIP its demotion for this user?

    "A stylist does not lead with Nordstrom Rack, but a user on a tight budget should not have
    quality product hidden from them." So the demote lifts exactly when the off-price listing is
    the user's only route to the brand:

      1. the user's ceiling sits at or below the brand's ENTRY price (they cannot reach it at full
         price — this is the condition Marcus stated), AND
      2. the listing itself is within the ceiling (otherwise a $340 Rack item gets promoted for an
         $80 user, which inverts the rationale), AND
      3. the brand is on the curated graph with a real price and the product carries a real price.
         Off-graph or unpriced -> NO lift. A missing price must never read as affordable.

    Condition 2 is belt-and-braces rather than a hole being plugged: `need_generator` stamps
    `constraints["budget_max"]`, so `_apply_constraint_filter` already drops over-budget items. But
    that filter has a `min_results=3` backfill that re-admits the cheapest violations, and a
    promotion rule must not depend on an upstream filter with a documented hole.
    """
    if ceiling is None:
        return False
    price = p.get("price_amount") if isinstance(p, dict) else getattr(p, "price_amount", None)
    if not isinstance(price, (int, float)) or price > ceiling:
        return False
    entry = _brand_price_min(p)
    return entry is not None and ceiling <= entry


# The worst tier `_retailer_rank` returns. Exported so a caller needing "below every tier"
# (search_service's scam override) derives it instead of restating a literal that silently
# stops meaning "below everything" the moment this scale is widened.
_MAX_RETAILER_RANK = 5


def _retailer_rank(p: Any, *, lift: bool = False) -> int:
    """CD #210/#212/#233/#240 retailer/source-quality DEMOTION: prefer brand-direct / clean
    retailers, then value/outlet lines, then curated resale, then mixed marketplaces. 0 =
    clean, 1 = value / outlet-factory line, 2 = curated resale (Grailed/The RealReal —
    authenticated, ranks ABOVE mixed marketplace per CD #240), 3 = mixed marketplace
    (amazon/etsy/...), 4 = low_credibility (real-but-untrusted retailers / SHEIN — demoted
    below marketplace, NEVER dropped; CD Pass A), 5 = junk resale / junk (floor-backfill only;
    junk resale is dropped upstream by `_apply_source_quality`). A tie-break BELOW taste;
    never itself a drop.

    R3 Pass B (Step 15): `outlet`, `off_price` and `mass` are now real `classify_source` tiers and
    share rank 1 — the discount band. Before this they were rank 0, i.e. Kohl's sorted level with
    taylorstitch.com, which is Problem 10. `lift` (Marcus D1) suppresses that demotion for a user
    the discount listing genuinely serves; the caller decides, via `_lift_discount_rank`."""
    cls = _source_class(p)
    discount = cls in ("outlet", "off_price", "mass")
    if discount and lift:
        return 0  # D1: the user can't reach this brand at full price — don't hide the one they can
    # Fallback for the arbitrary '<Brand> Factory' / '... Outlet' strings no name set can
    # enumerate. Kept below the tier check so a lifted outlet isn't re-demoted by the regex.
    if not discount and _OUTLET_RE.search(_src_of(p)):
        return 0 if lift else 1
    # THIN STOREFRONT (B5) — a demote, never a drop, and never via `classify_source`.
    #
    # A shallow merchant is not junk (827 Outpost ships a real boot), so folding it into the
    # source classifier would degrade `junk_rate` and `legitimacy` to express a merchandising
    # preference. It is a rank question and lives here. See `domains.THIN_STOREFRONT_NAMES`
    # for why the set is authored rather than heuristic.
    #
    # RANK 1, sharing the discount band rather than inserting a new integer. Both are "real, but
    # a stylist does not lead with it", the ordering against everything else is already right,
    # and reusing the tier avoids renumbering a scale that `search_service` compares against a
    # literal. Checked AFTER the lift so a genuine outlet the user needs is not re-demoted.
    #
    # Behind EURA_MART_STOREFRONT_DEPTH so it ships dark with the widening it exists to protect.
    if not discount:
        try:
            import utils.config as _cfg

            if getattr(_cfg, "EURA_MART_STOREFRONT_DEPTH", False) and is_thin_storefront(
                _src_of(p), _brand_of(p), _title_of(p)
            ):
                return 1
        except Exception:  # a rank must never raise — it sorts every candidate on every path
            pass
    return {
        # Board 102: `unclassified`, renamed from `ok`. This key would have kept WORKING after the
        # rename by pure coincidence — `.get(cls, 0)` defaults to 0 and `ok` ranked 0 — so a stale
        # key here would have read as authoritative while matching nothing. That is the eighth
        # gating site and the one my own re-enumeration missed.
        "unclassified": 0,
        "value": 1,
        "outlet": 1,
        "off_price": 1,
        "mass": 1,
        "curated_resale": 2,
        "marketplace": 3,
        "low_credibility": 4,
        "junk_resale": 5,
        "junk": 5,
    }.get(cls, 0)


def _is_junk_resale(p: Any) -> bool:
    """Random-reseller P2P listing (eBay/Poshmark/Mercari/Depop/Vinted) — no authentication,
    variable quality, no affiliate path. Floor-backed DROPPED (CD #240). Curated resale
    (Grailed/The RealReal) is NOT junk — it's demoted via _retailer_rank, kept."""
    return _source_class(p) == "junk_resale"


def _is_low_credibility_source(p: Any) -> bool:
    """A real-but-untrusted retailer (SHEIN, Fashion Nova, mensusa...). Demoted everywhere by
    `_retailer_rank`; DROPPED only where the caller asks for it (R4 Pass A, 7a)."""
    return _source_class(p) == "low_credibility"


def _apply_source_quality(
    products: list[Any],
    *,
    min_results: int = 3,
    allow_backfill: bool = True,
    ceiling: float | None = None,
    drop_low_credibility: bool = False,
) -> list[Any]:
    """CD #233 item 1 / #240 — source-quality stage, applied on the feed / shop / look paths.

    Two moves, in order:
      1. DROP of JUNK resale (CD #240): drop random-reseller P2P listings
         (eBay/Poshmark/Mercari/Depop/Vinted). By default FLOOR-BACKED — if the drop leaves
         fewer than `min_results` (junk resale was the ONLY source for a role), backfill the
         lowest-ranked so a slot is never emptied — mirrors `_apply_legitimacy_filter`'s junk
         floor. CURATED resale (Grailed/The RealReal — authenticated) is NOT dropped; it's
         demoted below.
         `allow_backfill=False` (CD Pass C, look roles) makes this a HARD drop with no floor:
         a junk-only role returns [] and goes uncovered rather than shipping a stranger's
         secondhand listing. A dropped look role is safely omitted (the look still ships), so
         "no pick" beats "junk pick" there — unlike the standalone feed, where the floor keeps
         a slot filled.
      2. Stable retailer-rank DEMOTE of what remains: clean / brand-direct first, then value
         + outlet-factory lines, then curated resale, then mixed marketplaces. Same-brand
         mainline outranks its Factory line (the #216 Gap Factory issue). A demote, never a
         drop — a budget user can still see (and pick) a meaningfully cheaper factory item;
         full budget-aware factory handling is a v2 flag (CD #233 D2), not built here.

    Self-contained so paths WITHOUT the taste-sourcing reorder (look-resolution, the shop
    path when taste-reorder is off) still get the penalty; on the feed, the later
    graph_prefer reorder re-applies retailer_rank as its own tie-break, so this is stable
    and consistent, only the junk-resale DROP is net-new there.

    `ceiling` (R3 Pass B, Step 15 / Marcus D1) is the user's resolved per-need budget ceiling. It
    ONLY ever un-demotes a discount-tier item the user can't otherwise reach. Default None => no
    lift => byte-identical to the shipped behavior, which is what keeps the shop path, the look
    resolver and the frozen A/B configs untouched by this change.
    """
    clean = [p for p in products if not _is_junk_resale(p)]
    if allow_backfill and len(clean) < min_results:
        dropped = [p for p in products if _is_junk_resale(p)]
        clean = clean + dropped[: max(0, min_results - len(clean))]
    # R4 Pass A (7a), Marcus's ruling. The tier DEFINITION is unchanged — low_credibility stays
    # demote-and-keep, exactly as ratified, in every config that does not ask for this. The shipping
    # config asks for it, because it has a higher quality floor: "Eura is a friend who went to
    # fashion school. A stylist would never surface Shein."
    #
    # HARD DROP, NO FLOOR, and that is the ruling rather than an oversight. The junk-resale drop
    # above is floor-backed so a slot is never emptied; this one is not, because the founder's
    # reasoning turns on precisely that case — "keeping it as demoted-but-available means it can
    # appear when the pool is thin, which is exactly when first impressions matter most". A floor
    # here would re-admit SHEIN in the only situation the ruling was written about.
    #
    # Runs AFTER the junk floor so a junk-resale backfill can't be silently re-dropped by this pass.
    if drop_low_credibility:
        clean = [p for p in clean if not _is_low_credibility_source(p)]
    return sorted(clean, key=lambda p: _retailer_rank(p, lift=_lift_discount_rank(p, ceiling)))


def _is_known_brand_term(term: str) -> bool:
    """True if `term` names a brand the curated graph knows (slug / full_name / alias). Used only
    to tell a CONCRETE rejection that happened to match nothing in this pool from an ABSTRACT one
    that can never match anything — without that, both read as 'matched: 0' and the acceptance
    criterion cannot distinguish 'no offender today' from 'not enforceable, ever'."""
    try:
        from services.fashion.brand_graph import _normalize_lookup_key, get_brand_graph

        g = get_brand_graph()
        key = _normalize_lookup_key(term)
        return key in g.brands or key in g.aliases
    except Exception:  # graph optional everywhere else in this module; stay consistent
        return False


def _parse_taste_tags(term: str) -> set[str]:
    """Graph taste tags a term resolves to. Thin wrapper so the drop/demote split reads in one
    line and the brand_gate import stays lazy (this module is imported by the gate)."""
    from services.mart.harness.brand_gate import _parse_taste

    return _parse_taste(term)


def _names_a_brand(term: str) -> bool:
    """True when a declared rejection points at a NAMED thing — the lexicon expands it, or it is
    itself a brand the curated graph knows. Those hard-drop. A term that resolves only to taste
    tags is a POSTURE and demotes instead (CD board #7, option 2)."""
    return bool(rejected_names([term]).get(term, {}).get("names")) or _is_known_brand_term(term)


def _drop_trace(
    matched: dict[str, int], exact: frozenset[str], expansions: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Per ORIGINAL rejection term: what it expanded to, how it was matched, how many NAME HITS it
    scored, and whether it is ENFORCEABLE AT ALL.

    `matched` counts name hits, not distinct products — one H&M listing matches both "h m" and
    "hm" and counts twice. The number is a diagnostic for "did this term bite at all" (0 vs >0),
    which is what the acceptance criterion reads; `dropped` alongside it is the product count.

    Keyed by the user's term rather than by the expanded names, because the acceptance criterion is
    about the user's rejections — an expansion table keyed by `old navy` cannot answer "did
    'fast fashion' resolve". A term at `matched: 0` is the row to read, not one to filter out.

    `resolved` is mechanism-level, deliberately NOT "did it drop something": a rejection is
    enforceable if the lexicon expands it, or it names a graph brand, or it resolves to a taste
    direction. Only a term that is none of those is the Problem 7 failure."""
    from services.mart.harness.brand_gate import _parse_taste

    out: dict[str, dict[str, Any]] = {}
    for term, exp in expansions.items():
        norm = _alnum_phrase(term)
        names = [_alnum_phrase(m) for m in exp["names"]]
        hits = matched.get(norm, 0) + sum(matched.get(n, 0) for n in names)
        out[term] = {
            "matched": hits,
            "expanded_to": exp["names"],
            "match_mode": "word_bounded" if (norm in exact or names) else "substring",
            "resolved": bool(exp["resolved"] or _parse_taste(term) or _is_known_brand_term(term)),
        }
    return out


# Score boundaries for the bucketed sort tier. STRONG mirrors mart.SCORE_STRONG and the two are
# pinned against each other by test — a second definition that drifts is the paired-implementation
# shape this pass keeps finding. 5.0: one spoken STRONG preference, or five card likes. SINK is the
# hard-direction level.
_TIER_STRONG = 5.0
_TIER_SINK = -5.0

# Mirrors mart.SCORE_DROP_AT. Imported lazily at use rather than at module scope because
# `harness.mart` imports this module; duplicated as a module constant with a pin in the tests so
# the two cannot drift silently — the paired-implementation shape this pass keeps finding.
_SCORE_DROP_AT = -8.0

# R5 Pass C §22a. Mirrors `_SCORE_DROP_AT` deliberately rather than being tuned independently: the
# reversibility budget it encodes (accumulation stops at ACCUM_FLOOR = -7, one full band short of
# the door, so no repetition of "less" can ever become "none") is a ratified property of the ladder,
# not of the brand channel, and a second number here would be a second definition of "absolute".
_REGISTER_DROP_AT = -8.0

# The two bands the register axis reads, as magnitudes. Duplicated from `mart.W_DIRECTION` /
# `mart.W_SOFT` rather than imported, keeping this module's small import graph — the same treatment,
# and the same reason, as `_SCORE_DROP_AT` above. Held together by a pin test.
W_DIRECTION = 5.0
W_SOFT = 3.0


def _resolve_register_scores(
    terms: list[str], tag_scores: dict[str, float]
) -> tuple[dict[str, float], dict[str, list[str]]]:
    """Away terms -> ({register: signed score}, {term: [registers]}).

    THE MAGNITUDE IS NOT RE-DERIVED, it is read off the tags the same term already deposited on.
    "rugged workwear" resolves through `_parse_taste` to {outdoor, workwear}, and whatever strength
    the classifier gave it is already sitting on those two tag scores — soft -3, strong -5, an
    assigned eliminate -10, and capped at ACCUM_FLOOR under accumulation. Reading it back means the
    register axis inherits the entire ratified ladder for free, including the cap, instead of
    carrying a parallel one that could disagree with it.

    A term whose tags carry no score (or that resolves to no tag at all) falls back to the SOFT
    tier, matching `apply_feedback`'s own rule for a term the classifier returned without a
    strength. Under-reacting costs the user one more sentence; over-reacting removes something they
    never asked to lose.

    Only NEGATIVE scores are emitted. A register is a thing to dial down; there is no authored
    positive direction for one, and inventing an upward register push from an away list would be a
    sign error with a very quiet failure mode.
    """
    if not terms:
        return {}, {}
    try:
        from services.fashion.register_lexicon import resolve_registers
    except Exception:  # lexicon optional, same discipline as the graph
        return {}, {}
    from services.mart.harness.brand_gate import _parse_taste

    resolution = {t: regs for t, regs in resolve_registers(terms).items() if regs}
    out: dict[str, float] = {}
    for term, registers in resolution.items():
        deposited = [tag_scores[t] for t in _parse_taste(term) if tag_scores.get(t, 0.0) < 0]
        magnitude = min(deposited) if deposited else -W_SOFT
        for r in registers:
            # Most-negative wins when two away terms reach the same register: the user said the
            # harder of the two things, and softening it because they also said a milder one would
            # be the wrong direction to round in.
            out[r] = min(out.get(r, 0.0), magnitude)
    return out, resolution


def _score_slug(p: Any) -> str:
    """The canonical graph slug for a candidate, resolved FOR THIS CALL and never written back.

    Inside the engine `p.brand` is still SerpAPI's raw retailer-as-brand value — `runner.run_spec`
    only rewrites it via `resolve_brand` AFTER the engine returns. Reading `p.brand` here would look
    up "Huckberry" instead of "Taylor Stitch" and silently never match, which is the exact
    write/read mismatch the score ledger has to avoid. Same resolve-for-itself pattern (and same
    reason) as `_brand_price_min`.

    Resolution must NOT be moved earlier: `classify_source` reads `brand` as a merchant-name signal
    and the source-quality / legitimacy / scam stages all run before this one, so rewriting the
    field upstream would change their verdicts for every config.

    Off-graph returns "" — a score can only attach to one of the 105 curated slugs.
    """
    from services.fashion.brand_graph import brand_slug
    from services.mart.harness.brands import resolve_brand

    try:
        return brand_slug(resolve_brand(p))
    except Exception:  # a sort key must never raise — an unresolvable brand is simply off-graph
        return ""


def _candidate_score(
    p: Any,
    dirs: set[str],
    brand_scores: dict[str, float],
    tag_scores: dict[str, float],
    register_scores: dict[str, float] | None = None,
    hits: list[str] | None = None,
) -> float:
    """A candidate's continuous taste score: its brand score, plus its lane contribution, plus its
    register contribution.

    The lane contribution is the MAX-MAGNITUDE matching tag, NOT the sum. Brands carry 2.42 taste
    directions on average, so summing would rank on BREADTH — a brand matching three of the user's
    tags would outscore a brand matching one, three-to-one, for the same single signal. That is the
    tag-mass defect `lane_purity` exists to fix one layer up, and it must not be reintroduced here.
    Max-magnitude (rather than plain max) so a strong NEGATIVE lane is not masked by a weak positive.

    R5 PASS C — THE REGISTER AXIS, and it is here rather than one layer out because this is the only
    function both halves of the taste sort read. The two shipped axes are both GRAPH-KEYED: the
    brand axis looks up `_score_slug`, which is '' for anything off-graph, and the lane axis reads
    `dirs`, which `_graph_brand_index` only ever populates for a curated row. So an off-graph
    candidate scored exactly 0.0 — not "unknown", but "neutral" — and outranked every brand the
    user had just dialled down. Measured on Marcus post-pivot: 5.11 Tactical and Billings Army Navy
    at tier 0, Filson and Taylor Stitch at tier -2, from a request for LESS rugged workwear.

    `register_scores` is keyed on the registers the CANDIDATE claims (see `_register_hits`), not on
    anything about its seller, which is what makes it the one axis that behaves identically on a
    vouched brand and on a merchant from Shopify's two million. Max-magnitude for the same reason
    as the lane: a product claiming three rejected registers is not three times as rejected.

    Absent (`None` / empty) the term is zero and this is byte-identical to the shipped two-axis
    score — which is every non-Mart caller, every frozen A/B arm, and main between the code and data
    merges.
    """
    if not brand_scores and not tag_scores and not register_scores:
        return 0.0
    total = brand_scores.get(_score_slug(p), 0.0) if brand_scores else 0.0
    lane = [tag_scores[t] for t in dirs if t in tag_scores] if tag_scores else []
    if lane:
        total += max(lane, key=abs)
    if register_scores:
        hit = [register_scores[r] for r in (_register_hits(p, register_scores) if hits is None else hits)]
        if hit:
            total += max(hit, key=abs)
    return total


def _resolve_toward_register_scores(
    terms: list[str], tag_scores: dict[str, float]
) -> tuple[dict[str, float], dict[str, list[str]]]:
    """Toward terms -> ({register: POSITIVE score}, {term: [registers]}). The mirror of
    `_resolve_register_scores`, and the reason it is a separate function rather than a sign flag.

    WHY THIS EXISTS (H2). G0 measured 649 candidates across 102 real pools and found that NOT ONE
    reached taste tier +1. Both shipped scoring axes are graph-keyed — the brand axis looks up
    `_score_slug` (empty off-graph) and the lane axis reads `dirs`, which `_graph_brand_index` only
    populates for curated rows — so an off-graph candidate scores exactly 0.0 by construction.
    With every candidate tied at tier 0 and 92% also tied at retailer_rank 0, the sort had no
    discriminating information left and the winner was whoever held `i = 0`. Membership was not
    outranking merit; there was no merit signal to outrank.

    The register axis is the only term that keys on what the CANDIDATE claims rather than on who
    sells it, which is exactly what `_candidate_score`'s docstring says makes it behave identically
    on a vouched brand and on an unknown merchant. It was demote-only: registers resolved from the
    away list, scores emitted negative. This gives it the positive half, so a product whose own
    title claims a register the user is moving TOWARD can earn tier +1 on its own attributes.

    A SEPARATE FUNCTION, NOT A SIGN PARAMETER. `_resolve_register_scores` says: "inventing an
    upward register push from an away list would be a sign error with a very quiet failure mode."
    That warning is exactly right and it is about the AWAY list. A shared function with a sign flag
    would put one wrong argument between the two behaviours; two functions cannot be confused.

    MAGNITUDE IS READ OFF THE TAGS, same discipline as the negative side: whatever strength the
    classifier gave the term is already sitting on the tags it deposited on, so the positive
    channel inherits the ratified ladder instead of carrying a parallel one. A term whose tags
    carry no positive score falls back to the SOFT tier.
    """
    if not terms:
        return {}, {}
    try:
        from services.fashion.register_lexicon import resolve_registers
    except Exception:  # lexicon optional, same discipline as the graph
        return {}, {}
    from services.mart.harness.brand_gate import _parse_taste

    resolution = {t: regs for t, regs in resolve_registers(terms).items() if regs}
    out: dict[str, float] = {}
    for term, registers in resolution.items():
        deposited = [tag_scores[t] for t in _parse_taste(term) if tag_scores.get(t, 0.0) > 0]
        magnitude = max(deposited) if deposited else W_SOFT
        for r in registers:
            # Most-positive wins, mirroring the negative side's most-negative rule.
            out[r] = max(out.get(r, 0.0), magnitude)
    return out, resolution


def _identity_register_terms(spec: Any) -> list[str]:
    """The user's standing taste statement, as terms the register lexicon can resolve.

    A cold-start user has no `mart_signals` at all — which is why G0 found nothing scoring — but
    they DO have a taste identity from onboarding, and that is a standing "toward" statement. It is
    fragmented on commas because `registers_for` matches a trigger EXACTLY while a taste identity
    is a phrase list ("workwear, utilitarian, rugged"), so the whole string can never hit a trigger
    and its parts can.

    MEASURED COVERAGE, 2026-08-28, and it is the honest bound on this whole change: of six
    personas exactly ONE ("workwear, utilitarian, rugged") resolves to a register. The lexicon
    holds five registers — tactical, western, workwear_safety, athleisure_gym, outdoor_technical —
    all in the rugged/athletic/outdoor space, and there is nothing for old-money, minimalist,
    streetwear or tailored. The mechanism is not the ceiling; the authored data is, and that data
    is Marcus's lane.
    """
    ident = str((getattr(spec, "user_context", None) or {}).get("taste_identity") or "")
    if not ident:
        return []
    parts = [f.strip() for f in ident.replace(";", ",").replace(" - ", ",").split(",") if f.strip()]
    return [ident, *parts]


def _register_hits(p: Any, register_scores: dict[str, float]) -> list[str]:
    """Which of the scored registers this candidate's own words claim.

    Reads (source, brand, title) — the same three fields the declared-rejection literal lane
    matches against, and through the same `matches_attribute` matcher, so the negation guard and
    number agreement come along for free. A sort key must never raise, so an unloadable lexicon is
    simply no hits.
    """
    if not register_scores:
        return []
    try:
        from services.fashion.register_lexicon import get_register_lexicon

        return get_register_lexicon().matches((_src_of(p), _brand_of(p), _title_of(p)), list(register_scores))
    except Exception:  # lexicon is best-effort enrichment, exactly like the graph
        return []


def _taste_tier(score: float, *, fallback: int = 0) -> int:
    """Bucket a continuous score to the sort's five tiers: {-2, -1, 0, +1, +2}.

    A bounded projection of an unbounded value. The ledger stays honest about accumulated evidence
    (ten likes really is ten likes) while the SORT reads a value that still ties — which is what
    keeps SerpAPI relevance alive as the tiebreak and stops one heavily-liked brand taking every
    need slot.

    `fallback` is the shipped ±1 ternary, used when no score ledger is present at all, so a caller
    without scores behaves exactly as before.
    """
    if not score:
        return max(-1, min(1, fallback))
    if score >= _TIER_STRONG:
        return 2
    if score > 0:
        return 1
    if score <= _TIER_SINK:
        return -2
    return -1


def _apply_taste_sourcing(
    products: list[Product],
    spec: Any,
    graph: Any,
    *,
    counters: dict[str, Any] | None = None,
    ceiling: float | None = None,
    register_wipe: bool = True,
) -> list[Product]:
    """Reorder graph-first, then on-taste, then clean-retailer-first; drop explicit
    rejections. Stable otherwise (equal items keep their original order), so the underlying
    engine ranking is preserved where nothing distinguishes two results.

    Accepts `Product` objects (the in-engine feed path) OR result dicts (the look resolver,
    which runs this pass explicitly on the per-role candidate dicts) — brand/title/source are
    read via the dict-or-object helpers, so both callers share this one signal implementation."""
    signals = (getattr(spec, "user_context", None) or {}).get("mart_signals") or {}
    toward = signals.get("toward") or []
    away = signals.get("away") or []
    drop = signals.get("drop") or []
    drop_exact_raw = signals.get("drop_exact") or []  # word-bounded rejections (R3 Pass B, Step 14a)
    # Gate 4a — ITEM-LEVEL HARD AVOIDS, from the intent contract's `hard_avoids`.
    #
    # A SEPARATE CHANNEL from `drop_exact` on purpose, even though both end up in
    # `matches_attribute`. `drop_exact` is a DECLARED rejection the user typed; this is a
    # COMPILED constraint the intent compiler extracted, and they need to be attributable
    # apart when a rejection is audited — "the user said this" and "we inferred this" are
    # different claims and the reason log has to be able to tell them apart.
    hard_avoids_raw = signals.get("hard_avoids") or []
    # DROP vs DEMOTE for a declared rejection (CD, board #7, option 2). The split is semantic:
    # "I reject this BRAND" is unambiguous, so it drops; "I reject this POSTURE" is fuzzy, so it
    # demotes. It exists because pruning on a taste tag was measured doing real damage — `trendy`
    # resolves to `fashion-forward`, a design-led tag, and enforcing it as a drop cut Todd Snyder,
    # Our Legacy, A.P.C. and Acne Studios from a quality-first persona.
    # Only a term that resolves to a TASTE TAG and names nothing concrete is a posture. Three
    # classes exist, not two, and the third is the one the roster actually declares:
    #   named (lexicon row / graph brand)      -> DROP    "no Uniqlo", "no fast fashion"
    #   taste-tag, unnamed                     -> DEMOTE  "no trendy"
    #   neither — a literal attribute word     -> DROP    "no logos", "tight", "slim fits"
    # The third keeps its word-bounded literal drop: it cannot over-prune the pool (the pool is
    # only pruned via tags), and demoting it would silently turn every attribute rejection on the
    # roster into a no-op. All three still report `resolved` honestly.
    demote_terms = [t for t in drop_exact_raw if _parse_taste_tags(t) and not _names_a_brand(t)]
    drop_exact = [t for t in drop_exact_raw if t not in demote_terms]

    # Hard-drop explicitly-rejected brands (CD #207 D2 — only the negative-signal list is a
    # hard block; `away` is a demotion below). Never drop to empty: keep the original list
    # if a rejection somehow matched everything (a thin slot is better than nothing).
    # R3 Pass B (Step 14b) — resolve ABSTRACT rejections ("fast fashion", "trendy") to the concrete
    # brands and merchants they mean. Expanded HERE, at the point of use, rather than in
    # Mart.mart_signals: this covers every caller (the standalone feed, the look resolver, a direct
    # build_blended_feed on a plain profile) instead of only Mart-constructed ones, and it keeps
    # the ledger projection free of derived data it would otherwise persist. With an unauthored
    # (empty) lexicon every expansion is empty and this whole block is today's behavior.
    # Posture terms are included in the TRACE (so "trendy" still reports resolved) but contribute
    # no names, so they add nothing to the drop sets below.
    _all_rejections = [*drop, *drop_exact, *demote_terms]
    expansions = rejected_names(_all_rejections) if _all_rejections else {}
    # Runs whenever ANY rejection is present, not just a dropping one: a posture-only rejection
    # takes no products, and without this the counter would be absent entirely — unreadable as
    # "applied but demoting" versus "never ran".
    if _all_rejections:
        drop_norms = [n for d in drop if (n := normalize_tokens(d))]
        # `drop` keeps its shipped SUBSTRING semantics — it holds terms the user typed at a
        # specific card, and changing an R2 matcher is not this pass's job. `drop_exact` (declared
        # rejections, Step 14a) and every lexicon-expanded name are matched WORD-BOUNDED via the
        # same `_matches_name_set` machinery `classify_source` uses, because they carry authored,
        # name-shaped terms where a substring test misfires: a declared "tight" would otherwise
        # drop "Watertight Shell Jacket", and an expanded "cos" would drop "Cosy Merino Crew".
        exact_norms = frozenset(n for d in drop_exact if (n := _alnum_phrase(d)))
        # Gate 4a. Behind its own flag and defaulting empty, so with the flag off this whole
        # lane is an empty frozenset and `hits` is byte-identical to what it was.
        import utils.config as _hac

        avoid_norms = (
            frozenset(n for d in hard_avoids_raw if (n := _alnum_phrase(str(d))))
            if getattr(_hac, "EURA_MART_HARD_AVOIDS", False)
            else frozenset()
        )
        # Expanded names, split by how far they may be matched. A brand whose name is an ordinary
        # English word (`gap`, `cos`, `next`) is `source_only`: source + brand fields, never the
        # title, or "Anti-Gap Waistband Chino" dies for a Gap rejection. Same escape hatch
        # domains._SOURCE_ONLY_CURATED_RESALE uses for "GOAT" the marketplace vs "goat" the leather.
        # Names are normalized with `_alnum_phrase`, the SAME transform `_matches_name_set` applies
        # to the fields it compares against. `normalize_tokens` (lowercase + collapse whitespace)
        # is not enough: it leaves punctuation in, so the display name "H&M" stays "h&m" while the
        # title "H&M Regular Fit Tee" normalizes to "h m regular fit tee" — and they never meet.
        # Measured: H&M was the ONLY item to survive a feed that rejected fast fashion, while the
        # trace still read `resolved: true, matched: 2`. Same class for "A.P.C." and "Levi's".
        # R4 Pass C (C0) — the per-NAME half of that decision. `match` is a per-ROW flag, so a row
        # mixing a common-noun name (`gap`) with safe ones (`shein`, `primark`) cannot be authored
        # correctly: one setting governs all sixteen. `ORDINARY_ENGLISH_NAMES` demotes just the
        # colliding names to source+brand, whatever the row said. See that set for the measurement.
        # R4 Pass C (C3) — three ways a name lands in the source-only set, and all three are needed:
        #   the ROW says so                    the shipped per-row flag, unchanged
        #   the row marks that NAME            `source_only`, the authored per-name override
        #   it is an ordinary English word     ORDINARY_ENGLISH_NAMES, the code-side backstop
        # The backstop does NOT retire when the schema ships, because the schema only gives an
        # author the ABILITY to mark `gap`; until `rejection_lexicon.jsonl` actually carries the
        # marking — a founder-authored, separately-guarded file — the backstop is the only thing
        # standing between Richard's fast-fashion rejection and the Bonobos trouser. Retire it when
        # the data lands, not when the schema does.
        expanded_any: set[str] = set()
        expanded_src: set[str] = set()
        for exp in expansions.values():
            row_source_only = exp["match"] == "source_only"
            marked = {a for m in (exp.get("names_source_only") or []) if (a := _alnum_phrase(m))}
            for m in exp["names"]:
                if not (n := _alnum_phrase(m)):
                    continue
                if row_source_only or n in marked or n in ORDINARY_ENGLISH_NAMES:
                    expanded_src.add(n)
                else:
                    expanded_any.add(n)
        # R3 Pass B (I1). Same keep/drop decision as before for `drop` — only the bookkeeping is
        # new. The acceptance criterion is "every rejection term in the ledger resolves", and these
        # terms never touch brand_gate, so instrumenting only the gate would let the criterion pass
        # VACUOUSLY for this entire half of the ledger.
        matched: dict[str, int] = dict.fromkeys(
            [*drop_norms, *sorted(exact_norms), *sorted(expanded_any | expanded_src)], 0
        )
        kept: list[Product] = []
        # EVERY REJECTED CANDIDATE CARRIES A REASON. The 2026-09-04 report published a table of
        # rejections whose evidence was a log line `collect()` never read, so the count could
        # not be recomputed from the artifact at all. A reason that only reaches a log is a
        # reason nobody will have when they need it.
        rejected_reasons: list[dict[str, Any]] = []
        for p in products:
            hay = normalize_tokens(f"{_brand_of(p)} {_title_of(p)} {_src_of(p)}")
            hits = [n for n in drop_norms if n in hay]
            all_fields = (_src_of(p), _brand_of(p), _title_of(p))
            src_fields = (_src_of(p), _brand_of(p))
            # Declared ATTRIBUTE terms take the number-agreeing, negation-aware matcher; expanded
            # lexicon NAMES keep exact word-bounded matching, because a brand name has no plural and
            # no negated form and stemming one would only widen it. Two matchers because they match
            # two different kinds of thing — see `matches_attribute`.
            #
            # PRECEDENCE, R4 Pass C (C1b). The two lanes OVERLAP by design: `logos`, `basic`,
            # `boring`, `fussy` and `flashy` are all live declared terms AND candidates for a C3
            # lexicon row, so once authored a term fires on both. There is no winner and none is
            # needed — `hits` is a list and the product is dropped ONCE (`if not hits`), so a term in
            # both lanes cannot double-drop. What it DOES do is count twice in `matched`, which is
            # already the documented contract of that number ("name HITS, not distinct products —
            # one H&M listing matches both 'h m' and 'hm' and counts twice"). `dropped` alongside it
            # is the product count and stays exact. Stated because a reader hitting a `matched: 2`
            # on a single-product need should not have to re-derive that this is intended.
            hits += [n for n in exact_norms if matches_attribute(all_fields, n, widen=n not in NO_NUMBER_WIDENING)]
            # Gate 4a. Same matcher as the declared lane — number-agreeing and negation-aware,
            # because "slim fits" in a sentence is "Slim Fit Chino" in a title and an
            # exact-phrase match never meets it. Tracked separately in `avoid_hits` so the
            # reason log can say COMPILED rather than DECLARED.
            avoid_hits = [n for n in avoid_norms if matches_attribute(all_fields, n, widen=n not in NO_NUMBER_WIDENING)]
            if avoid_hits:
                rejected_reasons.append(
                    {"title": _title_of(p), "brand": _brand_of(p), "reason": "hard_avoid", "terms": avoid_hits}
                )
            hits += avoid_hits
            hits += [n for n in expanded_any if _matches_name_set(all_fields, frozenset({n}))]
            hits += [n for n in expanded_src if _matches_name_set(src_fields, frozenset({n}))]
            for n in hits:
                matched[n] += 1
            if not hits:
                kept.append(p)
        # SHIP SHORT (R3 Pass B, Marcus M1). This used to be `kept or products` — a rejection that
        # matched EVERY candidate silently re-admitted every one of them, which is Problem 7
        # recurring through a different door: the user's rejection is honoured right up until it is
        # the only thing standing between them and an empty slot, and then it is discarded.
        #
        # The need now yields NOTHING and the slot ships short. Precedent is `allow_backfill=False`
        # on look roles: no pick beats a junk pick. The underfill interaction with Pass C Problem 12
        # is accepted deliberately — Problem 12 accounts for this as a constraint, not the reverse.
        #
        # `floor_fired` keeps its name and now means "a rejection emptied this need, and it shipped
        # short" — the event is still recorded, only the response changed. build_feed already
        # handles an empty need (covered=False, short_reasons.zero_need), so this degrades into
        # existing attribution rather than a new failure mode.
        floor_fired = bool(products) and not kept
        if counters is not None:
            counters["taste_sourcing"] = {
                "drop_resolution": _drop_trace(matched, exact_norms, expansions),
                "dropped": len(products) - len(kept),
                "floor_fired": floor_fired,
                # Posture rejections do not appear above — they demote rather than drop, so they
                # take no products and would read as `matched: 0`, i.e. indistinguishable from a
                # rejection that failed to resolve. Named separately so the acceptance run can see
                # they were applied (CD board #7, option 2).
                "demoted_terms": list(demote_terms),
                # Gate 4a. Every rejection this pass made, with the term that made it, ON THE
                # COUNTERS rather than only in a log — so the violation count is recomputable
                # from the artifact instead of being a number someone typed into a table.
                "rejected_reasons": rejected_reasons,
                "hard_avoid_dropped": sum(1 for r in rejected_reasons if r["reason"] == "hard_avoid"),
            }
        if floor_fired:
            logger.warning(
                "taste_sourcing: rejection matched every candidate — shipping short (%d dropped)", len(products)
            )
        products = kept

    import utils.config as cfg_mod

    idx = _graph_brand_index(graph) if graph is not None else []
    toward_tags, toward_raw = _resolve_taste_tags(toward)
    # Posture rejections join the demote channel (CD board #7, option 2) — a declared "no trendy"
    # sinks fashion-forward items below everything else instead of cutting those brands outright.
    away_tags, away_raw = _resolve_taste_tags([*away, *demote_terms])

    # R3 Pass E — the continuous score ledger. Absent (a plain profile, a frozen A/B config, any
    # non-Mart caller) -> every candidate scores 0 -> `taste_tier` is 0 -> the tuple below
    # degenerates to the shipped one and the output is byte-identical.
    scores = (getattr(spec, "user_context", None) or {}).get("mart_scores") or {}
    brand_scores = {str(k).strip().lower(): float(v) for k, v in (scores.get("brand") or {}).items()}
    tag_scores = {str(k).strip().lower(): float(v) for k, v in (scores.get("tag") or {}).items()}

    # R5 Pass C — THE REGISTER AXIS. The away terms the user spoke, resolved to the style registers
    # they dial down, at the magnitude those same terms already deposited on their tags.
    register_scores, register_resolution = _resolve_register_scores([*away, *demote_terms], tag_scores)

    # H2 — THE POSITIVE HALF OF THE REGISTER AXIS. See `_resolve_toward_register_scores` for the
    # measurement that motivated it: nothing in 649 real candidates reached tier +1, because both
    # other scoring axes are graph-keyed.
    #
    # SOURCES: the user's spoken `toward` terms AND their standing taste identity. The identity is
    # included because a cold-start user has no signals at all, which is exactly the population
    # G0 measured and found flat.
    #
    # AWAY WINS ON CONFLICT, and it is not close. A user who has said both "more workwear" and
    # "less workwear" has changed their mind, and the safe reading of a contradiction is the
    # restrictive one — the ratified direction of every ambiguity in this file. Applied by
    # DELETING the positive entry rather than summing, so a negative can never be softened into a
    # weak positive by an older toward term.
    #
    # POSITIVES NEVER ENTER THE DROP BANDS. `hard`/`soft` below partition on `<= _REGISTER_DROP_AT`
    # and `<= -W_DIRECTION`, so a positive score cannot reach either by arithmetic — but the bands
    # are built from `register_scores` by comprehension, and a future edit that changed those
    # predicates would silently start dropping on the toward channel. The separation is asserted in
    # `test_a_positive_register_never_enters_a_drop_band` rather than left to the reader.
    toward_register_resolution: dict[str, list[str]] = {}
    if getattr(cfg_mod, "EURA_MART_REGISTER_TOWARD", False):
        _pos, toward_register_resolution = _resolve_toward_register_scores(
            [*toward, *_identity_register_terms(spec)], tag_scores
        )
        for _r, _v in _pos.items():
            if _r not in register_scores:
                register_scores[_r] = _v
    # MEMOISED PER CANDIDATE. `_register_hits` runs `matches_attribute` over every token of every
    # scored register — measured at 0.31 ms per candidate against the five authored rows — and it
    # is asked for the same answer four times per candidate: the demote count, the two band
    # partitions, and `_candidate_score` inside the sort key. Recomputing it took
    # `_apply_taste_sourcing` from 1.61 ms to 6.68 ms on a ten-candidate pool, and this pass is on
    # the conversational shop path (`recommend.py`) as well as the feed, so the waste is not free.
    # Keyed on id() because a Product is not hashable and this cache lives for one call only.
    _hits_cache: dict[int, list[str]] = {}

    def _hits_for(p: Any) -> list[str]:
        key = id(p)
        if key not in _hits_cache:
            _hits_cache[key] = _register_hits(p, register_scores)
        return _hits_cache[key]

    if counters is not None and toward_register_resolution:
        counters.setdefault("taste_sourcing", {})["register_toward_resolution"] = toward_register_resolution
    if counters is not None and register_resolution:
        ts_reg = counters.setdefault("taste_sourcing", {})
        ts_reg["register_resolution"] = register_resolution
        # R5 Pass C, board id 16 Ruling 1 — THE COUNTER THIS AXIS WAS MISSING.
        #
        # The other four register counters are sparse and correct: `register_dropped` and
        # `register_pool_wipe` only fire on an `eliminate` or a whole-pool escalation, and on a
        # `strong` away neither happens. Measured on the Marcus arc, four post-pivot drops: the
        # trigger resolved to three registers every time and not one of those counters rendered,
        # because a strong away DEMOTES. So the report could say the axis resolved and could not
        # say what it moved, and a passing outcome was indistinguishable from a no-op.
        #
        # Counted over the pool AS FETCHED, before the band block prunes it, so the number means
        # "candidates this axis had an opinion about" rather than "candidates that survived it".
        #
        # WRITTEN UNCONDITIONALLY, INCLUDING ZERO, and the first cut got this wrong. It was guarded
        # `if demoted:`, so on a drop where the axis found nothing off-register left to demote the
        # key was absent — and the renderer, whose whole purpose is to separate absent from zero,
        # dutifully reported "not measured". Observed on the closure arc: weeks 2, 3 and 4 all read
        # `demoted not measured (pre-counter run)` on a run that POSTDATES the counter.
        #
        # The suppressed value was the GOOD news. Zero demoted on a late drop means the pool came
        # back with nothing on the rejected register at all, which is the outcome Problem 1 exists
        # to produce — and the instrument was hiding it. `feed.py`'s coverage block states the rule
        # this violated: these are MEASUREMENTS, and a measurement of zero is a result. Presence
        # separates "not computed" from "computed as zero", so a computed zero has to be present.
        ts_reg["register_demoted"] = sum(1 for p in products if _hits_for(p))
        ts_reg["register_pool"] = len(products)

    # R3 Pass E §4 — ELIMINATION. A brand at or below the drop threshold stops shipping.
    #
    # BRAND TARGETS ONLY. A tag score can reach -10 too (two hard directions on one lane), and
    # dropping on it would repeat a measured regression: `trendy` resolves to `fashion-forward`,
    # and enforcing that tag as a drop cut Todd Snyder, Our Legacy, A.P.C. and Acne Studios from a
    # quality-first persona. Lanes demote; only a named brand is unambiguous enough to drop.
    #
    # NOT A LATCH. The predicate reads the CURRENT score every drop and nothing is persisted as
    # "blocked", so a later positive lifts the brand back with no special-casing. That is what
    # keeps §1's "no signal is irreversible" true while still satisfying the acceptance criterion
    # that an eliminated brand does not appear at all.
    #
    # M1 applies unchanged: if this empties a need, the need ships short rather than re-admitting.
    eliminated = {b for b, s in brand_scores.items() if s <= _SCORE_DROP_AT}
    if eliminated and products:
        survivors = [p for p in products if _score_slug(p) not in eliminated]
        n_cut = len(products) - len(survivors)
        if counters is not None and n_cut:
            counters.setdefault("taste_sourcing", {})["eliminated_brands"] = sorted(eliminated)
            counters["taste_sourcing"]["eliminated_dropped"] = n_cut
            # Same contract as the rejection floor above: an elimination that empties a need is a
            # ship-short, and it has to be visible as one rather than as a mystery zero.
            counters["taste_sourcing"]["floor_fired"] = counters["taste_sourcing"].get("floor_fired") or (not survivors)
        if n_cut:
            logger.info("taste_sourcing: eliminated %d candidate(s) from %s", n_cut, sorted(eliminated))
        products = survivors
        if not products:
            return []

    # R5 Pass C §22a — THE REGISTER ELIMINATE BAND (CD board id 5, Ruling 2).
    #
    # A tier demote is a RELATIVE instrument. It works by putting something else above the demoted
    # thing, so when the demoted class IS the pool there is nothing left to outrank and the demote
    # reaches zero. That is not a hypothetical: measured live on merged main, Marcus post-pivot, the
    # `boots` and `trousers` needs came back with 10 and 7 candidates and NONE on the graph, filled
    # by the ungated tier-2 call — so a rerank could only reorder tactical against tactical.
    #
    # TWO BANDS, because one threshold could not satisfy both constraints at once.
    #
    #   `eliminate` (-10)  always drops. `_REGISTER_DROP_AT` mirrors `_SCORE_DROP_AT` exactly, so
    #                      accumulation — capped one band short at ACCUM_FLOOR (-7) — can never
    #                      reach it. Only the user saying something absolute can. (R5 Pass E 36d:
    #                      that cap is now per-channel and the -7 is the TAG value, which is the
    #                      one this axis reads. The brand channel's floor is -10 and accumulation
    #                      there DOES reach removal — deliberately, and it does not touch this.)
    #   `strong` (-5)      demotes, and escalates to a drop ONLY when the register class is the
    #                      whole surviving pool. Everywhere separation is achievable, "less" keeps
    #                      meaning less — which is the ratified rule board id 22/23 exist to hold.
    #
    # Marcus's measured pivot was `strong`, not `eliminate`, which is why a flat -8 would not have
    # fixed the case that motivated the ruling and a flat -5 would have broken "less is not none".
    #
    # M1 applies unchanged: this may empty the need. It does NOT mean the need ships short — see
    # `run_spec_through_engine`, where a wipe re-queries the open web before short is permitted.
    if register_scores and products:
        hard = {r for r, s in register_scores.items() if s <= _REGISTER_DROP_AT}
        soft = {r for r, s in register_scores.items() if s <= -W_DIRECTION}
        matched_hard = [p for p in products if set(_hits_for(p)) & hard]
        matched_soft = [p for p in products if set(_hits_for(p)) & soft]
        # `register_wipe=False` (the LOOK half) keeps the HARD cut and refuses the POOL WIPE.
        #
        # The wipe fires when a SOFT-negative register matches every candidate for a role, and it
        # empties that role — which leaves the look incomplete, and an incomplete look no longer
        # ships at all. So on the look half an accumulated, fine-grained signal could delete a
        # whole outfit. That is the wrong severity for the wrong surface: the look strip is
        # editorial and only has to fit the user's aesthetic, and a soft register lean is not a
        # statement that a styled outfit should vanish.
        #
        # The HARD cut (`_REGISTER_DROP_AT`) is untouched here — a candidate the user has driven
        # to the drop band is still cut on both halves, and can still legitimately empty a role.
        # Hard signals reach looks; accumulated soft ones steer the grid only.
        wipe = register_wipe and bool(soft) and len(matched_soft) == len(products)
        cut = matched_soft if wipe else matched_hard
        if cut:
            cut_ids = {id(p) for p in cut}
            survivors = [p for p in products if id(p) not in cut_ids]
            if counters is not None:
                ts = counters.setdefault("taste_sourcing", {})
                ts["register_dropped"] = len(cut)
                ts["register_pool_wipe"] = wipe
                ts["floor_fired"] = ts.get("floor_fired") or (not survivors)
            logger.info(
                "taste_sourcing: register axis dropped %d candidate(s) (wipe=%s) from %s",
                len(cut),
                wipe,
                sorted(soft if wipe else hard),
            )
            products = survivors
            if not products:
                return []
        elif counters is not None and matched_soft:
            # NEAR MISS — the register class was all but one candidate. Without this the arc cannot
            # tell "the mechanism held the line" from "retrieval happened to be kind this drop":
            # the same candidate gets different treatment depending on what else came back, which
            # is correct product behaviour and terrible measurement behaviour.
            remaining = len(products) - len(matched_soft)
            if remaining <= 1:
                counters.setdefault("taste_sourcing", {})["register_near_miss"] = {
                    "matched": len(matched_soft),
                    "pool": len(products),
                }

    def _key(i: int) -> tuple[int, bool, int, int]:
        p = products[i]
        hay = normalize_tokens(f"{_brand_of(p)} {_title_of(p)} {_src_of(p)}")
        in_graph = False
        dirs: set[str] = set()
        for strings, td in idx:
            if any(s in hay for s in strings):
                in_graph = True
                dirs |= td
        # The shipped ternary stays as the FLOOR: it is what a user with list-shaped signals and no
        # scores still gets, and it is what the frozen A/B arms measure.
        taste = 0
        if (dirs & toward_tags) or any(t in hay for t in toward_raw):
            taste += 1
        if (dirs & away_tags) or any(t in hay for t in away_raw):
            taste -= 1  # DEMOTE (dial-down), not dropped — CD #207 D2
        tier = _taste_tier(
            _candidate_score(p, dirs, brand_scores, tag_scores, register_scores, hits=_hits_for(p)),
            fallback=taste,
        )
        # R3 Pass E §6. Taste is now ABOVE graph membership, which is the whole point of the change:
        # with `not in_graph` first, an in-graph brand with a terrible score still beat every
        # off-graph candidate, so a demote could not sink a curated brand — measured, on Marcus,
        # where Filson and Taylor Stitch kept shipping after he asked for less rugged workwear.
        #
        # NO `quality_floor` AXIS, deliberately, against the Step 32 sketch. Leading with it puts
        # retailer quality ABOVE taste, and "retailer quality is a tie-break BELOW taste, not above
        # it" is ratified and pinned (test_sourcing_taste_outranks_retailer): an on-taste item from
        # a reseller must still beat an off-taste item from a clean store. It was also redundant —
        # junk resale is dropped by `_apply_source_quality`, scams and junk marketplaces by
        # `_apply_legitimacy_filter`, and junk resale again at the whole-feed aggregate in feed.py.
        # A fourth mechanism that only fires where those three already did, at the cost of a
        # ratified ordering, is not worth the axis. `_retailer_rank` still sorts below taste.
        #
        # The tier is BUCKETED rather than the raw float, and that is load-bearing. `i` (SerpAPI
        # order) is the ONLY per-candidate relevance signal in the whole selection path — nothing
        # here filters on garment match. The shipped tuple yields ~36 buckets over <=10 candidates,
        # so ties are the norm and `i` arbitrates constantly; a near-unique float would make axes
        # 3-5 dead code and let a +9 brand's marginal listing beat a 0-score exact match, which
        # `per_need=1` then ships as the need's only item.
        _tiers[i] = tier
        return (-tier, not in_graph, _retailer_rank(p, lift=_lift_discount_rank(p, ceiling)), i)

    _tiers: dict[int, int] = {}
    order = sorted(range(len(products)), key=_key)
    # Carry the tier ONTO the candidate. `feed._rotate_picks` re-sorts this list by the prior-drop
    # boolean before taking the top pick, and that boolean outranks everything decided here — so a
    # strongly-scored brand has to be able to identify itself downstream or the rotation silently
    # caps the score model at alternating drops. Stamped, not recomputed, because the engine is the
    # only layer that can resolve a candidate's brand slug (see `_score_slug`).
    for i, tier in _tiers.items():
        p = products[i]
        # Both shapes this function accepts: `Product` on the engine path (where `taste_tier` is a
        # real field with a 0 default), result dicts on the look-resolver path.
        if isinstance(p, dict):
            p["taste_tier"] = tier
        else:
            p.taste_tier = tier
    return [products[i] for i in order]


def run_spec_through_engine(
    spec: Any,
    config: str | EngineConfig | dict[str, Any],
    search_fn: SearchFn,
    *,
    counters: dict[str, Any] | None = None,
    allow_requery: bool = True,
    requery_below: int = 1,
) -> list[Product]:
    """Run one spec through one engine config; return normalized Products.

    `search_fn` is injected (real SearchService in prod, fake in tests).
    `counters` (optional) accumulates engine-call counts for the cache-rate
    measurement the commerce plan wants before building SerpAPI caching, plus the
    brand_gate selection trace.

    `allow_requery` (default True = today's behavior) gates the open-web requery
    fallbacks (empty-gate + brand-match-floor), each of which fires a SECOND
    sequential SerpAPI call. The conversational shop path passes False to stay inside
    its latency budget (zero results handled conversationally); the feed/eval/frozen-
    fixture paths keep the default so they stay byte-identical.

    `requery_below` (default 1 = empty-only) is the THIN-result threshold for the
    empty-gate requery: the gate requeries the open web when the vouched result count
    is BELOW this many. 1 reproduces the old `not products` (len < 1 == empty) behavior,
    so the frozen fixtures stay byte-identical; the voice path passes 3 so a 1-2 item
    branded result also backfills off-graph (board commerce P2/P6). `allow_requery` is
    the on/off gate; `requery_below` only sets HOW thin triggers it.
    """
    cfg = resolve_config(config)
    _guard_unimplemented(cfg)

    # W1.2b — source-side budget cap: constrain the search to in-budget items using
    # LIVE prices (google_shopping max_price), grounded in the spec's resolved ceiling
    # (explicit budget -> learned spend -> band), NOT the unvetted graph price_range.
    cap: float | None = None
    if cfg.budget_cap:
        from services.mart.harness.brand_gate import resolve_budget_ceiling

        cap = resolve_budget_ceiling(spec)

    # Gender: Eura constructs a gendered search from intent + a wrong-gender guard.
    # Applies to EVERY config (a real user's search is always gendered), so the A/B
    # stays fair. The account (user_context['gender']) is the default prior; an explicit
    # cross-gender cue in the query overrides it for this query (the fluid case).
    gender = resolve_query_gender(spec.query, _gender(spec))

    # The gate gets the RESOLVED gender (Marcus, board 65 Option A) — same value the Catalog
    # filter carries, so the brand steer and the product filter can never disagree.
    query, brands, apply_floor = _build_query(spec, cfg, counters=counters, gender=gender)
    q_sent = _gender_query(query, gender)

    # Knowledge-layer fit rules (board #88): fold the entry's fit_default into the query
    # (e.g. men's jeans -> "... straight fit") and remember its exclude_terms for a post-
    # fetch drop. Gated by cfg.knowledge_rules, so every other config (and the frozen
    # fixtures) sees a byte-identical query. The gender is the RESOLVED query gender, so a
    # men-scoped rule correctly fires on the fluid "men's X" case and not on a women's acct.
    rule_excludes: tuple[str, ...] = ()
    fit_default: str | None = None
    if cfg.knowledge_rules:
        from services.mart.harness.mart_rules import shape_query

        # The user's OWN taste is passed in so a rule whose fit_default contradicts a cut he
        # explicitly wants ("streetwear, baggy fits") cannot shape his query (CD Pass D, D1).
        # Without it, the men's straight-fit trousers rule appends "straight fit" to a baggy
        # query — a self-contradicting search string.
        taste = (getattr(spec, "user_context", None) or {}).get("taste_identity", "")
        shaped = shape_query(
            q_sent,
            getattr(spec, "category", "") or "",
            gender or "",
            taste=taste,
            append_hint=cfg.fit_query_hint,
        )
        q_sent = shaped.query
        rule_excludes = shaped.exclude_terms
        fit_default = shaped.fit_default
        if counters is not None and shaped.applied:
            counters["knowledge_rules"] = {
                "applied": list(shaped.applied),
                "fit_default": shaped.fit_default,
                "excludes": list(rule_excludes),
                "fit_suppressed_by_taste": list(shaped.fit_suppressed),
            }

    raw = _call_search(search_fn, q_sent, brands, cfg.max_results, 0, cap, spec, gender=gender) or []
    if counters is not None:
        counters["search_calls"] = counters.get("search_calls", 0) + 1
        counters.setdefault("queries", []).append({"query": q_sent, "brands": list(brands) if brands else None})

    products = [Product.from_raw(r) for r in raw if isinstance(r, dict)]
    if counters is not None:
        counters["retrieval"] = _retrieval_provenance(products, brands)
    _g_before = products
    products = _apply_gender_filter(products, gender)
    if counters is not None and gender:
        counters["gender_filter"] = _stage_counter(_g_before, products)

    # Vouched-thin -> open fallback: when the gate STEERED to specific brands but the
    # (often narrow) query ∩ those brands came back THIN (fewer than `requery_below`),
    # requery the open web with the user's query rather than starve the slot ("olive
    # cotton field jacket" vouched -> 0/1, but open -> a full feed). Mirrors the brand-
    # match floor requery below. With requery_below=1 (the default) this fires ONLY on an
    # empty gated result, so it can only ADD results and leaves any non-empty result
    # (incl. the locked frozen fixtures, where an empty call simply misses) byte-identical;
    # the voice path passes requery_below=3 to also backfill 1-2 item results (board P2/P6).
    # The brand_match config has its own attribution-driven requery -> skip.
    # R3 Pass D (P-D5): count SERPAPI rows only. The threshold asks "did the vouched-brand query
    # come back thin", and locally-injected rows are not an answer to that question — they were
    # never searched for. Counting them let 1+ surviving local rows hold a ZERO-result gated
    # SerpAPI call above the threshold and SUPPRESS this fallback entirely, so the need shipped on
    # at most 4 local candidates instead of a full open-web pull — straight onto the pool-depth
    # cliff Pass C named as the real fill ceiling. Dormant until P-D1 opened the gate; live now,
    # which is why the two ship together.
    from services.shopify.feed_hook import is_local_product  # local import: same convention as brand_gate above

    _serp_count = sum(1 for p in products if not is_local_product(p))
    if brands and not cfg.brand_match and _serp_count < requery_below and allow_requery:
        thin = bool(products)  # distinguish a thin (1-2) backfill from a genuine empty
        q_fb = _gender_query(spec.query, gender)
        # BGX — THROUGH `_call_search`, NOT A BARE CALL, so the widening pull carries the need's
        # CATEGORY. This line used to call `search_fn` directly and positionally, which meant
        # `need_category` never arrived. Under the hybrid engine `search_fn` IS the retriever
        # (factory.get_search_fn), so a category-less call resolves no shop GIDs, routes Branch A,
        # and then `_tier2` bails at `taxonomy_ids_for(None) -> []` — the widening call could
        # NEVER reach ungated Shopify and jumped straight to the open web. That is backwards
        # against the ratified architecture (Catalog is primary AND backfill; SerpAPI is for
        # brands not on Shopify), and it was invisible because the default `requery_below=1`
        # fires only on a genuinely empty need — 0 of 7 on both BGX validation drops.
        #
        # `brands=None` is preserved: this is deliberately the UNGATED pull. `_search_brand_names`
        # returns its input unchanged when there is nothing to expand, and a search_fn without the
        # opt-in attributes takes the same five-argument path, so every frozen fixture, recorded
        # fake and test double is byte-identical.
        raw2 = _call_search(search_fn, q_fb, None, cfg.max_results, 0, cap, spec, widening=True, gender=gender) or []
        if counters is not None:
            counters["search_calls"] = counters.get("search_calls", 0) + 1
            reason = "thin_result" if thin else "empty_gated_result"
            counters["gate_open_fallback"] = {"reason": reason, "requeried": True, "vouched_count": len(products)}
            counters.setdefault("queries", []).append({"query": q_fb, "brands": None, "fallback": "empty_gate"})
        fresh = _apply_gender_filter([Product.from_raw(r) for r in raw2 if isinstance(r, dict)], gender)
        if thin:
            # A THIN RESULT IS KEPT, NOT REPLACED. This fallback exists to ADD to a vouched pull that
            # came back with one or two rows; replacing it threw those rows away and shipped only the
            # open-web pull (commerce probe 2026-09-15). The vouched rows lead; duplicates of them in
            # the wider pull are dropped on the normalised title every downstream dedup uses.
            from services.mart.harness.identity import normalize_key

            seen = {normalize_key(getattr(p, "title", "") or "") for p in products}
            products = list(products) + [p for p in fresh if normalize_key(getattr(p, "title", "") or "") not in seen]
        else:
            products = fresh
        apply_floor = True  # open-web fallback still gets the budget + legitimacy floors

    # Brand-match (W1.1d): when the gate steered toward brands, ENFORCE them. If a
    # healthy share came back, keep only the in-brand items (kills the wrong-brand
    # leak). If too few did, the cell is thin — requery the open web honestly (same
    # call raw makes) rather than show 1 curated + 9 backfill (incoherent UX).
    if cfg.brand_match and brands:
        matched, attribution = _brand_match(products, brands, _safe_graph())
        floored = attribution < _FLOOR_ATTRIBUTION_THRESHOLD
        if counters is not None:
            counters["brand_match"] = {
                "attribution": round(attribution, 3),
                "kept": len(matched),
                "total": len(products),
                "floor_fallback": floored,
            }
        if floored and allow_requery:
            q_bm = _gender_query(spec.query, gender)
            # BGX — DELIBERATELY NOT ROUTED THROUGH `_call_search`, unlike the empty/thin requery
            # above. This branch is reachable only under `cfg.brand_match`, which no shipping
            # config sets (`brand_gate_filtered_sourced` has it off; only `brand_gate_matched`
            # turns it on, and nothing ships that). Carrying the category here would be a change
            # to a config that never runs, measured by nothing. If a brand_match config ever
            # ships on the hybrid engine, this line wants the same treatment as :1927.
            raw2 = search_fn(q_bm, None, cfg.max_results, 0, max_price=cap) or []
            if counters is not None:
                counters["search_calls"] = counters.get("search_calls", 0) + 1
                counters.setdefault("queries", []).append({"query": q_bm, "brands": None, "fallback": "brand_match"})
            products = _apply_gender_filter([Product.from_raw(r) for r in raw2 if isinstance(r, dict)], gender)
            apply_floor = True  # open-web fallback gets the budget + legitimacy floors
        else:
            products = matched

    # R4 Pass A (8c) — AUDIENCE AGE, applied once here rather than at each of the three
    # `_apply_gender_filter` call sites above: the requery branches replace `products` wholesale, so
    # this is the single point where whichever list survived is the list that ships. Runs before the
    # constraint/legitimacy floors for the same reason the gender filter runs before them — a
    # wrong-audience item should never be competing for a floor-backfill slot.
    #
    # Floor-guarded (floor=2, log-and-skip on thin), so a thin drop reads as noise rather than
    # starving the need. Deliberately NOT source-aware: both age items observed this round arrived
    # via Kith (which carries Kith Kids), but Kith served 3 distinct titles across the reports on
    # disk and 2 are legitimate adult sneakers — a source gate is 67% collateral on measured
    # evidence, and a Kith+Timberland pairing still fails open on the same boot from any other
    # retailer. The source pattern is evidence; the title is the mechanism.
    if cfg.audience_age:
        _a_before = products
        products = drop_age_items(products)
        if counters is not None:
            counters["audience_age"] = _stage_counter(_a_before, products)

    # gate_mode=floor applies BOTH post-fetch floors per-spec even on the plain
    # brand_gate config: the budget/color floor and the legitimacy floor. The
    # brand_gate_filtered config applies the budget floor to every spec; an explicit
    # legitimacy_filter flag forces the legitimacy floor on every spec.
    if cfg.constraint_filter or apply_floor:
        before = products
        products = _apply_constraint_filter(products, spec, counters=counters)
        if counters is not None:
            counters["constraint_filter"] = _stage_counter(before, products)
    if cfg.legitimacy_filter or apply_floor:
        before = products
        products = _apply_legitimacy_filter(products)
        if counters is not None:
            counters["legitimacy_filter"] = _stage_counter(before, products)
    if cfg.knowledge_rules and rule_excludes:
        before = products
        products = _apply_knowledge_filter(products, rule_excludes)
        if counters is not None:
            counters["knowledge_filter"] = _stage_counter(before, products)
    # CD Pass D (D1): symmetric, QUERY-DERIVED fit guard. The knowledge filter above only
    # drops the TIGHT side (a trend rule's authored exclude_terms); this drops any cut that
    # CONTRADICTS the fit the query actually asked for — in either direction. Keyed off
    # `fit_default`, so it is taste-correct for free: a streetwear "baggy trouser" query
    # carries no straight-fit rule (see mart_rules.shape_query's taste override) and the
    # guard no-ops, while Theo's "straight fit trousers" query drops a baggy result.
    if cfg.fit_guard and fit_default:
        before = products
        products = _apply_fit_guard(products, fit_default)
        if counters is not None:
            counters["fit_guard"] = {**_stage_counter(before, products), "fit_default": fit_default}
    # CD #233 item 1: source-quality — floor-backed DROP of pure-P2P resale (Poshmark/eBay/
    # Grailed) + retailer-rank demote of factory/outlet + mixed marketplaces. Runs BEFORE
    # graph_prefer so the graph-first reorder sorts the resale-free set; on non-feed callers
    # it stands alone (the shop/look paths invoke `_apply_source_quality` directly).
    # R3 Pass B (Step 15 / Marcus D1) — the ceiling the discount-tier lift is keyed on. REUSED from
    # the gate's own resolution (`counters["brand_gate"]["budget_ceiling"]`) rather than derived a
    # second time: two independent ceilings for one need is exactly how a demote and a lift end up
    # disagreeing about the same product. Falls back to the shared resolver when the gate did not
    # run for this spec (open intent, gate_mode=none).
    lift_ceiling: float | None = None
    if cfg.source_quality or cfg.graph_prefer:
        gate_dbg = (counters or {}).get("brand_gate") or {}
        lift_ceiling = gate_dbg.get("budget_ceiling")
        if lift_ceiling is None:
            from services.mart.harness.brand_gate import resolve_budget_ceiling

            lift_ceiling = resolve_budget_ceiling(spec, graph=_safe_graph())
    if cfg.source_quality:
        before = products
        products = _apply_source_quality(products, ceiling=lift_ceiling, drop_low_credibility=cfg.drop_low_credibility)
        if counters is not None:
            counters["source_quality"] = _stage_counter(before, products)
    # CD #207 P0-A/P0-C: taste-aware sourcing — graph-brand-first reorder + away-demote +
    # drop explicit rejections. Last so it reorders the already-floored set; the top pick
    # build_feed surfaces is then graph-sourced + on-taste. Reads spec.user_context signals.
    if cfg.graph_prefer:
        before_order = [p.product_id for p in products]
        products = _apply_taste_sourcing(products, spec, _safe_graph(), counters=counters, ceiling=lift_ceiling)
        if counters is not None:
            counters["graph_prefer"] = {
                "reordered": [p.product_id for p in products] != before_order,
                "count": len(products),
            }
        # R5 Pass C §22a — THE FLOOR. A register wipe may not ship short until the need has been
        # asked a second time.
        #
        # The filter and the floor are one change (CD board id 5, Ruling 3) and this is the seam
        # where they meet. The wipe fires exactly where the pool was measured to be 100% off-graph —
        # Marcus's `boots` and `trousers` — so absorbing M1's ship-short as the default would take a
        # full 7-card post-pivot feed to 5 and call it a fix.
        #
        # WHY THE OPEN WEB IS A DIFFERENT DRAW, not the same one twice. The measured door for the
        # tactical class was the UNGATED CATALOG call (tier 2 fired on both wiped needs and served
        # both). This requery goes to tier 3 with no brand constraint, which is a different index
        # with different inventory — so the second pool is a genuine second opinion rather than a
        # retry of the first.
        #
        # WHAT IT IS NOT: an excuse to serve the register anyway. The axis is re-applied to the
        # second pool, and if that is also wholly register-matched the need ships short under M1
        # exactly as before. `register_requery` reports which of the three happened, because "the
        # floor rescued it" and "the floor fired and could not" are different findings and the arc
        # has to be able to tell Marcus which one it measured.
        if allow_requery and not products and ((counters or {}).get("taste_sourcing") or {}).get("register_pool_wipe"):
            q_rw = _gender_query(spec.query, gender)
            # BGX — DO NOT ROUTE THIS THROUGH `_call_search`. It is the same bare shape the
            # empty/thin requery at :1927 had, and that one was a bug — but HERE THE MISSING
            # CATEGORY IS LOAD-BEARING, and that asymmetry is the whole reason this note exists.
            #
            # The paragraph above states the contract: this pull must be "a different index with
            # different inventory", a genuine second opinion rather than "a retry of the first",
            # because the tier-2 ungated Catalog call is precisely the door that already fired on
            # both measured wiped needs. It lands on tier 3 ONLY because `need_category` never
            # arrives: without it `taxonomy_ids_for(None)` is empty, `_tier2` returns before
            # calling, and the need falls to SerpAPI. Pass the category and this becomes a second
            # ungated CATALOG call — exactly the retry R5 Pass C §22a ruled out — and the floor
            # would report a rescue it did not earn.
            #
            # The counter cost is accepted and named rather than hidden: under the hybrid engine
            # this call still lands as needs +1 / no_catalog_brand +1 / tier2_skipped_unmapped +1
            # on `CatalogRetriever.stats`, so a drop where the register floor fires reads one
            # phantom need. `widening=True` would fix that accounting and break the routing above,
            # because the flag currently means both "do not count me" and "use tier 2". Splitting
            # those two meanings is the correct fix and it is NOT taken here — it is a change to a
            # validated surface (§22a) for an accounting nit, and it wants its own measurement.
            raw3 = search_fn(q_rw, None, cfg.max_results, 0, max_price=cap) or []
            second = _apply_gender_filter([Product.from_raw(r) for r in raw3 if isinstance(r, dict)], gender)
            if cfg.source_quality and second:
                second = _apply_source_quality(
                    second, ceiling=lift_ceiling, drop_low_credibility=cfg.drop_low_credibility
                )
            products = _apply_taste_sourcing(second, spec, _safe_graph(), ceiling=lift_ceiling) if second else []
            if counters is not None:
                counters["search_calls"] = counters.get("search_calls", 0) + 1
                counters.setdefault("queries", []).append({"query": q_rw, "brands": None, "fallback": "register_wipe"})
                counters["taste_sourcing"]["register_requery"] = {
                    "fired": True,
                    "fetched": len(second),
                    "rescued": len(products),
                }
    # Phase 3 post-stages (rerank, affiliate_wrap) slot in here.
    return products


def default_search_fn(timeout: float | None = None, max_retries: int | None = None) -> SearchFn:
    """The real engine: SearchService.search_products. Imported lazily so the
    harness core stays import-clean (and unit tests need no SerpAPI).

    `timeout`/`max_retries` default to None -> the BACKGROUND budget
    (`EURA_MART_SERPAPI_TIMEOUT` / `_MAX_RETRIES`: the feed, cron and fixture recorder). The
    conversational shop path passes a shorter voice-scoped budget so a slow SerpAPI call fails
    fast instead of blowing the spoken-response cap.
    """
    import utils.config as _cfg
    from services.mart.search_service import SearchService

    if timeout is None:
        timeout = _cfg.EURA_MART_SERPAPI_TIMEOUT
    if max_retries is None:
        max_retries = _cfg.EURA_MART_SERPAPI_MAX_RETRIES

    service = SearchService(timeout=timeout, max_retries=max_retries)

    def _search(
        query: str, brands: list[str] | None, max_results: int, start: int, max_price: float | None = None
    ) -> list[dict[str, Any]]:
        return service.search_products(
            query=query, brands=brands, max_results=max_results, start=start, max_price=max_price
        )

    return _search
