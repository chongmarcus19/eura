"""The retriever seam: one interface, two engines, selected by a single env flag.

WHY THIS EXISTS
    The mart was tuned entirely against SerpAPI's result distribution. Swapping engines is
    cheap at the CODE seam (`feed_hook.augment_search_fn` already wraps a `SearchFn` for the
    local index, proving the seam is clean) but NOT cheap behaviourally — so the engine has
    to be a config flip, never a migration. Rollback is `EURA_RETRIEVAL_ENGINE=serpapi`,
    which is also the default, so an unset variable and a fresh environment are both safe.

THE CONTRACT
    Both engines emit the SAME normalized product dict — the shape `engine.Product.from_raw`
    already consumes. `PRODUCT_FIELDS` below is that contract, and `tests/test_retrieval_contract.py`
    asserts both engines honour it. This is the guard against the cv_gate.py drift class:
    a field that quietly exists on one engine and not the other.

`need_category` is KEYWORD-ONLY and optional. The five positional parameters are exactly
today's `SearchFn` signature, so `SerpApiRetriever.search` is a drop-in for every existing
caller. Catalog uses `need_category` to pick a taxonomy filter and to stamp results; SerpAPI
ignores it entirely.
"""

from __future__ import annotations

from typing import Any, Protocol

# The normalized product contract. Every retriever emits exactly these keys.
#
# The first block mirrors `search_service._parse_product` verbatim — that shape is what the
# whole downstream pipeline (brand match, gender/constraint/fit filters, source quality,
# graders, feed judge, max_per_brand, category dedup) already reads, and it does not change.
#
# The last three are ADDITIONS, present on both engines so the contract stays symmetric:
#   engine         — provenance. Branch B mixes Catalog survivors with SerpAPI backfill into
#                    ONE need's pool, so without this a Marcus-graded bad product cannot be
#                    attributed to an engine, and max_per_brand now spans two engines whose
#                    brand attribution works completely differently (structural shop-GID
#                    versus title substring). One field makes the validation round readable.
#   seller_domain  — the merchant's PUBLIC host. The D1 ruling is that a seller-domain
#                    allowlist replaces the junk blocklists under GID gating, so emitting it
#                    now means that pass does not have to re-parse product URLs later.
#   need_category  — the category the NEED asked for, stamped rather than re-derived from the
#                    title. 24% of Catalog first-party titles carry no parseable garment noun
#                    (Schott "370", 3sixteen "RS-203x"), so title parsing silently drops them.
PRODUCT_FIELDS: tuple[str, ...] = (
    "product_id",
    "title",
    "brand",
    "price",
    "currency",
    "image_url",
    "image_urls",
    "product_url",
    "source",
    "rating",
    "reviews",
    "extensions",
    "immersive_token",
    "retailer_url",
    "engine",
    "seller_domain",
    "need_category",
    "catalog_tier",
)

ENGINE_SERPAPI = "serpapi"
ENGINE_CATALOG = "catalog"


class Retriever(Protocol):
    """The injected retrieval interface. Precedent: `services/closet/extract.Segmenter` —
    a `typing.Protocol` whose implementation is injected, never imported concretely.

    Implementations: `SerpApiRetriever` (wraps the untouched `SearchService`) and
    `CatalogRetriever` (Shopify Global Catalog). A fake is used in tests.
    """

    name: str

    def search(
        self,
        query: str,
        brands: list[str] | None,
        max_results: int,
        start: int,
        max_price: float | None = None,
        *,
        need_category: str | None = None,
    ) -> list[dict[str, Any]]: ...


def blank_product(engine: str) -> dict[str, Any]:
    """A product dict with every contract field present and falsy. Mappers build on this so a
    forgotten key is impossible by construction — the contract test would catch it, but a
    missing key that defaults to None downstream is the subtler bug and this prevents it."""
    return {
        "product_id": "",
        "title": "",
        "brand": "",
        "price": "",
        "currency": "USD",
        "image_url": "",
        "image_urls": [],
        "product_url": "",
        "source": "",
        "rating": None,
        "reviews": None,
        "extensions": [],
        "immersive_token": "",
        "retailer_url": None,
        "engine": engine,
        "seller_domain": "",
        "need_category": None,
        # R5 Pass E (Marcus, board id 74) — WHICH CATALOG TIER SERVED THIS ROW. 1 = the GID-gated
        # call, where the seller is structurally the brand; 2 = the ungated call across 2M+
        # merchants, where it is whoever happens to stock the item. `resolve_brand`'s Catalog
        # exemption is only true of tier 1 and this is the field that says so.
        #
        # A FIELD RATHER THAN AN INFERENCE, per CD: "an inference about which tier served a row is
        # exactly the kind of thing that will be wrong six months from now with nothing to catch
        # it." None on every SerpAPI row and on any caller that does not say.
        "catalog_tier": None,
    }
