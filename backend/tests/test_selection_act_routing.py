"""W2 routing (board #25) — the speech act on the path the failing acts actually take.

WHAT THE CROSSED REPLAY FOUND. `compute_lead` was wired into the fork rating narrator and
the chat follow-up, and never into `selection_handlers`. So on trial-crossed-33fa5855:

    change_request   0 of 9    0%
    focal_query      1 of 15   7%
    rejection        0 of 15   0%
    doubt           10 of 15  67%     <- the only act NOT routed here

Every act that failed was an act routed into `_answer_a_clean_yes`, whose narrator `kind`
had no branch — so control fell through to `return base_response` and the handler's authored
strings went out VERBATIM. Two strings, 37 occurrences each, co-occurring on all 37 cells.

The mechanism was neither the model nor the rewriter: it was a canned endorsement answering
whatever was asked.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.selection_handlers import _selection_lead

_VERDICT = {
    "derived": {"disposition": "yes"},
    "verdict_block": {
        "verdict": {"judgment": "clean"},
        "whats_carrying_it": "the tucked shirt",
        "breaks": [{"id": "b1", "mechanic": "proportion", "what": "the chinos are wide", "severity": "minor"}],
    },
    "situation_block": {},
    "fit_block": {"fixes": []},
}


class TestTheActReachesTheSelectionPath:
    @pytest.mark.parametrize(
        "said,expected",
        [
            ("what would you change", "a change"),
            ("and the shoes?", "the shoes"),
            ("let me try something else", "his rejection"),
        ],
    )
    def test_each_failing_act_now_produces_its_own_lead(self, said, expected):
        """These three scored 0, 7 and 0 percent. A lead is what the fork narrator gets and
        this path did not."""
        assert expected in _selection_lead(said, _VERDICT)

    def test_a_plain_question_still_leads_from_the_artifact(self):
        """Backward compatibility: a turn with no act behaves as before."""
        assert "the chinos are wide" in _selection_lead("how does this look", _VERDICT)

    def test_it_never_raises(self):
        """A lead is a hint. Losing it must cost the hint, not the turn."""
        assert _selection_lead("what would you change", None) == ""
        assert _selection_lead("", {}) == ""


class TestTheCleanYesBranchExists:
    """The absence of this branch WAS the defect: kind=clean_yes matched nothing, so the
    canned parts were returned unnarrated and untouched by the act."""

    def test_the_narrator_has_a_clean_yes_branch(self):
        import inspect

        from controller.handlers.selection_handlers import SelectionHandlersMixin

        src = inspect.getsource(SelectionHandlersMixin._narrate_selection_coaching)
        assert 'kind == "clean_yes"' in src, "clean_yes still falls through to base_response"

    def test_the_lead_is_appended_last(self):
        """C1's placement: the tail is the one position this codebase has found instructions
        reliably survive."""
        import inspect

        from controller.handlers.selection_handlers import SelectionHandlersMixin

        src = inspect.getsource(SelectionHandlersMixin._narrate_selection_coaching)
        assert src.index("LEAD_RULE") > src.index('kind == "clean_yes"')

    def test_both_selection_call_sites_pass_a_lead(self):
        import inspect

        from controller.handlers.selection_handlers import SelectionHandlersMixin

        for fn in (
            SelectionHandlersMixin._fork_improvement_answer,
            SelectionHandlersMixin._answer_a_clean_yes,
        ):
            assert "_selection_lead(" in inspect.getsource(fn), fn.__name__
