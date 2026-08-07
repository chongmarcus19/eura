"""Wiring: the need's category has to survive the whole path or the taxonomy filter is dead.

The engine calls search_fn with five positional args and no category. If that call site does
not forward `need_category`, everything upstream still works — the Catalog engine just sends
no taxonomy filter, silently reverting to the substitution behaviour the filter exists to
prevent. Nothing would fail. These tests are the only thing that would notice.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.engine import _call_search
from services.mart.harness.specs import ProductSpec


def _spec(category="boots"):
    return ProductSpec(spec_id="gen_boots_0", query="suede chelsea boots", intent="vouched", category=category)


def test_legacy_five_arg_search_fn_is_called_without_need_category():
    """default_search_fn, every frozen fixture and every test double has this signature. An
    extra kwarg would TypeError — so the capability must be opt-in, not assumed."""
    seen = {}

    def legacy(query, brands, max_results, start, max_price=None):
        seen.update(query=query, max_price=max_price)
        return [{"title": "row"}]

    assert _call_search(legacy, "q", None, 10, 0, 100.0, _spec()) == [{"title": "row"}]
    assert seen == {"query": "q", "max_price": 100.0}


def test_capable_search_fn_receives_the_spec_category():
    seen = {}

    def capable(query, brands, max_results, start, max_price=None, *, need_category=None):
        seen["need_category"] = need_category
        return []

    capable.accepts_need_category = True
    _call_search(capable, "q", None, 10, 0, None, _spec("boots"))
    assert seen["need_category"] == "boots"


def test_empty_spec_category_becomes_none_not_empty_string():
    """taxonomy_ids_for('') and taxonomy_ids_for(None) both return [], but None is the honest
    signal for 'this spec has no category' — an empty string reads as a lookup miss."""
    seen = {}

    def capable(query, brands, max_results, start, max_price=None, *, need_category=None):
        seen["need_category"] = need_category
        return []

    capable.accepts_need_category = True
    _call_search(capable, "q", None, 10, 0, None, _spec(""))
    assert seen["need_category"] is None


def test_factory_search_fn_advertises_the_capability(monkeypatch):
    """The marker is what makes the engine forward the category. Losing it silently disables
    the taxonomy filter — no error, no failing test, just the old substitution behaviour."""
    monkeypatch.setattr("utils.config.EURA_RETRIEVAL_ENGINE", "serpapi")
    from services.mart.retrieval import get_search_fn

    assert getattr(get_search_fn(), "accepts_need_category", False) is True


def test_local_index_wrapper_inherits_the_capability():
    """augment_search_fn forwards **kwargs, but engine._call_search only SENDS the kwarg to a
    fn that advertises it. Without inheritance the capability vanishes whenever the local
    index is on — which is the configuration prod actually runs."""
    from services.shopify.feed_hook import augment_search_fn

    def capable(query, brands, max_results, start, max_price=None, *, need_category=None):
        return []

    capable.accepts_need_category = True
    wrapped = augment_search_fn(capable, _spec(), policy="alternate")
    assert getattr(wrapped, "accepts_need_category", False) is True


def test_local_index_wrapper_does_not_invent_the_capability():
    """Wrapping a legacy fn must NOT advertise a capability the inner fn lacks — that would
    TypeError on the inner call."""
    from services.shopify.feed_hook import augment_search_fn

    def legacy(query, brands, max_results, start, max_price=None):
        return []

    wrapped = augment_search_fn(legacy, _spec(), policy="alternate")
    assert getattr(wrapped, "accepts_need_category", False) is False
