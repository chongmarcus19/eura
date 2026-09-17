# Exclude tests/eval/ from default pytest collection.
# Eval tests make real LLM calls and should be run explicitly:
#   cd backend && pytest tests/eval/test_intent_classification.py -v
collect_ignore_glob = ["eval/*"]


# ---------------------------------------------------------------------------
# Product-row builders
# ---------------------------------------------------------------------------
#
# WHY THESE EXIST. The seller-identity bug class had no coverage for a mechanical reason:
# `Product.from_raw` reads a fixed field list, and every shop fixture in this suite (see
# test_shop_source_quality.py's local `_raw`) omits `seller_domain` and `catalog_tier`. So every
# test Product looked like a SerpAPI row with an empty seller — which is precisely the shape that
# cannot express "this H&M-branded listing is being sold by Goodwill".
#
# Built on `retrieval.base.blank_product` rather than a literal dict so a new PRODUCT_FIELDS entry
# is INHERITED here instead of silently defaulting to absent. That is the same reason
# `blank_product` itself exists.

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_live_shop_planner(monkeypatch):
    """The shop search planner calls a live model. No test may reach it by accident: with an
    OPENAI_API_KEY in the environment a handler test would otherwise make a paid, nondeterministic
    call. A test that wants a plan injects a completer or stubs `_plan_shop_search`."""
    try:
        from services.mart import query_planner
    except Exception:  # noqa: BLE001
        return

    async def _refuse(system, user, timeout):
        raise RuntimeError("live shop planner disabled in tests")

    monkeypatch.setattr(query_planner, "_default_completer", _refuse)


@pytest.fixture(autouse=True)
def _forget_learned_model_quirks():
    """`model_router._MODEL_QUIRKS` is process-global by design and must not cross test boundaries.

    It memoises the parameter shape a model already rejected so the voice path stops paying 1.37s
    per turn rediscovering it. In a process that serves turns, persisting is the point. In a
    process that runs tests, it means one test teaches another: `test_verdict_model_override`
    went red in CI because an earlier test in the same file taught `gpt-5.6-terra` the
    max_completion_tokens rename, so the next test's first attempt arrived pre-adapted and its
    attempt counts no longer described what it was asserting about.

    Cleared around every test rather than in the two files that noticed, because any test that
    routes through `call_openai_adaptive` inherits the problem and the failure reads as a logic
    bug in the adapter rather than as leaked state.
    """
    try:
        from services.llm import model_router
    except Exception:  # noqa: BLE001
        yield
        return
    model_router._MODEL_QUIRKS.clear()
    yield
    model_router._MODEL_QUIRKS.clear()


def _row(engine: str, **overrides):
    from services.mart.retrieval.base import blank_product

    row = blank_product(engine)
    row.update(overrides)
    return row


@pytest.fixture
def catalog_row():
    """A Shopify Catalog row. `seller_domain` here is the REAL public merchant host
    (services/mart/retrieval/catalog_mapper.py) and is the only trustworthy seller signal on any
    engine — tier 2 is the ungated ~2M-merchant lane where resellers come from."""

    def _make(*, tier: int = 2, seller_domain: str = "", **overrides):
        return _row("catalog", seller_domain=seller_domain, catalog_tier=tier, **overrides)

    return _make


@pytest.fixture
def serp_row():
    """An open-web row. `seller_domain` is DELIBERATELY the Google interstitial host and is
    useless (see services/mart/garment_vocab.py's note); `source` is the retailer display name and
    is the only thing worth reading. Fixtures that set a meaningful seller_domain on a serp row
    are testing something that cannot happen in production."""

    def _make(*, source: str = "", **overrides):
        return _row("serpapi", source=source, seller_domain="google.com", catalog_tier=None, **overrides)

    return _make


@pytest.fixture
def make_product():
    """Row dict -> engine `Product`."""

    def _make(row):
        from services.mart.harness.engine import Product

        return Product.from_raw(row)

    return _make
