"""W0.1 — every GATE_FIELDS member must be projected by `to_dict`, property or not.

THE DEFECT THIS PINS. `CoachScorecard.to_dict` is a hand-listed dict literal and `GATE_FIELDS` is
a separate tuple. Fifteen of the sixteen members are dataclass fields and were listed; the
sixteenth, `image_consumption_narrate`, is a @property and was not. `gate_failures` reads
GATE_FIELDS through `getattr`, which resolves properties, so the gate DID fail on it — the sweep
report's own `_RECOVERED` map exists because the field's detail row never reached scorecard.json
while the verdict did.

So the failure was never "a silently clean run". It was a gate whose evidence a consumer could
only get by knowing to look in a sibling sub-object. That is the thing a projection test catches
and a verdict test does not, which is why this asserts over KEYS rather than over `gate()`.

Written against the tuple rather than against a literal list of sixteen names: a test that
enumerates the gates by hand needs editing every time a gate is added, and would have been edited
by the same commit that forgot the projection key.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.coach_scorecard import CoachScorecard  # noqa: E402
from harness.image_consumption import ImageConsumption as _ImageConsumption  # noqa: E402


def _card() -> CoachScorecard:
    """An empty card. Projection is a shape question, so nothing needs to have fired."""
    return CoachScorecard()


class TestEveryGateIsProjected:
    def test_no_gate_field_is_missing_from_to_dict(self):
        """The regression. Add a gate to GATE_FIELDS without a to_dict key and this fails."""
        emitted = set(_card().to_dict())
        missing = [f for f in CoachScorecard.GATE_FIELDS if f not in emitted]
        assert not missing, (
            f"GATE_FIELDS members absent from to_dict(): {missing}. A gate that fails a run must "
            "carry its own detail row into scorecard.json — recovering it from a sibling is what "
            "_RECOVERED had to do for image_consumption_narrate."
        )

    def test_image_consumption_narrate_is_the_specific_case(self):
        """Named explicitly: it is a @property, and the property is why it was missed."""
        assert "image_consumption_narrate" in CoachScorecard.GATE_FIELDS
        assert isinstance(getattr(CoachScorecard, "image_consumption_narrate"), property)
        assert "image_consumption_narrate" in _card().to_dict()

    def test_multi_occasion_complete_is_projected_too(self):
        """Not in GATE_FIELDS but appended by gate_failures, so it is a gate by behaviour."""
        assert "multi_occasion_complete" in _card().to_dict()


class TestTheGateVerdictAlreadyWorked:
    """Guards the half of the story that was NOT broken, so a future 'fix' does not remove it."""

    def test_gate_failures_resolves_properties(self):
        card = _card()
        card.image_consumption = _ImageConsumption(asked_him_to_narrate=[{"n": 3, "why": "narrate ask"}])
        assert "image_consumption_narrate" in card.gate_failures()
        assert card.gate() == "FAIL"

    def test_a_narrate_fire_reaches_the_projection(self):
        card = _card()
        card.image_consumption = _ImageConsumption(asked_him_to_narrate=[{"n": 3, "why": "narrate ask"}])
        d = card.to_dict()
        assert d["image_consumption_narrate"] == [{"n": 3, "why": "narrate ask"}]
        assert d["gate"] == "FAIL"
        assert "image_consumption_narrate" in d["gate_failures"]
