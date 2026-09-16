"""The Catalog engine: route -> call -> map -> guard -> decide whether to fall back.

INSTRUMENTED ON PURPOSE. The economic case for this whole change rests on a MODELLED fallback
rate of 14-57% from three feeds across two personas, which was explicitly labelled a model
rather than a measurement. Shipping that model without counters would mean never confirming
it. `stats` is what a validation round reads to replace the model with a number.

BRANCH B KEEPS ITS SURVIVORS. When the guarded pool is too thin, SerpAPI backfills — but the
Catalog rows are KEPT rather than discarded. They passed the taxonomy filter and the guard;
there were simply too few. Throwing away measured-good product to hit a count is strictly
worse, and the `engine` field on every row means the mixed pool stays attributable.
NOTE: this rule was proposed during implementation and is pending ratification. It changes
what "fallback" means per need, so any trigger measured per-need should read `engine`.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

from services.mart.first_party import needs_open_web, rank_first_party_first
from services.mart.harness.identity import normalize_key
from services.mart.retrieval.base import ENGINE_CATALOG
from services.mart.retrieval.catalog_client import CatalogClient, CatalogError
from services.mart.retrieval.catalog_mapper import map_products
from services.mart.retrieval.guard import apply_guard
from services.mart.retrieval.router import CATALOG, SERPAPI_PRECALL, SERPAPI_THIN, route
from services.mart.retrieval.taxonomy import taxonomy_ids_for

logger = logging.getLogger(__name__)

# THE OPEN-WEB POOL, sized explicitly. A SerpAPI call that misses its soft deadline is left to
# finish rather than cancelled (requests cannot be interrupted mid-read), so it holds a worker for
# up to the full SerpAPI budget after its caller has moved on. An unbounded or shared pool would let
# those orphans queue new calls behind them until THEIR deadlines passed too, turning a slow SerpAPI
# into a skipped one for everybody. Queue time is measured separately and a call that cannot even
# start inside `_OPENWEB_QUEUE_MAX_WAIT_S` is skipped and counted, not silently timed out.
_OPENWEB_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="openweb")
_OPENWEB_QUEUE_MAX_WAIT_S = 1.0


# THE LEAF IS NOT WHERE MERCHANTS TAG. Measured against Champion's own Shopify shop, 2026-08-31:
#
#     taxonomy_ids=['aa-1-13-14']  (Sweatshirts, the leaf we ask for)   ->  0 rows
#     taxonomy_ids=['aa-1-13']     (Tops, its parent)                   -> 10 rows
#     taxonomy_ids=[]              (no filter)                          -> 10 rows
#
# The ten are "Powerblend Crewneck Sweatshirt, C Logo" and its siblings — real Champion
# sweatshirts, in Champion's own store, invisible to a query for sweatshirts. The merchant tagged
# them at Tops and never went a level deeper, which is ordinary: the leaf is optional and plenty
# of shops stop at the parent.
#
# What that cost: the tier-1 gated call returned nothing, Branch B read that as "this brand has no
# stock here", and broadened to the UNGATED tier-2 lane — which for "champion sweatshirt" is
# university bookstores and licensed-merch printers. Five of them shipped. The brand's own shop was
# one taxonomy level away the whole time.
#
# So a zero under a leaf filter is retried at the parent BEFORE the need is broadened. It cannot
# make a non-empty result worse — it only ever runs when the alternative is losing the shop — and
# it costs one Catalog call (not a SerpAPI call) on a path that was about to make one anyway.
def _parent_taxonomy_ids(taxonomy_ids: list[str]) -> list[str]:
    """`['aa-1-13-14'] -> ['aa-1-13']`. Empty when nothing has a parent to climb to."""
    out: list[str] = []
    for tid in taxonomy_ids or []:
        head, sep, _tail = str(tid).rpartition("-")
        if sep and head and head not in out:
            out.append(head)
    return out


_UNCONFIGURED_LOGGED = False


def _log_if_unconfigured(client: Any) -> None:
    """ERROR once per process when the Catalog engine is selected without credentials.

    Every call would otherwise fail and fall back per need, logged as a per-need warning that
    reads like a transient blip — the configuration fault itself was never named."""
    global _UNCONFIGURED_LOGGED
    if _UNCONFIGURED_LOGGED or getattr(client, "configured", True):
        return
    _UNCONFIGURED_LOGGED = True
    from services.mart.retrieval.catalog_client import CATALOG_NOT_CONFIGURED

    logger.error("catalog_not_configured: %s — every need will fall back to SerpAPI", CATALOG_NOT_CONFIGURED)


class CatalogRetriever:
    """Catalog-primary retrieval with an optional SerpAPI fallback.

    `fallback_enabled` distinguishes the two flag values: `hybrid` (the shipping mode) falls
    back, `catalog` (test isolation only) does not.
    """

    name = ENGINE_CATALOG
    # Read by `factory.get_search_fn` (which in turn is asked by `engine._call_search`). Absence
    # means "do not pass me the flag", which is how SerpApiRetriever and every test fake opt out
    # without a signature change.
    accepts_widening = True
    # Board 26/27. Same opt-in contract, and only THIS retriever advertises it: SerpAPI carries
    # gender in the query text, not in a filter.
    accepts_gender = True

    def __init__(
        self,
        *,
        fallback_enabled: bool = True,
        client: Any = None,
        serpapi: Any = None,
        graph: Any = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        openweb_soft_deadline: float | None = None,
    ):
        self.fallback_enabled = fallback_enabled
        # None (feed, harness, fixtures) keeps SerpAPI fully synchronous. The chat path passes
        # EURA_SHOP_OPENWEB_SOFT_DEADLINE_S, where a person is waiting on the answer.
        self._openweb_soft_deadline = openweb_soft_deadline
        self._client = client
        self._serpapi = serpapi
        self._graph = graph
        # FORWARDED TO THE SERPAPI LEG, which this retriever falls back to constantly. They used
        # to stop at `factory.get_retriever` — it passed them on the `serpapi` branch and dropped
        # them here — so `EURA_SHOP_SERPAPI_TIMEOUT` was dead config on the hybrid engine prod
        # actually runs, and the voice path silently used SearchService's 15s/2 env defaults.
        # 15s x 3 attempts + 1.8s backoff is 46.8s against a 25s EURA_SHOP_SEARCH_TIMEOUT ceiling:
        # a genuinely slow query was cancelled mid-retry and the whole shop turn was lost with no
        # results and no explanation.
        self._timeout = timeout
        self._max_retries = max_retries
        self.stats: Counter[str] = Counter()

    # --- lazily built collaborators, so an offline import costs nothing --------------------
    @property
    def client(self):
        if self._client is None:
            if self._timeout is None:
                self._client = CatalogClient()
            else:
                # A caller-scoped budget (the shop path) bounds the Catalog leg too; its 30s
                # default alone outlasts the 25s shop ceiling. The feed passes no budget.
                import utils.config as cfg

                self._client = CatalogClient(timeout=cfg.EURA_SHOP_CATALOG_TIMEOUT)
            _log_if_unconfigured(self._client)
        return self._client

    @property
    def serpapi(self):
        if self._serpapi is None:
            from services.mart.retrieval.serpapi_retriever import SerpApiRetriever

            self._serpapi = SerpApiRetriever(timeout=self._timeout, max_retries=self._max_retries)
        return self._serpapi

    def _serp(self, query, brands, max_results, start, max_price, need_category, reason, *, count: bool = True):
        """`count=False` when the caller has ALREADY recorded the route reason. See the Branch A
        call site: the reason describes the routing DECISION, not which engine ended up serving, so
        it is counted at the decision and must not be counted a second time here."""
        if count:
            self.stats[reason] += 1
        if not self.fallback_enabled:
            return []
        return self.serpapi.search(query, brands, max_results, start, max_price=max_price, need_category=need_category)

    def _serp_soft(
        self, query, brands, max_results, start, max_price, need_category, *, have: str
    ) -> list[dict[str, Any]] | None:
        """SerpAPI under the soft deadline, for a caller that already HOLDS rows. None = use them.

        Without a configured deadline this is the plain synchronous `_serp` (never None), so every
        non-chat caller is byte-identical. `have` names what the caller falls back to, for the log.
        """
        if self._openweb_soft_deadline is None or not self.fallback_enabled:
            return self._serp(query, brands, max_results, start, max_price, need_category, "", count=False)
        started = threading.Event()
        t_submit = time.monotonic()
        timing: dict[str, float] = {}

        def _run():
            timing["queue_wait"] = time.monotonic() - t_submit
            started.set()
            return self._serp(query, brands, max_results, start, max_price, need_category, "", count=False)

        future = _OPENWEB_POOL.submit(_run)
        if not started.wait(_OPENWEB_QUEUE_MAX_WAIT_S) and future.cancel():
            self.stats["serp_skipped_pool_full"] += 1
            logger.info(
                "retrieval_route serp_skipped=pool_full need=%r queue_wait_ms=%d serving=%s",
                need_category,
                round((time.monotonic() - t_submit) * 1000),
                have,
            )
            return None
        remaining = max(0.0, self._openweb_soft_deadline - (time.monotonic() - t_submit))
        try:
            return future.result(timeout=remaining)
        except FutureTimeout:
            self.stats["serp_soft_deadline"] += 1
            logger.info(
                "retrieval_route serp_soft_deadline=1 need=%r queue_wait_ms=%d serp_wait_ms=%d serving=%s",
                need_category,
                round(timing.get("queue_wait", 0.0) * 1000),
                round((time.monotonic() - t_submit - timing.get("queue_wait", 0.0)) * 1000),
                have,
            )
            return None
        except Exception:  # noqa: BLE001 — the rows in hand still serve
            logger.warning("retrieval_route serp_soft_error need=%r", need_category, exc_info=True)
            return None

    def _accessories_race(self, query, brands, max_results, start, max_price, gender) -> list[dict[str, Any]]:
        """Generic accessories: SerpAPI and an UNTYPED Catalog call, raced under the soft deadline.

        `accessories` has no taxonomy node, so `_tier2` never ran for it and every belt, watch and
        tote waited on SerpAPI alone — the commerce probe lost five of them to 24s timeouts. The
        user's own words are the precision control on an untyped call (see `_tier2`). SerpAPI rows
        still win when they arrive in time; the served counters say which lane carried the need.
        """
        t0 = time.monotonic()
        future = _OPENWEB_POOL.submit(
            self._serp, query, brands, max_results, start, max_price, "accessories", "", count=False
        )
        catalog = self._tier2(query, max_results, None, gender=gender, max_price=max_price)
        remaining = max(0.0, (self._openweb_soft_deadline or 0.0) - (time.monotonic() - t0))
        try:
            # With nothing from Catalog there is nothing to fall back to: wait SerpAPI's own budget.
            serp = future.result(timeout=remaining if catalog else None)
        except FutureTimeout:
            serp = None
        except Exception:  # noqa: BLE001
            logger.warning("retrieval_route accessories_serp_error", exc_info=True)
            serp = None
        if serp:
            self.stats["accessories_serp_served"] += 1
            served = "serpapi"
        elif catalog:
            self.stats["accessories_catalog_served"] += 1
            served = "catalog"
        else:
            served = "none"
        logger.info(
            "retrieval_route branch=A accessories_race served=%s catalog=%d serp=%s ms=%d",
            served,
            len(catalog),
            "late" if serp is None and catalog else len(serp or []),
            round((time.monotonic() - t0) * 1000),
        )
        return serp or catalog or []

    def _tier2(
        self,
        query: str,
        max_results: int,
        need_category: str | None,
        *,
        widening: bool = False,
        gender: str | None = None,
        max_price: float | None = None,
    ) -> list[dict[str, Any]]:
        """TIER 2 — the same query against 2M+ Shopify merchants, with no brand filter.

        R4 Pass B, Marcus's waterfall ruling. Tier 1 is the vouched-brand call; tier 3 (SerpAPI)
        exists for brands that are not on Shopify at all. Between them there was nothing, so a need
        the 28 GID brands could not fill went straight to the open web — which is why a demoted
        brand disappeared instead of being replaced by another on-lane merchant, and why the feed
        ran short. The brand graph steers first; if that is thin, the query does the work.

        NO CLIENT CHANGE IS NEEDED FOR THIS. `CatalogClient.search` already treats `shops` as
        optional and only sets `filters.shops` when it is truthy, so omitting it IS the ungated
        call. The `available` / `ships_to` filters and the `Target gender` attribute live in the base
        request body outside that branch, so they survive ungating for free — worth stating, because
        gender is the one filter whose loss would be a trust failure rather than a quality one.
        (Board 26/27: that attribute is caller-supplied and validated now rather than hardcoded to
        male. It still lives in the base body, so this paragraph's guarantee is unchanged — what
        changed is which gender it carries, and it must be threaded to BOTH tiers or a women's feed
        would come back gated-correct and ungated-wrong.)

        THE TAXONOMY MAPPING IS MANDATORY HERE, and that is the whole safety argument. Gated, an
        unmapped category is safe by accident: the pool is bounded by a handful of merchants and the
        silhouette guard can cover the rest. Ungated and unmapped, it is a bare query across 2M
        merchants with a title regex as the only precision control. So an unmapped category takes no
        tier-2 call at all and falls through to tier 3, where SerpAPI's own relevance does the job it
        already does. Measured coverage is 11 of 17 need categories; `accessories` is separately
        precalled to SerpAPI on its own measured rule, leaving dress_shoes, loafers, sweatpants,
        watches and jewelry — every one a category where `taxonomy.py` and `guard.py` both document
        the weakest precision.

        SUBSTITUTION SHOULD FALL RATHER THAN RISE, which is counter-intuitive enough to record. The
        guard's 27% figure was measured under GID gating, where `taxonomy.py` documents the exact
        mechanism: a gated shop that does not stock the silhouette returns the nearest thing it DOES
        stock. That pressure is an artefact of confining the search to a few merchants — across 2M
        the requested silhouette exists, so the engine has no reason to substitute. Stated as a
        hypothesis rather than a fact: it wants measuring on the first validation run, and the
        counters below are what will measure it.

        Returns guarded rows, or [] for any reason the caller should treat as "tier 2 could not
        serve" — flag off, no taxonomy mapping, or a transport failure. A CatalogError here is NOT
        allowed to fail the need: tier 3 is still underneath it.

        `widening` (BGX) namespaces the one DECISION counter here. `tier2_skipped_unmapped` feeds
        `_catalog_delta`'s `why` block, which is read as per-NEED fallback attribution — so a
        widening pull that found no taxonomy mapping must not land in it and make a served need
        look like a blocked one. The VOLUME counters below stay shared on purpose: a tier-2 call
        costs the same whoever asked for it, and `catalog_api_calls` must not understate spend."""
        import utils.config as cfg

        if not getattr(cfg, "EURA_CATALOG_TIER2_UNGATED", False):
            return []
        taxonomy_ids = taxonomy_ids_for(need_category)
        if not taxonomy_ids and need_category:
            # A NAMED category that this file has no node for (dress_shoes, loafers, sweatpants).
            # The ruling above stands for these: `taxonomy.py` records that guessing a node could
            # zero the category, and the caller knows what it asked for, so SerpAPI's relevance is
            # the safer instrument.
            self.stats["widening_tier2_skipped_unmapped" if widening else "tier2_skipped_unmapped"] += 1
            return []
        if not taxonomy_ids:
            # NO category at all — a free-text conversational query ("balaclava", "cargos", "tops",
            # "carhartt wip"). Different case from the one above and it deserves the opposite
            # answer: there is no category to guess wrong, the user's own words ARE the precision
            # control, and skipping the call sent every such query to the open web. Measured
            # against live Catalog with no filter: balaclava 313ms and real balaclavas, cargo
            # pants 559ms, leggings 627ms, "carhartt wip jacket" 446ms — against 13.5s and 32s on
            # the SerpAPI path for the same asks, which is past the 25s background ceiling that
            # cancels the search and loses it entirely. Shopify first, SerpAPI as the fallback.
            self.stats["tier2_untyped_calls"] += 1
        try:
            raw = self.client.search(
                query, shops=None, taxonomy_ids=taxonomy_ids, limit=max_results, gender=gender, max_price=max_price
            )
            self.stats["tier2_calls"] += 1
        except CatalogError as exc:
            # Same discipline as the tier-1 call: a transport failure is not a coverage finding,
            # and it must not be able to empty a need that tier 3 could still serve.
            logger.warning("tier2_call_failed need=%r error=%s", need_category, exc)
            self.stats["tier2_error"] += 1
            return []
        rows = map_products(raw, need_category=need_category, tier=2)
        self.stats["tier2_products"] += len(rows)
        kept, flagged = apply_guard(rows, need_category, gender or "")
        self.stats["tier2_guard_drops"] += len(flagged)
        logger.info(
            "retrieval_route engine=catalog tier=2 need=%r products=%d kept=%d", need_category, len(rows), len(kept)
        )
        return kept

    def search(
        self,
        query: str,
        brands: list[str] | None,
        max_results: int,
        start: int,
        max_price: float | None = None,
        *,
        need_category: str | None = None,
        widening: bool = False,
        gender: str | None = None,
    ) -> list[dict[str, Any]]:
        import utils.config as cfg

        # --- BGX: the WIDENING pull. A second call inside a need, not a need. ----------------
        # `engine._call_search` sets this on the open requery — the ungated re-pull fired when the
        # gated pool came back thinner than `requery_below`. It arrives with `brands=None` on
        # purpose and it must be accounted for differently from a first call on two counters:
        #
        #   `needs`            — the denominator of `fallback_rate_pct`. A widening call is the
        #                        SAME need asking again. Counting it would let the widening
        #                        mechanism improve its own reported rate, which is the one
        #                        direction `stats_summary` documents the rate as never allowed
        #                        to drift.
        #   `no_catalog_brand` — the caller passed no brands DELIBERATELY. A brand steer that was
        #                        never attempted is not a brand steer that failed, and this is the
        #                        counter the tier-1 regression was read off. Letting a widening
        #                        call bump it would make the instrument report the opposite of the
        #                        truth a second time, one cause over.
        #
        # Everything else it does is ordinary: tier 2 first (the whole point — ungated Shopify IS
        # Catalog, so widening stays on the primary engine), tier 3 underneath when the category is
        # unmapped or tier 2 comes back empty.
        if widening:
            self.stats["widening_calls"] += 1
            tier2 = self._tier2(query, max_results, need_category, widening=True, gender=gender, max_price=max_price)
            if tier2:
                self.stats["widening_served_tier2"] += 1
                return tier2
            logger.info("retrieval_route engine=serpapi widening=1 need=%r", need_category)
            rows = self._serp(query, None, max_results, start, max_price, need_category, "widening", count=False)
            if rows:
                # Counted where it actually SERVED, matching `tier2_served_branch_b`'s discipline.
                # `catalog` mode (fallback off) returns [] from `_serp`, and a served counter that
                # moves on an empty return would report an isolation run as SerpAPI-backfilled.
                self.stats["widening_served_serpapi"] += 1
            return rows

        self.stats["needs"] += 1

        # --- Branch A: pre-call. Costs nothing. -------------------------------------------
        decision = route(brands, need_category, graph=self._graph, fallback_enabled=self.fallback_enabled)
        if decision.engine == SERPAPI_PRECALL:
            # TIER 2 BEFORE TIER 3 ON BRANCH A TOO (CD ruling, id 6). This branch is the LARGER
            # tier-2 opportunity, not the smaller one: a need whose steered brands carry no GID —
            # 19% of needs measured — currently never touches Catalog at all, and it is exactly the
            # population an ungated call serves best, because there is no brand constraint to lose.
            # `accessories` reaches here too and is correctly excluded twice over: it has no
            # taxonomy mapping, and its own measured rule (3 of 3 feed failures) put it here.
            #
            # THE ROUTE REASON IS COUNTED HERE, BEFORE tier 2 gets a chance to serve. It describes
            # the DECISION — this need had no Catalog-routable brand — and that stays true whether
            # tier 2 rescues it or SerpAPI does. Counting it inside `_serp` instead (as it was) made
            # `no_catalog_brand` silently read 0 the moment tier 2 started absorbing Branch A, which
            # is a diagnostic quietly reporting the opposite of the truth: the needs still had no
            # routable brand, they just stopped reaching SerpAPI. Caught by
            # `test_mixed_branches_under_concurrency_are_each_counted`, which exists to assert that
            # every branch lands on the right counter.
            self.stats[decision.reason] += 1
            tier2 = self._tier2(query, max_results, need_category, gender=gender, max_price=max_price)
            if tier2:
                # BRANCH A2 — tier 2 answered, but did it answer about the BRAND THEY NAMED?
                #
                # Tier 2's own justification on this branch is that there is "no brand constraint
                # to lose". That holds for a generated need ("trousers") and fails for a named one
                # ("uniqlo pants"): Shopify Catalog is a catalog of Shopify MERCHANTS, so a brand
                # that is not one comes back as other people's storefronts reselling it. Measured
                # live: uniqlo 12 rows / 7 sellers / 0 first-party, nike 12/8/0, zara 12/8/0 —
                # against taylor stitch 12/1/12.
                #
                # The thinness check below cannot catch this: an ungated Shopify search is never
                # thin, so the need fails CONFIDENTLY and never reaches the open web.
                #
                # The tier-2 rows are KEPT and returned alongside. Uniqlo pants from a third party
                # beat no Uniqlo pants; the open-web call is a supplement, not a replacement, and
                # `rank_first_party_first` puts the brand's own storefront on top when there is one.
                if self.fallback_enabled and needs_open_web(query, tier2):
                    self.stats["branch_a_no_first_party"] += 1
                    serp = self._serp_soft(query, brands, max_results, start, max_price, need_category, have="tier2")
                    if serp:
                        self.stats["branch_a_first_party_backfilled"] += 1
                        return rank_first_party_first(serp + tier2, query)[:max_results]
                self.stats["tier2_served_branch_a"] += 1
                return tier2
            if need_category == "accessories" and self._openweb_soft_deadline is not None and self.fallback_enabled:
                return self._accessories_race(query, brands, max_results, start, max_price, gender)
            logger.info("retrieval_route engine=serpapi branch=A reason=%s need=%r", decision.reason, need_category)
            return self._serp(query, brands, max_results, start, max_price, need_category, decision.reason, count=False)

        if decision.engine == CATALOG and not decision.shop_gids:
            # catalog-only mode with nothing routable. Report rather than pretend.
            self.stats["no_catalog_brand"] += 1
            # ...but TIER 2 IS CATALOG, so an isolation run must give it its chance. `catalog` mode
            # exists so `compare_engines` and the contract test can measure ONE engine's coverage;
            # skipping tier 2 here would have made every future A/B report tier-1 coverage under the
            # label "Catalog" and understate the engine against SerpAPI. Same class as the counter
            # bug above — a measurement quietly answering a different question than the one asked.
            return self._tier2(query, max_results, need_category, gender=gender, max_price=max_price)

        # --- the Catalog call --------------------------------------------------------------
        taxonomy_ids = taxonomy_ids_for(need_category) if getattr(cfg, "EURA_CATALOG_TAXONOMY_FILTER", True) else []
        if need_category and not taxonomy_ids:
            self.stats["taxonomy_unmapped"] += 1

        try:
            raw = self.client.search(
                query,
                shops=decision.shop_gids,
                taxonomy_ids=taxonomy_ids,
                limit=max_results,
                gender=gender,
                max_price=max_price,
            )
            self.stats["catalog_calls"] += 1
        except CatalogError as exc:
            # A transport failure is NOT a coverage finding. Fall back and count it separately
            # so a broken key never reads as "Catalog has no products". The counter is bumped
            # by `_serp` via the reason string — incrementing it here as well would double-count,
            # and a counter that lies is worse than no counter when it is the number the
            # economic case gets confirmed against.
            #
            # R5 PASS C §24 — TIER 2 BEFORE TIER 3 HERE TOO. This was the one fallback route that
            # skipped `_tier2` and went straight to the open web. Every other route reaches it (the
            # Branch A precall above, the catalog-only branch, and Branch B below), so a tier-1
            # TRANSPORT failure degraded the need by two tiers where every other cause degrades it
            # by one — and tier 2 is a different call to a different endpoint, so a tier-1 failure
            # says nothing about whether it would have worked.
            #
            # WHAT IT CHANGES ON THE NUMBERS: nothing measured. `catalog_error` is 0 on all six
            # Richard drops and on both live Marcus drops. This ships because it is three lines and
            # it is correct, not because it moves a rate.
            logger.warning("catalog_call_failed need=%r error=%s", need_category, exc)
            tier2 = self._tier2(query, max_results, need_category, gender=gender, max_price=max_price)
            if tier2:
                self.stats["tier2_served_after_catalog_error"] += 1
                self.stats["catalog_error"] += 1  # the DECISION still happened; count it once, here
                return tier2
            return self._serp(query, brands, max_results, start, max_price, need_category, "catalog_error")

        if not raw and taxonomy_ids and getattr(cfg, "EURA_CATALOG_TAXONOMY_PARENT_RETRY", True):
            parents = _parent_taxonomy_ids(taxonomy_ids)
            if parents:
                try:
                    raw = self.client.search(
                        query,
                        shops=decision.shop_gids,
                        taxonomy_ids=parents,
                        limit=max_results,
                        gender=gender,
                        max_price=max_price,
                    )
                    self.stats["catalog_calls"] += 1
                    if raw:
                        self.stats["taxonomy_parent_rescued"] += 1
                        logger.info(
                            "taxonomy_parent_retry need=%r leaf=%s parent=%s rescued=%d",
                            need_category,
                            taxonomy_ids,
                            parents,
                            len(raw),
                        )
                except CatalogError as exc:  # the leaf already returned nothing; keep going
                    logger.warning("taxonomy_parent_retry_failed need=%r error=%s", need_category, exc)

        rows = map_products(raw, need_category=need_category, tier=1)
        self.stats["catalog_products"] += len(rows)

        kept, flagged = apply_guard(rows, need_category, gender or "")
        self.stats["guard_drops"] += len(flagged)
        if flagged:
            self.stats[f"guard_drops:{need_category}"] += len(flagged)

        # --- B3: THE DUAL CALL. Turn the tier-1 gate from a WALL back into a BIAS. ------------
        #
        # `resolve_shop_gids` intersects the gate's <=6 selected brands with the 65 graph rows
        # carrying a shopify_gid, and this call is then scoped `shops=[those gids]`. The response
        # is 100% curated brands BY CONSTRUCTION — there is no ranking stage to blame, the other
        # brands were never candidates. MEASURED 2026-08-27: 83% of needs route this way, to a
        # mean of 2.73 reachable brands, and the feed came back 86-97% brand-graph brands.
        #
        # VARIANT B, NOT A. The ungated call is issued only where the gate reached <=2 brands —
        # 40 of 88 gated needs (45%) — rather than for every routed need. The constraint is not
        # money, it is the ~1.8 calls/sec account-wide ceiling `catalog_client._SHARED_LIMITER`
        # enforces process-wide: variant A takes a drop from ~14.5 to ~29 serialised Catalog
        # calls and cuts process-wide drop throughput from ~7.5/min to ~3.7/min. Variant B lands
        # at ~21 (~5.1/min). The <=2-brand cells are also where the damage is concentrated: 8
        # cells are gated to exactly one brand, where no rerank can help at all.
        #
        # THE MERGE IS THE POINT, AND SO IS WHAT COMES AFTER IT. Widening the pool here is not
        # enough on its own — `engine._apply_taste_sourcing` sorts on
        # `(-taste_tier, not in_graph, retailer_rank, i)` and `feed.build_feed` then cuts to
        # per_need + reserve_per_need = 3. So every off-graph row this adds sorts BELOW every
        # graph row at the same taste tier and is discarded before the blend layer ever sees it.
        # That is why the reservation rule ships in the same change (see `feed._rotate_picks`);
        # measured, a dual call without it moves nothing.
        if (
            getattr(cfg, "EURA_CATALOG_DUAL_CALL", False)
            and self.fallback_enabled
            and len(decision.shop_gids) <= int(getattr(cfg, "EURA_CATALOG_MIN_BRANDS", 2))
        ):
            self.stats["dual_call_eligible"] += 1
            ungated = self._tier2(query, max_results, need_category, gender=gender, max_price=max_price)
            if ungated:
                # Same dedup key as Branch B, and for the same measured reason: Catalog assigns
                # DISTINCT ids to colourway siblings carrying IDENTICAL titles, so an id-based
                # dedup is a no-op and would let the duplicates through.
                seen = {normalize_key(r.get("title") or "") for r in kept}
                fresh = [r for r in ungated if normalize_key(r.get("title") or "") not in seen]
                self.stats["dual_call_deduped"] += len(ungated) - len(fresh)
                if fresh:
                    self.stats["dual_call_widened"] += 1
                    self.stats["dual_call_added"] += len(fresh)
                    logger.info(
                        "retrieval_route engine=catalog dual_call need=%r gated=%d added=%d gids=%d",
                        need_category,
                        len(kept),
                        len(fresh),
                        len(decision.shop_gids),
                    )
                    # Gated survivors still LEAD: they are brand-direct, vouched and passed both
                    # filters. The ungated half extends the pool behind them, exactly as Branch B
                    # keeps its survivors first.
                    kept = kept + fresh

        # --- Branch B: post-call. Costs both. ---------------------------------------------
        minimum = int(getattr(cfg, "EURA_CATALOG_MIN_SURVIVING", 3))

        # BRAND THINNESS (B1). `EURA_CATALOG_MIN_SURVIVING` counts PRODUCTS, and that is the hole
        # the brand-provenance audit found: a need gated to ONE routable brand that comes back
        # with ten of that brand's shirts is never "thin", so Branch B never fires and the need
        # ships from a one-brand pool. MEASURED over 162 persona x category cells, 19 (12%)
        # resolve to exactly one routable brand; per-need over six live drops, 40 of 88 gated
        # needs were gated to two or fewer.
        #
        # Counted on what actually CAME BACK, not on the gate's selection: a gate that steered to
        # three brands where only one has stock is the same starved pool as a gate that steered to
        # one, and only the response can tell the difference.
        #
        # Threshold 2, not 3 — 3 would fire on the whole <=2-brand population, which is the
        # dual-call lever's job (`EURA_CATALOG_DUAL_CALL`) at that lever's risk level and without
        # its merge discipline. See utils/config.
        brand_thin = False
        if getattr(cfg, "EURA_CATALOG_BRAND_THINNESS", False) and kept:
            min_brands = int(getattr(cfg, "EURA_CATALOG_MIN_BRANDS", 2))
            distinct = {normalize_key(str(r.get("brand") or r.get("source") or "")) for r in kept} - {""}
            brand_thin = len(distinct) < min_brands
            if brand_thin:
                self.stats["brand_thin"] += 1
                logger.info(
                    "retrieval_route branch=B reason=brand_thin need=%r products=%d brands=%d min=%d",
                    need_category,
                    len(kept),
                    len(distinct),
                    min_brands,
                )

        if (len(kept) < minimum or brand_thin) and self.fallback_enabled:
            # TIER 2 BEFORE TIER 3. Same threshold, deliberately — `EURA_CATALOG_MIN_SURVIVING` is
            # already calibrated to mean "this pool is too thin to serve", which is exactly the
            # broadening trigger, and a second constant would be a second definition of thin that
            # could drift. Only the ACTION changes.
            tier2 = self._tier2(query, max_results, need_category, gender=gender, max_price=max_price)
            if tier2:
                logger.info(
                    "retrieval_route engine=catalog branch=B reason=broadened need=%r gated=%d ungated=%d",
                    need_category,
                    len(kept),
                    len(tier2),
                )
                # Gated survivors STILL lead, for the reason Branch B already keeps them: they are
                # brand-direct, vouched, and passed both filters. Tier 2 extends the pool behind
                # them. It must be deduped: an ungated search over 2M merchants legitimately
                # re-finds the very products the gated call just returned, and shipping a need two
                # copies of one product to hit a count is the failure this tier exists to prevent.
                #
                # ON NORMALISED TITLE, NOT PRODUCT ID, matching `map_products` and
                # `harness.identity.product_identity` — the key the no-repeat window and every
                # downstream dedup pass already speak. The mapper's own docstring is the reason:
                # Catalog assigns DISTINCT ids to colourway siblings carrying IDENTICAL titles, so
                # an id-based dedup is a measured no-op (0 of 96 rows) and would let exactly the
                # duplicates this needs to catch straight through. `map_products` dedupes WITHIN
                # each result set; nothing dedupes ACROSS the two, which is what this is for.
                seen = {normalize_key(r.get("title") or "") for r in kept}
                fresh = [r for r in tier2 if normalize_key(r.get("title") or "") not in seen]
                self.stats["tier2_deduped"] += len(tier2) - len(fresh)
                combined = kept + fresh
                # Satisfied only when the reason it fired is actually FIXED. A brand-thin need
                # that broadened into ten more products from the same single brand is still
                # brand-thin, and returning here would report it as served while shipping exactly
                # the pool the trigger exists to escape.
                combined_ok = len(combined) >= minimum
                if brand_thin:
                    min_brands = int(getattr(cfg, "EURA_CATALOG_MIN_BRANDS", 2))
                    combined_brands = {
                        normalize_key(str(r.get("brand") or r.get("source") or "")) for r in combined
                    } - {""}
                    combined_ok = combined_ok and len(combined_brands) >= min_brands
                if combined_ok:
                    # Counted ONLY here — where tier 2 actually satisfied the need and no SerpAPI
                    # call follows. Incrementing at the top of this block would count a need that
                    # broadened AND still fell through as Catalog-served, which is the direction
                    # `fallback_rate_pct` is documented as never being allowed to drift.
                    self.stats["tier2_served_branch_b"] += 1
                    return combined
                # Still thin even after broadening -> tier 3 underneath both.
                kept = combined
            logger.info(
                "retrieval_route engine=hybrid branch=B reason=thin need=%r kept=%d min=%d",
                need_category,
                len(kept),
                minimum,
            )
            # THE BACKFILL MUST NOT CARRY THE BRAND FILTER IT IS ESCAPING (B1).
            #
            # This call passed `brands` — the same OR-list the gate steered with — so the fallback
            # for "the curated brands could not fill this need" went back out and asked for the
            # curated brands again. `search_service` interpolates it as `query ("A" OR "B" OR ...)`,
            # so tier 3 was re-imposing the exact constraint that made tier 1 thin.
            #
            # Passing None here is what makes Branch B an actual escape hatch rather than a
            # second attempt at the same question. The gated survivors still LEAD the returned
            # pool (`kept + backfill`), and `graph_prefer` still ranks the union downstream, so the
            # curated brands keep their precedence — they just stop being the only candidates.
            #
            # Behind the same flag as the brand-thinness trigger: both halves of B1 land together
            # or the trigger fires more often and still can't reach anything new.
            thin_brands = None if getattr(cfg, "EURA_CATALOG_BRAND_THINNESS", False) else brands
            if kept and self._openweb_soft_deadline is not None:
                # Survivors in hand: they serve if the open web is late. Route reason counted here, once.
                self.stats[SERPAPI_THIN] += 1
                backfill = (
                    self._serp_soft(query, thin_brands, max_results, start, max_price, need_category, have="kept") or []
                )
            else:
                backfill = self._serp(query, thin_brands, max_results, start, max_price, need_category, SERPAPI_THIN)
            # Survivors FIRST: they are brand-direct, carry a live checkout URL, and passed
            # both filters. The backfill extends the pool rather than replacing it.
            return kept + backfill

        self.stats["served_by_catalog"] += 1
        return kept

    def stats_summary(self) -> dict[str, Any]:
        """Flat counters for a validation round. `fallback_rate` is the number that replaces
        the modelled 14-57% band with a measurement."""
        needs = self.stats["needs"] or 1
        # Derived as the COMPLEMENT of served_by_catalog rather than by summing named reasons.
        # Summing reasons undercounts the moment a new reason string is added — the first
        # version summed three and missed `no_catalog_brand` and `catalog_error`, reporting
        # 20% on a run where 4 of 5 needs fell back. This is the number the $75-tier decision
        # gets made against, so it must not be able to drift below the truth.
        #
        # R4 Pass B: a TIER 2 need is Catalog-served too, and it must not read as a fallback. The
        # two tier-2 counters are only incremented where the need was actually satisfied without a
        # SerpAPI call — a Branch B need that broadened and STILL fell through increments neither,
        # so this cannot drift below the truth in the direction the docstring forbids.
        # R5 Pass C §24: a need tier 2 rescued from a tier-1 TRANSPORT failure is Catalog-served, on
        # the same rule as the other two tier-2 counters — it was satisfied without a SerpAPI call.
        served = (
            self.stats["served_by_catalog"]
            + self.stats["tier2_served_branch_a"]
            + self.stats["tier2_served_branch_b"]
            + self.stats["tier2_served_after_catalog_error"]
        )
        fell_back = needs - served
        return {
            **dict(self.stats),
            "fallback_rate_pct": round(100.0 * fell_back / needs, 1),
            # Kept SPLIT rather than merged into one served figure: the whole economic argument for
            # tier 2 is how much of the fallback it absorbs, and a single number cannot say that.
            "served_by_catalog_tier1": self.stats["served_by_catalog"],
            "served_by_catalog_tier2": (
                self.stats["tier2_served_branch_a"]
                + self.stats["tier2_served_branch_b"]
                + self.stats["tier2_served_after_catalog_error"]
            ),
            "catalog_api_calls": self.stats["catalog_calls"] + self.stats["tier2_calls"],
            "throttled_429": getattr(self._client, "throttled", 0) if self._client else 0,
        }
