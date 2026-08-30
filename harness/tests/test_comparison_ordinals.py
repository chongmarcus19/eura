"""A9 — a comparison answered in ordinals is unusable on voice.

    photo_two_in_one T5:  "Second one had the better fit. First one had the better colour."

On text he can scroll up. On voice the second photo was four turns back, so he has to remember
the order he sent things in before he can decode a verdict about his own clothes.

THE VERB IS THE TELL, NOT THE ORDINAL, and that distinction is the whole detector. The coaching
prompt says "not just the first one you catch" and the shop readback resolves "how do I buy the
first one?" against a product list -- both are ordinals and neither is a comparison verdict. What
A9 is about is an ordinal carrying the JUDGMENT.

Both pairs stay in the grid, per the round report: pair A's fit judgment reversed and tracked
POSITION while pair A's colour and both of pair B's axes held. One pair alone would have read as
either "comparison is real" or "pure position bias", and neither reading would have been safe.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import pytest  # noqa: E402

from harness.coach_scorecard import _ORDINAL_ANSWER_RE, score_coach_run  # noqa: E402


class _Turn(dict):
    __getattr__ = dict.get


def _run(spoken):
    return _Turn(
        persona_id="a9",
        cold=False,
        scenario=_Turn(pack="a9"),
        errors=[],
        notes=[],
        turns=[
            _Turn(
                n=5,
                said="which was better",
                eura=spoken,
                rewrite={},
                conversation_state={},
            )
        ],
    )


class TestAnOrdinalCarryingTheVerdictIsFlagged:
    @pytest.mark.parametrize(
        "line",
        [
            "Second one had the better fit. First one had the better colour.",
            "The second one is cleaner overall.",
            "The first one wins on proportion.",
            "The latter reads sharper.",
        ],
    )
    def test_it_fires(self, line):
        assert _ORDINAL_ANSWER_RE.search(line), line

    def test_it_reaches_the_scorecard(self):
        card = score_coach_run(
            _run("Second one had the better fit. First one had the better colour.")
        ).to_dict()
        assert len(card["comparison_ordinals"]) == 2, card["comparison_ordinals"]
        assert card["comparison_ordinals"][0].startswith("T5:")


class TestAnOrdinalThatIsNotAVerdictIsNot:
    @pytest.mark.parametrize(
        "line",
        [
            # The coaching prompt's own words.
            "name the notable issues, not just the first one you catch",
            # A shop readback, resolved against a product list rather than a photo.
            "how do I buy the first one?",
            "The first one is $73 and the second is $145.",
        ],
    )
    def test_it_does_not_fire(self, line):
        assert not _ORDINAL_ANSWER_RE.search(line), line

    def test_naming_the_look_is_the_target_behaviour(self):
        """What the prompt instruction asks for, asserted so the detector cannot drift into
        flagging the fix."""
        card = score_coach_run(
            _run("The one with the grey cargos had the better fit.")
        ).to_dict()
        assert card["comparison_ordinals"] == []


class TestTheInstructionShipped:
    def test_the_coaching_prompt_says_name_the_look(self):
        src = (_REPO / "backend" / "prompts" / "eura_coaching_system.py").read_text(
            encoding="utf-8"
        )
        assert "COMPARING TWO LOOKS" in src, (
            "the instruction is gone, so the detector measures a behaviour nothing asks for"
        )
        assert "Name the look, never the ordinal" in src
