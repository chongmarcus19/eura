"""Unit tests for the taste-alignment metric (#2, board #217/#219/#220).

The metric separates HEALTHY in-lane rotation from DIRECTIONLESS churn that change_rate
alone can't tell apart (CD #217: convergence = direction stabilizes while items rotate).

Fully offline + deterministic: a fake brand graph (no real data file), synthetic feeds, and
fake sim seams. No LLM, no SerpAPI, no DB.

Run:  cd backend && pytest tests/test_taste_alignment.py -q
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart.harness.mart_sim import _build_graph_index, init_sim, step_week, taste_alignment

# A tiny graph: two brands on opposite taste lanes, so a result's brand resolves to tags.
# taste_directions use the CANONICAL graph vocabulary (classic/prep/streetwear/...), the same
# tags `_parse_taste` maps free-text toward/away terms to ('old-money' -> {classic, prep}).
_GRAPH = SimpleNamespace(
    brands={
        "rl": {"full_name": "Ralph Lauren", "aliases": ["polo ralph"], "taste_directions": ["classic", "prep"]},
        "supreme": {"full_name": "Supreme", "aliases": [], "taste_directions": ["streetwear"]},
    }
)
_IDX = _build_graph_index(_GRAPH)


def _item(title, brand="", source="brand.com"):
    return {"type": "item", "title": title, "brand": brand, "source": source}


def _look(name, lane):
    return {"type": "look", "name": name, "taste_lane": lane}


def _feed(*entries):
    return {"feed": list(entries)}


def test_all_new_items_on_toward_is_full_alignment():
    prev = _feed(_item("old shirt", "Ralph Lauren"))
    new = _feed(_item("cable knit", "Ralph Lauren"), _item("oxford", "Ralph Lauren"))
    out = taste_alignment(prev, new, toward=["old-money"], away=[], graph_idx=_IDX)
    assert out["n_new"] == 2
    assert out["lane_alignment"] == 1.0
    assert out["tag_coverage"] == 1.0
    assert out["away_leak"] is None  # no away terms -> not measurable


def test_off_lane_new_items_score_low_and_leak_high():
    prev = _feed(_item("cable knit", "Ralph Lauren"))
    new = _feed(_item("box logo tee", "Supreme"), _item("hype hoodie", "Supreme"))
    out = taste_alignment(prev, new, toward=["old-money"], away=["streetwear"], graph_idx=_IDX)
    assert out["lane_alignment"] == 0.0  # none of the new items are old-money
    assert out["away_leak"] == 1.0  # both are streetwear -> the dial-down is failing


def test_mixed_new_items_partial_alignment():
    prev = _feed(_item("cable knit", "Ralph Lauren"))
    new = _feed(_item("chino", "Ralph Lauren"), _item("box tee", "Supreme"))
    out = taste_alignment(prev, new, toward=["old-money"], away=["streetwear"], graph_idx=_IDX)
    assert out["lane_alignment"] == 0.5
    assert out["away_leak"] == 0.5


def test_only_new_standalone_items_counted_not_kept_or_looks():
    # an item carried over from prev is KEPT (not new); a look is excluded entirely.
    kept = _item("cable knit", "Ralph Lauren")
    prev = _feed(kept, _item("old chino", "Ralph Lauren"))
    new = _feed(_look("Old-Money Weekend", "old-money"), kept, _item("box tee", "Supreme"))
    out = taste_alignment(prev, new, toward=["old-money"], away=[], graph_idx=_IDX)
    assert out["n_new"] == 1  # only the Supreme tee is new + standalone (look + kept excluded)
    assert out["n_kept"] == 1
    assert out["lane_alignment"] == 0.0


def test_lane_cohesion_uses_kept_items_as_reference():
    # B-anchor: do NEW items share taste tags with the survivors? kept = old-money brand,
    # one new old-money + one new streetwear -> cohesion 0.5.
    kept = _item("cable knit", "Ralph Lauren")
    prev = _feed(kept)
    new = _feed(kept, _item("oxford", "Ralph Lauren"), _item("box tee", "Supreme"))
    out = taste_alignment(prev, new, toward=[], away=[], graph_idx=_IDX)
    assert out["lane_cohesion"] == 0.5
    assert out["lane_alignment"] is None  # no toward -> A-anchor not measurable


def test_style_signal_count_includes_toward_and_away():
    # CD #223 threshold counter: BOTH a toward style direction and an away style direction
    # shape the lane -> 'old-money' (toward) + 'streetwear' (away) = 2, so narrowing fires (>=2).
    out = taste_alignment(
        _feed(), _feed(_item("x", "Ralph Lauren")), toward=["old-money"], away=["streetwear"], graph_idx=_IDX
    )
    assert out["style_signal_count"] == 2  # 1 style toward + 1 style away
    # a color away term would NOT advance it (orthogonal axis)
    out2 = taste_alignment(
        _feed(), _feed(_item("x", "Ralph Lauren")), toward=["old-money"], away=["neon"], graph_idx=_IDX
    )
    assert out2["style_signal_count"] == 1  # 'neon' resolves to no style tag


def test_no_new_items_is_none():
    same = _item("cable knit", "Ralph Lauren")
    out = taste_alignment(_feed(same), _feed(same), toward=["old-money"], away=["streetwear"], graph_idx=_IDX)
    assert out["n_new"] == 0
    assert out["lane_alignment"] is None and out["away_leak"] is None and out["tag_coverage"] is None


def test_no_established_direction_is_none():
    out = taste_alignment(_feed(), _feed(_item("a", "Ralph Lauren")), toward=[], away=[], graph_idx=_IDX)
    assert out["lane_alignment"] is None  # nothing shaped yet -> not measurable


def test_color_term_does_not_count_as_style_lane():
    # CD #223 anchor B: 'earth tones' is a COLOR axis -> resolves to no style tag, so it does
    # NOT make the lane measurable even if an item's title literally says 'earth tone'.
    new = _feed(_item("earth tone sweater", "Some Outlet", source="ebay.com"))
    out = taste_alignment(_feed(), new, toward=["earth tones"], away=[], graph_idx=_IDX)
    assert out["lane_alignment"] is None  # no STYLE-resolving toward term
    assert out["style_signal_count"] == 0
    assert out["nonstyle_toward"] == ["earth tones"]  # reported, not hidden


def test_only_style_terms_drive_lane_alignment_mixed_ledger():
    # toward = one STYLE term (old-money) + one COLOR (earth tones) + one BRAND (Nike). Only
    # old-money counts: a new old-money item is on-lane; an earth-tone-titled non-old-money is not.
    new = _feed(_item("cable knit", "Ralph Lauren"), _item("earth tone hoodie", "Supreme"))
    out = taste_alignment(_feed(), new, toward=["old-money", "earth tones", "Nike"], away=[], graph_idx=_IDX)
    assert out["lane_alignment"] == 0.5  # only the RL old-money item; the Supreme item is streetwear
    assert out["style_signal_count"] == 1
    assert set(out["nonstyle_toward"]) == {"earth tones", "Nike"}


def test_keyword_fallback_when_brand_not_in_graph():
    # an open-web item (brand not in graph) still aligns via the title-keyword fallback,
    # but tag_coverage flags it as unresolved-by-graph (low confidence, surfaced).
    new = _feed(_item("vintage old money blazer", brand="Some Outlet", source="ebay.com"))
    out = taste_alignment(_feed(), new, toward=["old money"], away=[], graph_idx=_IDX)
    assert out["lane_alignment"] == 1.0  # keyword 'old money' matched
    assert out["tag_coverage"] == 0.0  # but no graph brand resolved -> noisy reading is visible


def test_graph_index_empty_degrades_gracefully():
    # no graph (offline) -> graph dirs unavailable, metric leans on keyword fallback only.
    new = _feed(_item("old money blazer", "Ralph Lauren"))
    out = taste_alignment(_feed(), new, toward=["old money"], away=[], graph_idx=[])
    assert out["lane_alignment"] == 1.0  # title keyword still matches
    assert out["tag_coverage"] == 0.0


# --- wiring: the metric flows through the sim into per-week metrics + summary trends ---


def _const(content):
    async def fn(prompt):
        return content

    return fn


_NEEDS = json.dumps(
    [
        {"category": "knitwear", "query": "cable knit", "intent": "open", "origin": "affinity", "rationale": "x"},
        {"category": "chinos", "query": "chino", "intent": "open", "origin": "affinity", "rationale": "x"},
    ]
)
_PROFILE = {"gender": "men", "taste_identity": "old-money menswear", "preferences": [], "rejections": [], "owns": []}


def test_metric_wires_into_step_week_and_summary():
    # a search_fn that stamps a graph brand so items resolve to taste tags; the metric must
    # appear in each week's metrics and in the run summary trends.
    def _search(query, brands, max_results, start, max_price=None):
        return [
            {
                "product_id": f"{query}-{start}",
                "title": f"{query} piece {start}",
                "brand": "Ralph Lauren",
                "price": "$90.00",
                "currency": "USD",
                "image_url": "",
                "product_url": f"https://rl.com/{query}-{start}",
                "source": "ralphlauren.com",
                "extensions": [],
            }
        ][:max_results]

    async def go():
        state = await init_sim(
            dict(_PROFILE),
            looks=[],
            standalone_count=2,
            config="raw_serpapi",
            with_taste=False,
            grade_looks=False,
            no_repeat=False,
            graph=_GRAPH,
            search_fn=_search,
            need_completer=_const(_NEEDS),
            feedback_completer=_const(json.dumps({"toward": ["old-money"], "away": ["streetwear"]})),
        )
        await step_week(state, 1, [{"feedback": "more old-money, less streetwear"}])
        from services.mart.harness.mart_sim import sim_result

        return sim_result(state)

    res = asyncio.run(go())
    wk1 = res["weeks"][0]["metrics"]
    assert {"lane_alignment", "lane_cohesion", "away_leak", "tag_coverage", "n_new"} <= set(wk1)
    s = res["summary"]
    assert "lane_alignment_trend" in s and "away_leak_trend" in s and "tag_coverage_trend" in s
    assert len(s["lane_alignment_trend"]) == 1
