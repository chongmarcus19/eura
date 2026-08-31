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
