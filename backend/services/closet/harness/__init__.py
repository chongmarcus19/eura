"""Offline photo-simulation harness for the internal closet.

Mirrors the mart harness: authored synthetic scenarios (`specs`) + a sim that runs them
through the real extract→dedup path (`closet_sim`) + a deterministic grader (`grader`) +
record/replay of real segment+embed output (`frozen`). Everything is offline — segmentation
and embedding are injected. See `planning/INTERNAL_CLOSET_BUILD_PLAN.md` §2.5 for what the
harness can and cannot prove ("green" ≠ "the feature works").
"""

from services.closet.harness.closet_sim import (
    Decision,
    ingest_photo,
    init_sim,
    run_ingest_batch,
    run_scenario,
    sim_result,
)
from services.closet.harness.frozen import (
    FrozenSegmenter,
    frozen_embed,
    load_fixture,
    record_fixtures,
    replay_photos,
    save_fixture,
)
from services.closet.harness.grader import AxisResult, aggregate, grade_scenario
from services.closet.harness.specs import (
    SCENARIO_SETS,
    ClosetPhoto,
    ClosetScenario,
    ExpectedItem,
    ScenarioSegmenter,
    get_scenario,
    get_scenario_set,
    list_scenario_sets,
    scenario_embed,
)

__all__ = [
    "SCENARIO_SETS",
    "AxisResult",
    "ClosetPhoto",
    "ClosetScenario",
    "Decision",
    "ExpectedItem",
    "FrozenSegmenter",
    "ScenarioSegmenter",
    "aggregate",
    "frozen_embed",
    "get_scenario",
    "get_scenario_set",
    "grade_scenario",
    "ingest_photo",
    "init_sim",
    "list_scenario_sets",
    "load_fixture",
    "record_fixtures",
    "replay_photos",
    "run_ingest_batch",
    "run_scenario",
    "save_fixture",
    "scenario_embed",
    "sim_result",
]
