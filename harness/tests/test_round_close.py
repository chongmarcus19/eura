"""The round-close reporter, and the one property that matters most about it.

Phase D's close was assembled by hand from a scorecard, a transcript read, and two numbers that
turned out to be measured against different denominators -- the accessory rate was quoted at 18
percent and the strict reading was 29. A round that closes by hand closes differently every
time, and the difference is invisible until someone re-derives it.

THE PROPERTY: NOTHING PASSES ON NO EVIDENCE. A condition with no runs behind it must report NOT
MEASURED, and a condition with no vehicle must report UNOWNED. A gap that renders as a pass is
exactly how a round closes clean over it, and this round has already booked one zero from a
dark gate.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import pytest  # noqa: E402

from harness.coach_scorecard import score_coach_run  # noqa: E402
from harness.round_close import close, load_runs, rebuild, render  # noqa: E402


class TestNothingPassesOnNoEvidence:
    def test_an_empty_set_passes_nothing(self):
        """The whole point. Fifteen conditions, zero runs, zero passes."""
        conds = close([], score_coach_run)
        assert len(conds) == 15
        assert not [c for c in conds if c.verdict == "PASS"], [
            c.name for c in conds if c.verdict == "PASS"
        ]

    def test_every_condition_is_accounted_for(self):
        conds = close([], score_coach_run)
        assert [c.number for c in conds] == list(range(1, 16))

    @pytest.mark.parametrize("number,expected", [(13, "UNOWNED"), (4, "BLOCKED")])
    def test_a_condition_with_no_vehicle_says_so(self, number, expected):
        """Condition 13's owner is workstream C and it has no vehicle in any wave. Condition 4
        is blocked on a board copy ruling. Neither may render as a number."""
        c = next(c for c in close([], score_coach_run) if c.number == number)
        assert c.verdict == expected, c

    def test_every_row_carries_its_denominator(self):
        """R5. A rate with no denominator beside it is the specific mistake this round has
        already made once."""
        for c in close([], score_coach_run):
            assert c.detail.strip(), c.name


class TestItSurvivesRealArtifacts:
    def test_a_corrupt_run_does_not_stop_the_close(self, tmp_path):
        bad = tmp_path / "run.json"
        bad.write_text("{not json")
        assert load_runs([bad]) == []

    def test_a_run_that_cannot_be_scored_is_not_silently_a_pass(self):
        """A scoring failure must not read as a clean run."""
        conds = close([("broken", rebuild({"turns": "not-a-list"}))], score_coach_run)
        assert not [c for c in conds if c.verdict == "PASS"]

    def test_the_committed_fixture_scores(self):
        """The real photo run R4 already keeps. Proves the path end to end without a fire."""
        runs = load_runs(
            [_REPO / "harness" / "tests" / "fixtures" / "real_run_photo.json"]
        )
        assert len(runs) == 1
        conds = close(runs, score_coach_run)
        assert len(conds) == 15
        assert "ROUND CLOSE — 1 run(s)" in render(conds, 1)
