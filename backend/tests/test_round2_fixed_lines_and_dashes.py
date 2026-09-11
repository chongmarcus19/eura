"""Round 2 (P10) — three rewrite-chain defects seen on live tester sessions, 2026-09-10.

1. A FIXED LINE LOST ITS RECOVERY QUESTION. The second handler timeout in a session shipped
   "Sorry, that's taking longer than expected." — `suppress_repeat_question` cut "Want to try
   again?" because the first timeout had already "asked" it. The user got an apology with
   nothing to do next, and opened a new conversation to retry. Fixed lines (canned apologies,
   the timeout line) now skip that cut, on a TURN-SCOPED flag.
2. THE EM-DASH REPAIR MADE A SPLICE AND A FRAGMENT. "is the clean, classic move — fits the
   groomsman role" → "…move, fits…"; "Before I pull anything — what kind of shirts…" →
   "Before I pull anything. What kind…".
3. AN OPTIONS LIST WAS CUT AS A SECOND QUESTION. "What kind of shirts are we talking? Blouses,
   button-downs, knits?" lost the options that made it easy to answer.
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.response_rewriter import reduce_em_dash_density, suppress_extra_questions  # noqa: E402

_SRC = Path(__file__).parent.parent.joinpath("controller/mira_controller.py").read_text()


# --------------------------------------------------------------------------- 1. fixed lines


class TestAFixedLineKeepsItsAsk:
    def test_the_flag_is_turn_scoped(self):
        """Blanked at the top of every turn, beside `_last_canned_turn` — so the NEXT, ordinary
        turn with a repeated question is still cut. A flag that outlived its turn would switch
        repeat-question suppression off for the rest of the session."""
        blank = re.search(r"^\s*self\._fixed_line_this_turn = False\s*$", _SRC, re.M)
        assert blank, "process_user_request must blank _fixed_line_this_turn at the top of the turn"
        assert _SRC.index("self._last_canned_turn = {}") < blank.start()
        assert blank.start() < _SRC.index("final_response = suppress_repeat_question(")

    def test_only_the_repeat_question_stage_is_gated(self):
        gate = _SRC.index('if not getattr(self, "_fixed_line_this_turn", False):')
        call = _SRC.index("final_response = suppress_repeat_question(")
        extra = _SRC.index("final_response = suppress_extra_questions(final_response)")
        assert gate < call < extra
        # The gated block ends before the next stage starts: suppress_extra_questions is not
        # nested under the gate (it sits at the outer indentation).
        gate_indent = len(_SRC[:gate].rsplit("\n", 1)[1])
        extra_indent = len(_SRC[:extra].rsplit("\n", 1)[1])
        assert extra_indent == gate_indent

    def test_a_canned_turn_sets_the_flag_before_the_telemetry_note(self):
        from controller.mira_controller import MiraController

        class _Ctl:
            _note_canned_turn = MiraController._note_canned_turn

            def __init__(self):
                self._last_canned_turn = {}
                self._fixed_line_this_turn = False

        ctl = _Ctl()
        ctl._note_canned_turn("handler:small_talk", RuntimeError("boom"))
        assert ctl._fixed_line_this_turn is True
        body = _SRC[_SRC.index("def _note_canned_turn") :]
        assert body.index("self._fixed_line_this_turn = True") < body.index("turn_record.note(**_fields)")

    def test_a_timeout_sets_the_flag_but_is_not_booked_as_a_canned_turn(self):
        """test_canned_turn_attribution keeps a slow handler out of the crash population; the
        flag only protects the line's recovery question."""
        from controller.mira_controller import MiraController

        c = MiraController.__new__(MiraController)
        c._inject_timeout = True
        c._fixed_line_this_turn = False
        c._last_canned_turn = {}

        async def _slow(*_a, **_k):
            await asyncio.sleep(5)

        c._handle_small_talk = _slow
        out = asyncio.run(c._execute_handler("small_talk", {}, "hey", {}))
        assert out["response"] == "Sorry, that's taking longer than expected. Want to try again?"
        assert c._fixed_line_this_turn is True
        assert c._last_canned_turn == {}


# --------------------------------------------------------------------------- 2. em dashes


@pytest.mark.parametrize(
    "said, want",
    [
        # A subjectless verb continues a clause that already has its verb.
        (
            "The white shirt is the clean, classic move — fits the role without overthinking it.",
            "The white shirt is the clean, classic move and fits the role without overthinking it.",
        ),
        # A subordinate clause on the left is not a sentence on its own.
        (
            "Before I pull anything — what kind of shirts are we talking?",
            "Before I pull anything, what kind of shirts are we talking?",
        ),
        ("If it's outdoors — go linen.", "If it's outdoors, go linen."),
        # No clause to continue: the old comma pairing stands.
        ("That navy blazer — works with everything — keep it.", "That navy blazer, works with everything, keep it."),
        # The pinned defaults are unchanged.
        ("Canvas pants — heavyweight tee — that's the base.", "Canvas pants, heavyweight tee, that's the base."),
        ("Clean, sharp, done — that's you.", "Clean, sharp, done. That's you."),
    ],
)
def test_em_dash_repair_reads_the_shape_of_each_side(said, want):
    assert reduce_em_dash_density(said) == want


# --------------------------------------------------------------------------- 3. option lists


@pytest.mark.parametrize(
    "said, want",
    [
        (
            "What kind of shirts are we talking? Blouses, button-downs, knits?",
            "What kind of shirts are we talking: Blouses, button-downs, knits?",
        ),
        # Brand lists keep their case.
        ("What kind of shirts? Uniqlo, COS or Arket?", "What kind of shirts: Uniqlo, COS or Arket?"),
        # A garment list starts lowercase after the colon.
        ("Which one do you want? Loafers, boots or sneakers?", "Which one do you want: loafers, boots or sneakers?"),
    ],
)
def test_an_options_list_is_folded_into_its_question(said, want):
    assert suppress_extra_questions(said) == want


@pytest.mark.parametrize(
    "said, want",
    [
        # A follow-up question — conjunction, auxiliary or wh-word — is still a second question.
        ("Go with the navy. What shoes? And is this indoors or out?", "Go with the navy. What shoes?"),
        ("What's the occasion? Is it formal?", "What's the occasion?"),
        ("What's the occasion? Which is it, work or weekend?", "What's the occasion?"),
    ],
)
def test_a_real_second_question_is_still_cut(said, want):
    assert suppress_extra_questions(said) == want
