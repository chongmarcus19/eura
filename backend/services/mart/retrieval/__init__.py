"""Retrieval engines behind one interface, selected by EURA_RETRIEVAL_ENGINE."""

from services.mart.retrieval.base import (
    ENGINE_CATALOG,
    ENGINE_SERPAPI,
    PRODUCT_FIELDS,
    Retriever,
    blank_product,
)
from services.mart.retrieval.factory import get_retriever, get_search_fn

__all__ = [
    "ENGINE_CATALOG",
    "ENGINE_SERPAPI",
    "PRODUCT_FIELDS",
    "Retriever",
    "blank_product",
    "get_retriever",
    "get_search_fn",
]
