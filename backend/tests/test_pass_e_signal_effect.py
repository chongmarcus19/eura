"""R3 Pass E (C1) — the signal-effect instrument, and proof it can actually fire.

CD Ruling 5 authorized render-only wiring for three counters the engine has always emitted and
nothing ever consumed. The C1 arc then reported `gate_open_fallback` firing 0 of 7 on every drop,
which is the FALSIFYING result for the Problem 4 diagnosis — so it is worth exactly nothing unless
the instrument is capable of reporting a non-zero. P-D9's lesson, applied to a counter instead of
a registry: an instrument that cannot be made to fire is decoration.

So the load-bearing test here is `test_fallback_counter_fires_when_gated_pool_empties`, which
constructs the precise condition (gated search returns nothing, open-web search returns rows) and
asserts the counter reaches the rollup. The zero measured on the live arc is trustworthy only
because this test is green.

The second failure mode this pass already hit once, and which these tests pin: the rollup was
wired into `build_feed`'s meta and `feed_blend` silently dropped it, because `standalone_meta` is
an explicit key list. Every drop then rendered `signal_effect` as ABSENT — a clean zero that reads
as "the fallback never fired" when the truth was "the counter never arrived". That is the
render-nowhere class reproducing itself inside the fix for it, so both layers are pinned.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.feed import _signal_effect_rollup, build_feed
from services.mart.harness.specs import ProductSpec


def _serp(pid: str, title: str, brand: str = "Filson", source: str = "filson.com") -> dict:
    return {
        "product_id": pid,
        "title": title,
        "brand": brand,
        "price": "$120.00",
        "currency": "USD",
        "image_url": "",
        "product_url": f"https://{source}/{pid}",
        "source": source,
        "rating": None,
        "reviews": None,
        "extensions": [],
        "immersive_token": "",
    }


def _spec(spec_id: str = "gen_test_0", intent: str = "vouched") -> ProductSpec:
    """`intent="vouched"` is load-bearing and cost this test a false green. The brand gate returns
    at brand_gate.py:659 for any other intent — "open intent — gate off" — so an open-intent spec
    never receives a brand list, `if brands and ...` at engine.py:1106 can never be true, and the
    requery counter reports a zero that means "the gate never ran", not "the fallback never fired".
    Those are the two readings this whole instrument exists to separate. The mart's need generator
    defaults to `vouched` (need_generator.py:473), so this matches the live path."""
    return ProductSpec(
        spec_id=spec_id,
        query="waxed canvas work jacket",
        category="outerwear",
        intent=intent,
        constraints={},
        user_context={"gender": "men", "taste_identity": "rugged workwear"},
    )


# --------------------------------------------------------------------------- #
# the rollup itself
# --------------------------------------------------------------------------- #


def test_rollup_counts_requeries_and_splits_them_by_reason():
    """`empty_gated_result` (the prune-triggered case) and `thin_result` (an ordinary sparse pull)
    must stay separable. Collapsing them would attribute routine backfill to the away prune, which
    is the specific misreading Pass E exists to avoid."""
    rows = [
        {"graph_prefer": {"reordered": True, "count": 9}},
        {
            "graph_prefer": {"reordered": False, "count": 4},
            "gate_open_fallback": {"reason": "empty_gated_result", "requeried": True, "vouched_count": 0},
            "eliminated_by_rejection": ["red_wing", "filson"],
        },
        {
            "graph_prefer": {"reordered": False, "count": 2},
            "gate_open_fallback": {"reason": "thin_result", "requeried": True, "vouched_count": 2},
            "eliminated_by_rejection": ["filson", "carhartt"],
        },
    ]
    out = _signal_effect_rollup(rows)
    assert out["needs"] == 3
    assert out["requeried"] == 2
    assert out["requery_reasons"] == {"empty_gated_result": 1, "thin_result": 1}
    assert out["reranked"] == 3
    assert out["reordered"] == 1
    # unioned and sorted, not summed — the same brand excluded by two needs is one brand
    assert out["pool_excluded"] == ["carhartt", "filson", "red_wing"]


def test_rollup_reports_zeros_rather_than_going_quiet():
    """A counter suppressed at zero cannot be told apart from one that never ran, and the whole
    C1 result is a zero. `requeried 0 of 7` must be sayable."""
    out = _signal_effect_rollup([{"need": "a"}, {"need": "b"}])
    assert out == {"needs": 2, "requeried": 0, "reranked": 0, "reordered": 0}
    # Attribution keys stay ABSENT rather than empty — a reason that did not happen is not a reason.
    assert "requery_reasons" not in out
    assert "pool_excluded" not in out


# --------------------------------------------------------------------------- #
# the load-bearing one: can the fallback counter actually fire?
# --------------------------------------------------------------------------- #


def test_fallback_counter_fires_when_gated_pool_empties():
    """THE test. Reproduce the exact Problem 4 mechanism — a gated search that comes back empty,
    followed by an open-web requery that returns rows — and assert the counter reaches the rollup
    with the prune-triggered reason.

    `brands is not None` is the gated call the brand gate steered; `brands is None` is the
    fallback at engine.py:1109. Returning nothing for the first and rows for the second IS the
    re-admission mechanism, in miniature."""
    calls: list = []

    def gated_returns_nothing(query, brands, max_results, offset=0, *, max_price=None, **kw):
        calls.append(brands)
        if brands:
            return []  # the away prune emptied this lane
        return [_serp("openweb1", "Waxed Canvas Work Jacket")]  # the open web refills it

    res = asyncio.run(
        build_feed(
            [_spec()],
            "brand_gate_filtered_sourced",
            search_fn=gated_returns_nothing,
            with_taste=False,
        )
    )

    assert any(b for b in calls), "expected a gated call carrying brands"
    assert any(b is None for b in calls), "expected the open-web requery with brands=None"

    sig = res["signal_effect"]
    assert sig["requeried"] == 1, f"the fallback fired but the counter did not see it: {sig}"
    assert sig["needs"] == 1
    # WHICH reason is environment-dependent and deliberately not pinned. `thin` is
    # `bool(products)` at engine.py:1107, and `products` still holds any LOCALLY-INJECTED rows —
    # which are not SerpAPI rows and so did not stop `_serp_count` reaching the threshold (P-D5).
    # So the same fallback reports `empty_gated_result` with the local index off and
    # `thin_result` with it on. Pinning either would make this test pass or fail on
    # SHOPIFY_LOCAL_INDEX_ENABLED rather than on the behaviour it is about.
    assert set(sig["requery_reasons"]) <= {"empty_gated_result", "thin_result"}
    assert sum(sig["requery_reasons"].values()) == 1


def test_signal_effect_absent_when_nothing_reranked_or_requeried():
    """Presence is the computed/not-computed signal. A config with graph_prefer=False that never
    re-queried must render NOTHING, not a fabricated zero — otherwise a report written before this
    block and a genuinely quiet drop look identical."""
    res = asyncio.run(
        build_feed(
            [_spec(intent="open")],
            "raw_serpapi",  # no brand gate, no graph_prefer
            search_fn=lambda *a, **k: [_serp("s1", "Waxed Canvas Work Jacket")],
            with_taste=False,
        )
    )
    assert "signal_effect" not in res
    assert all("graph_prefer" not in row for row in res["per_need"])
    assert all("gate_open_fallback" not in row for row in res["per_need"])


# --------------------------------------------------------------------------- #
# the blend layer — where it was silently dropped once already
# --------------------------------------------------------------------------- #


def test_blend_carries_signal_effect_up_from_build_feed():
    """`standalone_meta` is an EXPLICIT KEY LIST. A block added to build_feed's meta and not named
    here vanishes with no error, and the report renders a clean zero for a counter that never
    arrived. That happened to this exact key during the C1 arc; this is the pin."""
    from services.mart.harness import feed_blend

    meta_src = Path(feed_blend.__file__).read_text(encoding="utf-8")
    assert '"signal_effect": standalone["signal_effect"]' in meta_src, (
        "feed_blend.standalone_meta must carry signal_effect up from build_feed — "
        "an explicit key list drops anything it does not name, silently"
    )


def test_renderer_prints_the_zero_case():
    """The renderer must say `requeried 0 of 7`. A silent zero is the failure mode this whole
    instrument exists to correct."""
    from mart_mcp.server import _short_line

    out = _short_line(
        {
            "standalone_meta": {
                "signal_effect": {"needs": 7, "requeried": 0, "reranked": 7, "reordered": 3},
            }
        }
    )
    assert "requeried 0 of 7" in out
    assert "reordered 3 of 7 reranked" in out
