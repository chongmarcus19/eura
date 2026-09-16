"""Engine selection. `get_search_fn()` returns a plain `SearchFn` closure, so both call sites
(`build_mart(search_fn=...)` and `recommend._get_search_fn`) take it with no signature change,
and `feed_hook.augment_search_fn` still composes on top exactly as it does today.

The flag is read at CALL TIME, not import time, so a test or build-loop can monkeypatch
`utils.config.EURA_RETRIEVAL_ENGINE` per run and so a rollback takes effect on the next
request rather than the next deploy.
"""

from __future__ import annotations

import logging
from typing import Any

from services.mart.retrieval.base import ENGINE_CATALOG, ENGINE_SERPAPI, Retriever

logger = logging.getLogger(__name__)

_HYBRID = "hybrid"

# Memoised per engine value. `runner.run_spec` resolves a search_fn PER NEED when the caller
# injects none, so without this a seven-need feed builds seven retrievers — and the counters
# live on the instance, which made `stats_summary` per-need and therefore useless as the
# measurement the tier decision depends on.
#
# Keyed by the ENGINE VALUE, not memoised outright, so a flag flip still takes effect on the
# next call. That is the rollback requirement: no code change, no redeploy.
_CATALOG_RETRIEVERS: dict[tuple, Retriever] = {}


def reset_cache() -> None:
    """Drop memoised retrievers. For tests that swap credentials or graphs between cases."""
    _CATALOG_RETRIEVERS.clear()


def retrieval_config_problems() -> list[str]:
    """What the configured retrieval engine needs and this process does not have. [] when ready.

    For jobs that must refuse to run half-configured (the daily Mart cron) rather than degrade
    silently. The request path keeps degrading by design — a slow feed beats no feed — but a batch
    job that builds every user's next drop from a broken retriever ships all of them short.
    """
    import os

    import utils.config as cfg

    engine = (getattr(cfg, "EURA_RETRIEVAL_ENGINE", ENGINE_SERPAPI) or ENGINE_SERPAPI).strip().lower()
    problems: list[str] = []
    if engine in (ENGINE_CATALOG, _HYBRID):
        if not (getattr(cfg, "SHOPIFY_CATALOG_CLIENT_ID", "") and getattr(cfg, "SHOPIFY_CATALOG_CLIENT_SECRET", "")):
            problems.append(
                f"EURA_RETRIEVAL_ENGINE={engine} needs SHOPIFY_CATALOG_CLIENT_ID and SHOPIFY_CATALOG_CLIENT_SECRET"
            )
    if engine != ENGINE_CATALOG:  # serpapi, hybrid, and an unknown value (which falls back to serpapi)
        # SearchService returns MOCK products without a key — never acceptable for a real drop.
        if not os.getenv("SERPAPI_KEY"):
            problems.append(f"EURA_RETRIEVAL_ENGINE={engine} needs SERPAPI_KEY")
    return problems


def get_retriever(
    *, timeout: float | None = None, max_retries: int | None = None, openweb_soft_deadline: float | None = None
) -> Retriever:
    """The engine named by EURA_RETRIEVAL_ENGINE. Unknown value -> SerpAPI, loudly.

    An unrecognised flag value must NEVER fail closed into a half-configured engine: the
    safe direction is today's behaviour plus a warning, because the whole point of the flag
    is that a bad value is recoverable without a deploy.
    """
    import utils.config as cfg

    engine = (getattr(cfg, "EURA_RETRIEVAL_ENGINE", ENGINE_SERPAPI) or ENGINE_SERPAPI).strip().lower()

    if engine in (ENGINE_CATALOG, _HYBRID):
        # Keyed on the SETTINGS as well as the engine. Caching on `engine` alone meant the first
        # caller's timeout/retries silently became everyone's — the feed and the voice path do not
        # want the same ones, and a cached retriever built before the config was forwarded would
        # keep the old behaviour for the life of the process.
        cache_key = (engine, timeout, max_retries, openweb_soft_deadline)
        cached = _CATALOG_RETRIEVERS.get(cache_key)
        if cached is not None:
            return cached
        from services.mart.retrieval.catalog_retriever import CatalogRetriever

        retriever = CatalogRetriever(
            fallback_enabled=(engine == _HYBRID),
            timeout=timeout,
            max_retries=max_retries,
            openweb_soft_deadline=openweb_soft_deadline,
        )
        _CATALOG_RETRIEVERS[cache_key] = retriever
        return retriever

    if engine != ENGINE_SERPAPI:
        logger.warning("retrieval_engine_unknown value=%r falling back to serpapi", engine)

    from services.mart.retrieval.serpapi_retriever import SerpApiRetriever

    return SerpApiRetriever(timeout=timeout, max_retries=max_retries)


def get_search_fn(
    *, timeout: float | None = None, max_retries: int | None = None, openweb_soft_deadline: float | None = None
):
    """A `SearchFn`-shaped closure over the selected retriever.

    Signature matches `engine.default_search_fn`'s inner `_search` exactly, including the
    keyword-only `max_price`, so every existing caller is unaffected. `need_category` is
    accepted as an optional kwarg for callers that know it (the feed does) and ignored by
    callers that do not (the harness fixtures do not).

    `widening` (BGX) is forwarded to the retriever only when the retriever ADVERTISES it, the
    same opt-in shape `engine._call_search` uses one layer up. SerpApiRetriever has no use for
    it and — more to the point — the five hand-rolled retriever fakes in the test suite expose
    a fixed `search` signature, so forwarding unconditionally would TypeError in exactly the
    places router.py's `_graph_row` note warns about.

    `gender` (board 26/27) rides the SAME opt-in shape, for the same reason and with one more:
    only the Catalog retriever has a gender filter at all. SerpAPI takes its gender through the
    QUERY (`engine._gender_query` prepends "mens"/"womens"), so forwarding it to that retriever
    would be a second mechanism for one question — the seam this thread keeps re-opening. One
    engine, one mechanism.
    """
    retriever = get_retriever(timeout=timeout, max_retries=max_retries, openweb_soft_deadline=openweb_soft_deadline)
    _retriever_takes_widening = bool(getattr(retriever, "accepts_widening", False))
    _retriever_takes_gender = bool(getattr(retriever, "accepts_gender", False))

    def _search(
        query: str,
        brands: list[str] | None,
        max_results: int,
        start: int = 0,
        max_price: float | None = None,
        *,
        need_category: str | None = None,
        widening: bool = False,
        gender: str | None = None,
        **_ignored: Any,
    ) -> list[dict[str, Any]]:
        extra: dict[str, Any] = {"widening": True} if (widening and _retriever_takes_widening) else {}
        if gender and _retriever_takes_gender:
            extra["gender"] = gender
        return retriever.search(
            query, brands, max_results, start, max_price=max_price, need_category=need_category, **extra
        )

    _search.engine_name = retriever.name  # type: ignore[attr-defined]
    # Opt-in marker read by `engine._call_search`. Only search_fns carrying this get the
    # `need_category` kwarg — every frozen fixture and test double has the five-argument
    # signature and would TypeError on it.
    _search.accepts_need_category = True  # type: ignore[attr-defined]
    # Advertised from the SEAM, not from the retriever, and unconditionally: `_call_search` asks
    # this closure whether it can take the kwarg, and it always can — the closure absorbs it and
    # decides for itself whether the retriever underneath wants it. A conditional attribute here
    # would push the retriever's capability up into the engine, which is the coupling the seam
    # exists to prevent.
    _search.accepts_widening = True  # type: ignore[attr-defined]
    _search.accepts_gender = True  # type: ignore[attr-defined]
    return _search
