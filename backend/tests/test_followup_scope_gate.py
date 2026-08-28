"""F1 — the follow-up door was not gated, and the first wave proved it.

`_look_repair` and `_phantom_recapture_repair` gate `_narrate_rating_coaching`. The FOLLOW-UP
door in `selection_handlers` renders the held read and was gated by nothing, so on the first
Phase D wave the closet substitution stopped and the unscoped claim did not:

    "what about swapping to the boots, does that still work"
    -> "Yeah, boots are the stronger call — more weight behind the whole thing."
    -> "Brown suede chukkas... They're already on camera so I know they work."

Footwear was occluded on 60 of 60 readings of that photo. `NOT IN THIS FRAME` already reaches
that prompt through `render_advisor_block` and the model overrode it — which is W1's original
lesson arriving a second time: every constraint written as a prompt rule failed on the fixture,
and every one moved into code held.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.handlers.selection_handlers import _followup_scope_repair  # noqa: E402


class _State:
    def __init__(self, verdict, look_state="successful_observation"):
        self._v = verdict
        self.look_state = look_state

    def get_verdict(self):
        return self._v


_OCCLUDED_FOOTWEAR = {
    "perception": {
        "garments": [
            {"role": "top", "description": "white crinkled button-up shirt"},
            {"role": "bottom", "description": "grey high-waisted trousers"},
        ],
        "framing": {"read_confidence": "high", "occluded": ["footwear"], "full_body_visible": False},
    }
}


class TestTheFollowUpDoorIsGated:
    def test_a_question_about_an_occluded_region_repairs(self):
        out = _followup_scope_repair(_State(_OCCLUDED_FOOTWEAR), "what about the boots")
        assert out, "the follow-up door answered about footwear the frame does not contain"
        assert "[LOOK]" in out

    def test_a_question_about_a_visible_region_passes_through(self):
        """The control, and the one that matters most: over-firing here would make her refuse
        questions she can answer, which `scope_covers` calls the worse of the two errors."""
        assert _followup_scope_repair(_OCCLUDED_FOOTWEAR and _State(_OCCLUDED_FOOTWEAR), "and the trousers?") == ""

    def test_a_question_naming_no_garment_passes_through(self):
        """With no target there is no scope to fall short of, and volunteering a limitation
        nobody asked about turns a good read into an apology."""
        assert _followup_scope_repair(_State(_OCCLUDED_FOOTWEAR), "what would you change") == ""

    def test_it_delegates_rather_than_reimplementing(self):
        """The question — does the held look contain the region he asked about — is identical
        to the rating narrator's, and two spellings of one answer are how three defects reached
        production last round. It exists as a separate CALL SITE, not a second implementation,
        because the two doors return different shapes."""
        src = (Path(__file__).parent.parent / "controller" / "handlers" / "selection_handlers.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "from .rating_handlers import _scope_repair" in code
        assert "return _scope_repair(state, user_input)" in code

    def test_it_never_raises(self):
        assert _followup_scope_repair(None, "what about the boots") == ""

        class Hostile:
            def get_verdict(self):
                raise RuntimeError("boom")

            look_state = "successful_observation"

        assert _followup_scope_repair(Hostile(), "what about the boots") == ""


class TestTheGateRunsBeforeTheHeldReadIsRendered:
    def test_the_scope_check_precedes_the_advisor_block(self):
        import inspect

        from controller.handlers.selection_handlers import SelectionHandlersMixin

        src = inspect.getsource(SelectionHandlersMixin._fork_improvement_answer)
        assert "_followup_scope_repair(" in src
        assert src.index("_followup_scope_repair(") < src.index("render_advisor_block(verdict)")
