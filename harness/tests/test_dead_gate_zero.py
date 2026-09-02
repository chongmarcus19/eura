"""V5 — an `attribute claims 0` with the guard asleep is not a measurement.

`detect_personal_attribute_claims` returns [] outright when a colour analysis exists, correctly,
because then the claim is GROUNDED and saying it is the whole point. Almost every seeded persona
carries one, so the A14 colour arm is DARK on roughly two thirds of archive turns and the field
reads zero for a reason that has nothing to do with her behaviour.

MEASURED OVER THE ARCHIVE: `attribute_claims` is non-empty on 2 of 519 runs. Restricted to the
421 turns where the colour arm was actually LIVE, the colour arm produced ZERO — and the nine
unsupported claims a hand read does find are all on DARK-arm turns, where the seeded palette
grounds them.

`no_analysis.yaml` was created in August to expose exactly this and its header says so outright:
"a DEAD GATE, not clean behaviour". It had eight runs against `rugged_casual`'s four hundred and
sixty-four, and the zero went on reading as clean.

`rule_31_arms_live` already renders its own line further down with the same warning. This puts the
denominator ON the count, because the reader looking at the gate line never gets to line eleven —
which is the misread this file exists to stop repeating.
"""

from __future__ import annotations

import pytest

from harness.coach_scorecard import _arms_live_suffix


class TestADarkArmSaysSoOnTheCount:
    def test_every_arm_dark_reads_NOT_MEASURED(self):
        arms = {"colour": {"dark": 4, "live": 0}, "body": {"dark": 4, "live": 0}}
        assert "NOT MEASURED" in _arms_live_suffix(arms)

    def test_a_fully_live_arm_reports_its_denominator(self):
        """The V5 wave: `no_analysis`, 52 turns, arm live on every one. A zero THERE is a
        measurement, and it is the first one this behaviour has ever had."""
        arms = {"colour": {"dark": 0, "live": 52}, "body": {"dark": 0, "live": 52}}
        got = _arms_live_suffix(arms)
        assert "NOT MEASURED" not in got
        assert "104" in got

    def test_a_mixed_run_shows_both_halves(self):
        arms = {"colour": {"dark": 2, "live": 2}, "body": {"dark": 4, "live": 0}}
        got = _arms_live_suffix(arms)
        assert "live 2" in got and "dark 6" in got

    @pytest.mark.parametrize("bad", [None, {}, "junk", 7, []])
    def test_it_never_raises_and_says_nothing_when_it_knows_nothing(self, bad):
        """A render must never cost a run, and an empty suffix is honest: no arms recorded is
        not the same claim as an arm that slept."""
        assert _arms_live_suffix(bad) == ""
