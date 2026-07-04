"""Tests for frozen record/replay of the closet harness — determinism + failure round-trip.

Record the synthetic scenarios' segment+embed output, replay it through a FrozenSegmenter, and
assert the graded result is byte-identical to a direct run. Also assert fixtures are plain
JSON (no numpy) and that a missing cutout round-trips as a counted failure.

Run:  cd backend && pytest tests/test_closet_frozen.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.closet.harness import (
    FrozenSegmenter,
    ScenarioSegmenter,
    frozen_embed,
    get_scenario,
    grade_scenario,
    init_sim,
    load_fixture,
    record_fixtures,
    run_ingest_batch,
    run_scenario,
    save_fixture,
    scenario_embed,
    sim_result,
)
from services.closet.harness.specs import ClosetPhoto


def _record(scenario, tmp_path) -> dict:
    store = record_fixtures(scenario.photos, segmenter=ScenarioSegmenter(), embed_fn=scenario_embed)
    return load_fixture(save_fixture(store, tmp_path / "fixture.json"))


def test_record_replay_matches_direct(tmp_path):
    scenario = get_scenario("worn_basics")
    direct = run_scenario(scenario)  # provisional=True

    loaded = _record(scenario, tmp_path)
    state = init_sim(segmenter=FrozenSegmenter(loaded), embed_fn=frozen_embed, provisional=True)
    run_ingest_batch(state, scenario.photos)  # FrozenSegmenter keys by photo_id
    replayed = grade_scenario(scenario, state)

    assert replayed["axes"] == direct["axes"]
    assert replayed["aggregate"] == direct["aggregate"]
    assert replayed["counts"] == direct["counts"]


def test_fixture_is_plain_json_no_numpy(tmp_path):
    loaded = _record(get_scenario("worn_basics"), tmp_path)
    json.dumps(loaded)  # must not raise
    for entry in loaded.values():
        for item in entry["items"]:
            assert item["embedding"] is None or isinstance(item["embedding"], list)
            assert all(isinstance(x, (int, float)) for x in (item["embedding"] or []))


def test_missing_cutout_roundtrips_as_failure(tmp_path):
    scenario = get_scenario("ingest_failure")
    loaded = _record(scenario, tmp_path)
    assert any(it["embedding"] is None for entry in loaded.values() for it in entry["items"])

    state = init_sim(segmenter=FrozenSegmenter(loaded), embed_fn=frozen_embed)
    run_ingest_batch(state, scenario.photos)
    assert sim_result(state)["item_failures"] == 1


def test_frozen_miss_raises_by_default():
    seg = FrozenSegmenter({})
    with pytest.raises(KeyError):
        seg.segment(ClosetPhoto(photo_id="not-recorded"))


def test_frozen_miss_empty_mode_records_miss():
    seg = FrozenSegmenter({}, on_miss="empty")
    items, _ = seg.segment(ClosetPhoto(photo_id="not-recorded"))
    assert items == []
    assert seg.misses == ["not-recorded"]
