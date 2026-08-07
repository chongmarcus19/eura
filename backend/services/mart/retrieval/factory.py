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
_CATALOG_RETRIEVERS: dict[str, Retriever] = {}


def reset_cache() -> None:
    """Drop memoised retrievers. For tests that swap credentials or graphs between cases."""
    _CATALOG_RETRIEVERS.clear()


def get_retriever(*, timeout: float | None = None, max_retries: int | None = None) -> Retriever:
    """The engine named by EURA_RETRIEVAL_ENGINE. Unknown value -> SerpAPI, loudly.

    An unrecognised flag value must NEVER fail closed into a half-configured engine: the
    safe direction is today's behaviour plus a warning, because the whole point of the flag
    is that a bad value is recoverable without a deploy.
    """
    import utils.config as cfg

    engine = (getattr(cfg, "EURA_RETRIEVAL_ENGINE", ENGINE_SERPAPI) or ENGINE_SERPAPI).strip().lower()

    if engine in (ENGINE_CATALOG, _HYBRID):
        cached = _CATALOG_RETRIEVERS.get(engine)
        if cached is not None:
            return cached
        from services.mart.retrieval.catalog_retriever import CatalogRetriever

        retriever = CatalogRetriever(fallback_enabled=(engine == _HYBRID))
        _CATALOG_RETRIEVERS[engine] = retriever
        return retriever

    if engine != ENGINE_SERPAPI:
        logger.warning("retrieval_engine_unknown value=%r falling back to serpapi", engine)

    from services.mart.retrieval.serpapi_retriever import SerpApiRetriever

    return SerpApiRetriever(timeout=timeout, max_retries=max_retries)


def get_search_fn(*, timeout: float | None = None, max_retries: int | None = None):
    """A `SearchFn`-shaped closure over the selected retriever.

    Signature matches `engine.default_search_fn`'s inner `_search` exactly, including the
    keyword-only `max_price`, so every existing caller is unaffected. `need_category` is
    accepted as an optional kwarg for callers that know it (the feed does) and ignored by
    callers that do not (the harness fixtures do not).
    """
    retriever = get_retriever(timeout=timeout, max_retries=max_retries)

    def _search(
        query: str,
        brands: list[str] | None,
        max_results: int,
        start: int = 0,
        max_price: float | None = None,
        *,
        need_category: str | None = None,
        **_ignored: Any,
    ) -> list[dict[str, Any]]:
        return retriever.search(query, brands, max_results, start, max_price=max_price, need_category=need_category)

    _search.engine_name = retriever.name  # type: ignore[attr-defined]
    # Opt-in marker read by `engine._call_search`. Only search_fns carrying this get the
    # `need_category` kwarg — every frozen fixture and test double has the five-argument
    # signature and would TypeError on it.
    _search.accepts_need_category = True  # type: ignore[attr-defined]
    return _search
