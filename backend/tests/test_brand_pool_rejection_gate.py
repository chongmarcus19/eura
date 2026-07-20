"""Rejection gating of the brand pool (board #31 item 3a / board #36 Plan A).

select_brands must EXCLUDE brands whose taste_directions overlap the user's rejected
(`mart_signals.away`) taste terms — a hard exclusion at pool selection, stronger than the
downstream demote in engine._apply_taste_sourcing. A user who rejected "streetwear" must not
see a streetwear brand (e.g. Supreme) in the pool at all.

Driven against the real brand graph. Feed (need_generator) and looks (looks_resolver) thread
mart_signals onto spec.user_context before the engine runs; the shop path does not, so gating
no-ops there by design (board #36 Q3).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.fashion.brand_graph import get_brand_graph
from services.mart.harness import mart_rules
from services.mart.harness.brand_gate import _lower_set, select_brands
from services.mart.harness.specs import ProductSpec


def setup_function(_):
    mart_rules.load_rules(force=True)


def _spec(category, taste, away=None):
    uc = {"gender": "men", "taste_identity": taste, "owned_brands": []}
    if away is not None:
        uc["mart_signals"] = {"away": away}
    return ProductSpec(
        spec_id="s",
        query="q",
        intent="vouched",
        category=category,
        constraints={"currency": "USD"},
        user_context=uc,
    )


def _taste_dirs(graph, slug):
    rec = graph.brands.get(slug, {})
    return _lower_set(rec.get("taste_directions"))


def test_rejecting_streetwear_excludes_streetwear_brands_from_pool():
    graph = get_brand_graph()
    base, _ = select_brands(_spec("tees", "streetwear, bold"), graph)
    # Sanity: without rejection, the streetwear tee pool leads with streetwear brands.
    assert any("streetwear" in _taste_dirs(graph, b) for b in base), base

    gated, dbg = select_brands(_spec("tees", "streetwear, bold", away=["streetwear"]), graph)
    # Core invariant: no selected brand carries the rejected tag.
    for b in gated:
        assert "streetwear" not in _taste_dirs(graph, b), f"{b} slipped through with streetwear tag"
    # Supreme is a canonical streetwear brand — it must be gone from the pool.
    assert "supreme" not in gated
    assert "supreme" in dbg["eliminated_by_rejection"]
    assert dbg["eliminated_by_rejection"], "expected brands to be excluded by rejection"


def test_no_signals_is_unchanged():
    """No mart_signals -> identical pool to a bare spec, nothing excluded by rejection."""
    graph = get_brand_graph()
    bare, dbg_bare = select_brands(_spec("sneakers", "streetwear"), graph)
    # mart_signals present but away empty -> still a no-op.
    empty_away, dbg_empty = select_brands(_spec("sneakers", "streetwear", away=[]), graph)
    assert bare == empty_away
    assert dbg_bare["eliminated_by_rejection"] == []
    assert dbg_empty["eliminated_by_rejection"] == []


def test_rejection_can_empty_pool_falling_through_to_requery():
    """A lane with only rejected-taste coverage returns [] so the caller requeries
    (board #36 Q2: widen the search rather than force rejected brands back in)."""
    graph = get_brand_graph()
    # Reject a broad swath of tags; if every candidate overlaps, the pool empties to [].
    broad = ["streetwear", "classic", "minimalist", "workwear", "prep", "athletic", "outdoor"]
    gated, _dbg = select_brands(_spec("tees", "streetwear", away=broad), graph)
    # Whatever survives must carry none of the rejected tags.
    rejected = set(broad)
    for b in gated:
        assert not (_taste_dirs(graph, b) & rejected), b
