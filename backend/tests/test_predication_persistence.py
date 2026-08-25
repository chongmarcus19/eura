"""T1/T2 — the durable half, which is what makes session 10 different from session 1.

`item_state` lives in `in_session_state`. Nothing persisted it, and
`distill_session_async` writes only identity facts into `users.known_facts`. So without
this path every predication axis evaporates at session end: the fit concern raised in
session 1 is a question she asks again in session 10, and J1's variant-purchase gate
reverts to the collapsed behaviour on turn 1 of session 2.

These test the two ends — what gets written, and what comes back — plus the line
between them, which is the part that is a product decision rather than a mechanism:
a fact about the GARMENT is durable, a fact about THIS OCCASION is not.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.item_state import (
    RAISED_BY_CLOSET,
    observe_user_turn,
    seed_from_wardrobe,
    state_summary,
)
from services.memory.predication import predications_to_write
from services.memory.session_memory import _shape_wardrobe


class TestWhatGetsWritten:
    def test_a_fit_concern_is_durable(self):
        states: dict = {}
        observe_user_turn(states, "i've got a navy overshirt", turn=1)
        observe_user_turn(states, "make sure the overshirt is not too boxy", turn=2)
        pending = predications_to_write(states)
        assert any(f.get("fit_concern") == "boxy" for f in pending.values()), pending

    def test_a_durable_dislike_is_durable(self):
        states: dict = {}
        observe_user_turn(states, "i don't wear loafers", turn=1)
        pending = predications_to_write(states)
        assert any(f.get("general_dislike") for f in pending.values()), pending

    def test_declining_something_for_tonight_is_not_written(self):
        """THE LINE. An occasion request may never be inferred as a preference — that is
        CLAUDE.md's conservative-extraction rule, and it is only enforceable because
        `stance` and `general_dislike` are two fields stored in two places."""
        states: dict = {}
        observe_user_turn(states, "i've got black chelseas, but i don't want them tonight", turn=1)
        assert predications_to_write(states) == {}

    def test_her_own_proposals_are_not_written_to_his_closet(self):
        """A property she inferred about a garment he never confirmed owning has no
        business in his wardrobe. `raised_by` is the flag that knows the difference."""
        from controller.item_state import ItemState

        states = {"::blazer": ItemState(name="blazer", key="::blazer", raised_by="eura", fit_concern="boxy")}
        assert predications_to_write(states) == {}

    def test_a_seeded_row_can_still_learn_something_new(self):
        """The opposite direction, and it must stay open: he can tell us something about
        a garment the closet already knows."""
        states: dict = {}
        seed_from_wardrobe(states, [{"text": "navy overshirt", "confidence": 0.95}])
        observe_user_turn(states, "make sure the overshirt is not too boxy", turn=1)
        row = next(iter(states.values()))
        assert row.raised_by in ("user", RAISED_BY_CLOSET)
        assert predications_to_write(states), "a seeded garment could not learn a new fact"

    def test_a_session_that_learned_nothing_writes_nothing(self):
        states: dict = {}
        observe_user_turn(states, "i've got a navy overshirt", turn=1)
        assert predications_to_write(states) == {}

    def test_free_text_is_trimmed_to_the_column(self):
        """Trimmed at the last point before the write as well as at extraction. A value
        that reaches the DB too long fails the whole session-end sweep, not one row."""
        from controller.item_state import ItemState

        states = {"::tee": ItemState(name="tee", key="::tee", raised_by="user", fit_concern="x" * 200)}
        assert len(predications_to_write(states)["tee"]["fit_concern"]) <= 32


class TestWhatComesBack:
    def test_the_shaped_wardrobe_carries_the_axes(self):
        shaped = _shape_wardrobe(
            [
                {
                    "text": "navy overshirt",
                    "source": "heard",
                    "confidence": 0.9,
                    "last_referenced_at": None,
                    "brand": None,
                    "fit_concern": "boxy",
                    "condition_issue": None,
                    "wants_replacement": False,
                    "wants_variant": None,
                    "general_dislike": False,
                }
            ]
        )
        assert shaped[0]["fit_concern"] == "boxy"

    def test_a_row_from_an_unmigrated_database_still_shapes(self):
        """The fallback query drops the 062 columns, so the shaper has to tolerate a row
        without them. A coaching session one migration behind should coach, not 500."""
        shaped = _shape_wardrobe(
            [{"text": "navy overshirt", "source": "heard", "confidence": 0.9, "last_referenced_at": None}]
        )
        assert shaped and shaped[0]["fit_concern"] is None

    def test_seeding_folds_the_axes_back_onto_state(self):
        states: dict = {}
        seed_from_wardrobe(
            states,
            [
                {"text": "navy overshirt", "confidence": 0.9, "fit_concern": "boxy"},
                {"text": "brown loafers", "confidence": 0.9, "general_dislike": True},
            ],
        )
        summary = state_summary(states)
        assert summary["fit_concerns"] == ["navy overshirt (boxy)"]
        assert summary["general_dislikes"] == ["brown loafers"]

    def test_the_round_trip_survives_into_the_rendered_prompt(self):
        """The end-to-end claim: what session 1 learned reaches session 2's prompt. An
        axis that does not render is an axis that does not exist."""
        from prompts.eura_coaching_system import _format_item_state_for_prompt

        session_one: dict = {}
        observe_user_turn(session_one, "i've got a navy overshirt", turn=1)
        observe_user_turn(session_one, "make sure the overshirt is not too boxy", turn=2)
        pending = predications_to_write(session_one)

        # What the DB would hand back next session, shaped as the loader shapes it.
        rows = [
            {"text": name, "source": "heard", "confidence": 0.9, "last_referenced_at": None, **fields}
            for name, fields in pending.items()
        ]
        session_two: dict = {}
        seed_from_wardrobe(session_two, _shape_wardrobe(rows))
        block = _format_item_state_for_prompt(state_summary(session_two))
        assert "WATCH THE FIT" in block and "boxy" in block, block


class TestTheWriterUsesOneMatcher:
    def test_it_imports_divestments_row_matching_rather_than_reimplementing(self):
        """`item_state` canonicalises keys and `closet_items` does not, so one garment
        can be two rows down there. That question is answered in `_rows_matching`,
        including Marcus's match-unambiguity ruling. Answering it a second time here is
        how the last three rounds each produced a drifted copy of a rule."""
        import services.memory.predication as pred
        from services.memory.divestment import _rows_matching

        assert pred._rows_matching is _rows_matching
