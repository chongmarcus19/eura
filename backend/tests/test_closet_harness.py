"""Tests for the offline closet photo-sim harness — scenarios, grader axes, provisional marking.

Fully offline (synthetic scenarios; injected segmenter + embedder). Proves the harness
plumbing and that each grader axis fires / abstains correctly, incl. that the colorway axis
actually PENALIZES an over-merge and that the dedup axes are marked provisional on synthetic
runs. It does NOT validate real segmentation or the honest band values (that needs D6).

Run:  cd backend && pytest tests/test_closet_harness.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.closet.harness import (
    ScenarioSegmenter,
    get_scenario,
    get_scenario_set,
    ingest_photo,
    init_sim,
    run_scenario,
    scenario_embed,
    sim_result,
)
from services.closet.harness.closet_sim import Decision
from services.closet.harness.grader import grade_colorway_over_merge, grade_ingest_failure_rate
from services.closet.harness.specs import ClosetPhoto, ClosetScenario


def _axis(result: dict, name: str) -> dict:
    return next(a for a in result["axes"] if a["name"] == name)


def test_starter_set_present():
    ids = {s.scenario_id for s in get_scenario_set("starter_v1")}
    assert {"worn_basics", "accessories", "ingest_failure"} <= ids


def test_worn_basics_all_axes_pass_and_dedup_is_provisional():
    r = run_scenario(get_scenario("worn_basics"))
    assert r["aggregate"]["overall"] == 1.0
    # dup detected, colorway kept separate, both applicable and marked provisional
    assert _axis(r, "dedup_true_dups")["score"] == 1.0
    assert _axis(r, "colorway_over_merge")["score"] == 1.0
    assert set(r["aggregate"]["provisional_axes"]) == {"dedup_true_dups", "colorway_over_merge"}
    # navy hoodie merged (not re-added); black hoodie kept via ambiguous -> 5 distinct rows
    assert r["counts"]["closet_items"] == 5


def test_accessories_flags_jewelry_and_dedup_not_applicable():
    r = run_scenario(get_scenario("accessories"))
    assert "jewelry_similarity_known_weak" in r["flags"]
    assert _axis(r, "dedup_true_dups")["applicable"] is False
    assert _axis(r, "category_role_mapping")["score"] == 1.0


def test_ingest_failure_scenario_counts_loss():
    r = run_scenario(get_scenario("ingest_failure"))
    assert r["counts"]["item_failures"] == 1
    assert _axis(r, "ingest_failure_rate")["score"] == 0.5
    assert _axis(r, "ingest_failure_rate")["detail"]["rate"] == 0.5


def test_provisional_flag_clears_when_not_synthetic():
    r = run_scenario(get_scenario("worn_basics"), provisional=False)
    assert r["aggregate"]["provisional"] is False
    assert r["aggregate"]["provisional_axes"] == []


def test_colorway_axis_penalizes_over_merge():
    # Two distinct items in the same colorway group; the second was (wrongly) merged onto the
    # first -> the axis must drop below 1.0 and record the over-merge.
    scenario = ClosetScenario(
        "x",
        photos=[
            ClosetPhoto(
                "p",
                items=[
                    {"item_key": "a", "colorway_group": "g", "category": "top", "embedding": [1.0, 0.0]},
                    {"item_key": "b", "colorway_group": "g", "category": "top", "embedding": [1.0, 0.0]},
                ],
            )
        ],
    )
    decisions = [
        Decision("a", "new", None, None, "top", "mid", None, None, 0.85, False),
        Decision("b", "merge", "a", 0.9, "top", "mid", None, None, 0.85, False),
    ]
    res = grade_colorway_over_merge(scenario, {"decisions": decisions, "provisional": True})
    assert res.applicable
    assert res.score == 0.5
    assert res.detail["over_merges"] and res.detail["over_merges"][0]["merged_onto"] == "a"


def test_ingest_photo_counts_segmenter_crash_as_photo_failure():
    class _BoomSegmenter:
        def segment(self, frame):
            raise RuntimeError("segmenter crashed")

    state = init_sim(segmenter=_BoomSegmenter(), embed_fn=scenario_embed)
    summary = ingest_photo(state, ClosetPhoto(photo_id="p"))
    assert summary["failed"] is True
    r = sim_result(state)
    assert r["photo_failures"] == 1
    assert r["photo_errors"] and "p" in r["photo_errors"][0]
    assert r["items"] == []


def test_ingest_failure_rate_counts_items_lost_with_a_crashed_photo():
    # A photo of two items whose segmenter crashed: zero decisions -> both items are lost, so
    # the rate must be 1.0 even though item_failures (per-item) is 0.
    scenario = ClosetScenario(
        "x",
        photos=[
            ClosetPhoto("p", items=[{"category": "top", "embedding": [1.0]}, {"category": "shoes", "embedding": [1.0]}])
        ],
    )
    state = {"decisions": [], "item_failures": 0, "photo_failures": 1}
    res = grade_ingest_failure_rate(scenario, state)
    assert res.score == 0.0
    assert res.detail["lost"] == 2 and res.detail["rate"] == 1.0


def test_init_ingest_result_split_is_partial_safe():
    state = init_sim(segmenter=ScenarioSegmenter(), embed_fn=scenario_embed)
    scenario = get_scenario("worn_basics")
    ingest_photo(state, scenario.photos[0])  # only the first photo
    partial = sim_result(state)
    assert partial["photos"] == 1
    assert len(partial["items"]) == 3  # p1 had three distinct items
    assert partial["item_failures"] == 0
