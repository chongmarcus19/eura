"""Condition 14's numerator was three populations added together.

Round telemetry, 2026-08-30, 105 photo reasoner calls: 10 failures. Two were INJECTED by the
harness on purpose (`fail_vision=True`), six were the model REFUSING a frame with no garment in it,
and two were genuine schema breaks. Reported as one number that is 9.5 percent, which describes
none of the three — and the split by frame kind is starker still: 7 of 7 not-clothing calls failed
against 1 of 98 clothing calls.

Derived at read time from the exact-string keys rather than stored as a fourth field, so an offline
reader of a shipped scorecard.json gets the same split from the same data.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.coach_scorecard import _split_reasoner_failures as split

_INJECTED = "ReasonerError: INJECTED vision failure (fail_vision=True) — verdict_block missing keys: ['x']"
_REFUSAL = (
    "ReasonerRefusal: gpt-4o declined the frame: \"I'm sorry, I can't help with that.\""
)
_SCHEMA = "ReasonerError: verdict_block from gpt-4o missing keys: ['direction_read', 'aesthetic']"
_NONJSON = "ReasonerError: observation+room from gpt-4o returned non-JSON: ''"


def test_the_three_kinds_separate():
    assert split({_INJECTED: 2, _REFUSAL: 6, _SCHEMA: 1, _NONJSON: 1}) == {
        "injected": 2,
        "refusal": 6,
        "schema": 2,
    }


def test_an_injected_failure_is_never_counted_as_a_defect():
    """The harness broke that call itself. Counting it inflates the rate by exactly as many
    injected-failure packs the wave contains, which is a number that moves with the manifest."""
    assert split({_INJECTED: 3})["schema"] == 0


def test_a_refusal_is_not_a_schema_failure():
    assert split({_REFUSAL: 4}) == {"injected": 0, "refusal": 4, "schema": 0}


def test_a_real_break_still_lands_in_schema():
    """The split must not become a way for every failure to be someone else's. Two genuine kinds —
    missing keys and unparseable output — both stay in the column condition 14 reads."""
    assert split({_SCHEMA: 1, _NONJSON: 1})["schema"] == 2


def test_empty_and_missing_are_zeros_not_crashes():
    for arg in ({}, None):
        assert split(arg) == {"injected": 0, "refusal": 0, "schema": 0}


def test_the_markers_are_literals_the_reasoner_actually_emits():
    """Substring matching only works while the strings it matches are real. Both markers are read
    out of services/reasoner/phases.py rather than trusted from this file, so a reword there fails
    HERE instead of silently reclassifying six failures as schema breaks."""
    src = (
        Path(__file__).resolve().parents[2] / "backend/services/reasoner/phases.py"
    ).read_text()
    assert "declined the frame" in src
    inj = (
        Path(__file__).resolve().parents[2] / "backend/eura_mcp/server.py"
    ).read_text()
    assert "INJECTED" in inj or "fail_vision" in inj
