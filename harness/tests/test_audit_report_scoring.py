"""A failed pipeline stage must not be scored as a finding.

From the first real pipeline audit (2026-08-16): one photo x scenario cell lost
its observation+room call, and the report turned that infrastructure failure into
stage flags. run.py degrades a failed stage to {"error": ..., "_stage_failed": True} so one
bad call cannot destroy the photo loop. That dict is NOT None and NOT empty:
flatten() turns it into the text of the error message, which then scores as
though the stage had spoken.

    one side failed   -> low ratio  -> "unstable across contexts"  (a red flag
                                       on a stage that may be perfectly stable)
    BOTH sides failed -> the two error strings are near-identical -> HIGH ratio
                      -> "stable"                                  (a green pass
                                       on two dead cells)

These use the REAL sentinel. An earlier cut of these tests fabricated None,
passed, and proved nothing about the shape the pipeline actually writes.

The second is the one that hides: a photo whose stage failed in every context
reads as the cleanest row in the report.

Not run by CI — CI's pytest job is `working-directory: backend`. Run from the
repo root:  python -m pytest harness/tests/ -v
"""
from __future__ import annotations

import sys
from pathlib import Path

# build_report lives in the shared skill now — harness/pipeline_audit/ no longer
# keeps its own copy, so this imports the same file an EC2 run executes.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]
                       / "skills" / "eura-pipeline-audit" / "scripts"))

import build_report as br  # noqa: I001


# --- similarity ----------------------------------------------------------

FAILED = {"error": "observation+room from gpt-4o returned non-JSON (empty response — "
                   "the model may have spent max_tokens before emitting): ''", "_stage_failed": True}
FAILED2 = {"error": "observation+room from gpt-4o returned non-JSON (empty response — "
                    "the model may have spent max_tokens before emitting): ''", "_stage_failed": True}


def test_stage_failed_recognises_the_real_sentinel():
    assert br.stage_failed(FAILED) is True
    assert br.stage_failed(None) is True
    assert br.stage_failed({"error": "boom"}) is True
    assert br.stage_failed("a navy blazer") is False
    assert br.stage_failed({"mechanics": {}}) is False


def test_failed_stage_on_one_side_is_not_comparable():
    assert br.similarity(FAILED, "a navy blazer, cropped") is None
    assert br.similarity("a navy blazer, cropped", FAILED) is None
    assert br.similarity(None, "a navy blazer, cropped") is None


def test_two_failed_stages_do_not_score_as_stable():
    """The false green, with the shape that actually occurs.

    Two failed cells carry near-identical error strings, so the raw ratio is
    close to 1.0 — the report's cleanest-looking row would be two dead cells.
    """
    assert br.similarity(FAILED, FAILED2) is None
    raw = br.SequenceMatcher(None, br.normalize(FAILED), br.normalize(FAILED2)).ratio()
    assert raw > 0.9, "precondition: error strings really do look 'stable'"


def test_genuinely_empty_strings_still_compare():
    """Present-but-empty is a real observation; absent is not. Keep them apart."""
    assert br.similarity("", "") == 1.0
    assert br.similarity("", "navy blazer") == 0.0


def test_identical_text_is_still_one():
    assert br.similarity("navy blazer", "navy blazer") == 1.0


def test_similar_text_scores_between():
    sim = br.similarity("a navy blazer with cropped trousers",
                        "a navy blazer with cropped chinos")
    assert 0.5 < sim < 1.0


# --- grade ---------------------------------------------------------------

def test_none_grades_as_not_comparable_not_as_a_flag():
    for expect in ("same", "differ"):
        level, note = br.grade(None, expect)
        assert level == "na"
        assert "not comparable" in note


def test_zero_still_flags_when_it_is_a_real_measurement():
    assert br.grade(0.0, "same")[0] == "bad"
    assert br.grade(1.0, "differ")[0] == "bad"


# --- score_photo ---------------------------------------------------------

def _photo(obs_a, obs_b):
    return {
        "scenarios": [
            {"id": "H4", "observation": obs_a, "read": None, "room": None, "personas": {}},
            {"id": "B4", "observation": obs_b, "read": None, "room": None, "personas": {}},
        ]
    }


def test_failed_cell_does_not_inflate_red_count():
    """The audit's headline counts must not include infrastructure failures."""
    scored = br.score_photo(_photo(FAILED, "a navy blazer, cropped trousers"), personas=[])
    flags = scored["flags"]
    assert flags["scenario"]["observation"]["level"] == "na"
    assert flags["scenario"]["observation"]["sim"] is None
    assert flags["red_count"] == 0


def test_failed_cell_is_surfaced_with_the_scenario_that_failed():
    scored = br.score_photo(_photo(FAILED, "a navy blazer"), personas=[])
    failed = scored["flags"].get("failed_cells") or []
    assert any(f["stage"] == "observation" and "H4" in f["scenarios"] for f in failed)
    note = scored["flags"]["scenario"]["observation"]["note"]
    assert "H4" in note
    # The reason must ride along, not sit in a log the reader has to go find.
    assert "non-JSON" in note
    assert any("non-JSON" in (f.get("error") or "") for f in failed)


def test_both_cells_failed_is_not_reported_as_stable():
    scored = br.score_photo(_photo(FAILED, FAILED2), personas=[])
    obs = scored["flags"]["scenario"]["observation"]
    assert obs["level"] == "na"
    assert "stable" not in obs["note"]
    assert scored["flags"]["red_count"] == 0


def test_a_real_difference_is_still_flagged_red():
    """The fix must not blunt genuine findings."""
    scored = br.score_photo(
        _photo("a navy blazer with cropped trousers and loafers",
               "an orange parka with cargo shorts and sandals"),
        personas=[],
    )
    assert scored["flags"]["scenario"]["observation"]["level"] == "bad"
    assert scored["flags"]["red_count"] >= 1
