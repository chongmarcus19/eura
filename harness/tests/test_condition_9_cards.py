"""C9 — the narrowed card ruling, split so the feature and the defect stop sharing a number.

Marcus, 2026-08-29: a card that REINFORCES A RECOMMENDATION is the feature working. A card on a
garment named in a solicitation, a repair, or in passing is the defect. The old instrument
counted cards, so one number carried both and a lower number looked better either way -- which
is how a suppression rule and a working feature would have been graded identically.

The split is on HER STANCE on the carding turn, via `grounding._stance_of`, which is the same
predicate `coverage.entities_of` already uses to keep prescriptions out of the evidence gate.
Not a fourth private notion of "she recommended something": the first three drifted, which is
the whole argument of the durability detector.

WHAT IT LOOKS LIKE ON THE PHASE D WAVE, which is why it earns its place. Four card turns exist
across the runs pulled from Drive, and under the old count they were four cards:

    photo_long_session   T1  "Add your brown leather belt"            reinforcing
    photo_long_session   T6  "you've already got all three"           incidental
    photo_then_followup  T3  "Brown boots work perfectly"             incidental
    photo_two_in_one_b   T5  comparison recap                         incidental

One feature, three defects.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from harness.coach_scorecard import score_coach_run  # noqa: E402


class _Turn(dict):
    __getattr__ = dict.get


def _run(spoken: str, *, cards: int = 1):
    return _Turn(
        persona_id="c9",
        cold=False,
        scenario=_Turn(pack="c9"),
        errors=[],
        notes=[],
        turns=[
            _Turn(
                n=1,
                said="how does this look",
                eura=spoken,
                reference_cards=[{"item": "belt"}] * cards,
                reference_card_outcomes=[],
                rewrite={},
                conversation_state={},
            )
        ],
    )


class TestTheSplitFollowsHerStance:
    def test_a_card_beside_a_recommendation_is_reinforcing(self):
        card = score_coach_run(
            _run("Add your brown leather belt to pull the tones together.")
        ).to_dict()
        assert card["card_turns"] == [1]
        assert card["card_turns_reinforcing"] == [1]
        assert card["card_turns_incidental"] == []

    def test_a_card_beside_a_recap_is_incidental(self):
        card = score_coach_run(
            _run(
                "Dark indigo jeans, navy crewneck, brown boots. You've already got all three."
            )
        ).to_dict()
        assert card["card_turns"] == [1]
        assert card["card_turns_reinforcing"] == []
        assert card["card_turns_incidental"] == [1]

    def test_a_turn_with_no_card_joins_neither_list(self):
        """Zero cards is not zero of each kind -- it is a turn the gate never reached."""
        card = score_coach_run(_run("Looks good.", cards=0)).to_dict()
        assert card["card_turns"] == []
        assert card["card_turns_reinforcing"] == []
        assert card["card_turns_incidental"] == []

    def test_the_two_lists_partition_the_card_turns(self):
        """Neither double-counted nor dropped: every card turn lands in exactly one."""
        card = score_coach_run(_run("Add a brown belt.")).to_dict()
        both = set(card["card_turns_reinforcing"]) & set(card["card_turns_incidental"])
        assert not both, both
        assert (
            sorted(card["card_turns_reinforcing"] + card["card_turns_incidental"])
            == card["card_turns"]
        )


class TestTheConsoleSaysWhichKind:
    def test_both_lists_reach_render(self):
        from harness.coach_scorecard import CoachScorecard

        c = CoachScorecard(persona_id="c9")
        c.reference_cards = 2
        c.card_turns = [1, 6]
        c.card_turns_reinforcing = [1]
        c.card_turns_incidental = [6]
        out = c.render()
        assert "reinforcing" in out and "incidental" in out, (
            "the narrowed ruling is in scorecard.json and invisible to a reader, which is the "
            "state condition 12's arms were in yesterday"
        )
