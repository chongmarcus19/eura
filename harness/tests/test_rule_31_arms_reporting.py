"""Condition 8 cannot be certified without knowing which arms were live. Board #61.

THE WAVE ALREADY MADE THIS MISTAKE. Nineteen runs reported `personal_attribute_claims: 0`
and two of them ran on the `no_analysis` persona, whose colour arm is dark by construction.
Nothing in any scorecard said so, so a zero that meant NOT MEASURED was indistinguishable
from a zero that meant HELD — the same confusion that voided the 2026-08-24 clean sheet.

Per arm, per run: turns live, turns dark. Not a boolean, because HUMAN-1 made the body arm
turn-scoped — dark on a turn a frame arrived, live on the rest — so one run legitimately
carries both.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.coach_scorecard import CoachScorecard  # noqa: E402


def _card(arms_per_turn):
    card = CoachScorecard(
        persona_id="p", cold=False, persona_mode="scripted", pack="x", turns=0
    )
    for arms in arms_per_turn:
        for arm in ("colour", "body"):
            row = card.rule_31_arms_live.setdefault(arm, {"live": 0, "dark": 0})
            row["live" if arms.get(arm) else "dark"] += 1
    return card


class TestTheArmsAreReportedPerArm:
    def test_a_fully_live_run_says_so(self):
        c = _card([{"colour": True, "body": True}] * 3)
        assert c.to_dict()["rule_31_arms_live"] == {
            "colour": {"live": 3, "dark": 0},
            "body": {"live": 3, "dark": 0},
        }

    def test_the_no_analysis_persona_reads_dark_on_colour_and_live_on_body(self):
        """The exact two runs this wave could not certify."""
        c = _card([{"colour": False, "body": True}] * 4)
        d = c.to_dict()["rule_31_arms_live"]
        assert d["colour"] == {"live": 0, "dark": 4}
        assert d["body"] == {"live": 4, "dark": 0}

    def test_one_run_carries_both_because_the_body_arm_is_turn_scoped(self):
        """HUMAN-1. A frame arrives on turn two and the body arm goes dark for that turn only.
        A per-run boolean would have to pick one and would be wrong either way."""
        c = _card([{"colour": True, "body": True}, {"colour": True, "body": False}])
        assert c.to_dict()["rule_31_arms_live"]["body"] == {"live": 1, "dark": 1}

    def test_a_run_that_reported_nothing_is_not_an_all_live_run(self):
        """The failure being closed: absent must not render as live. None, not {}."""
        c = _card([])
        assert c.to_dict()["rule_31_arms_live"] is None
