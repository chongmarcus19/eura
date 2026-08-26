"""The truncation guard — post-calibration defect 2.

The workwear run shipped a response that ended "...tell me what is missing or
worn out and we". The 150-token model ceiling cut the clause; `_guard` classified
the malformation as INHERITED (correctly — the rewriter did not cause it) and then
shipped it anyway. Attribution is not repair.

Half of this file is the FALSE-POSITIVE half, and it is the half that matters:
this stage deletes shipped text, so a rule that fires on ordinary speech costs the
user a real sentence. Every "keeps" case below is a sentence that must survive.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from controller.response_rewriter import begin_rewrite_capture, rewrite_capture, trim_incomplete_tail


class TestTrimsRealTruncations:
    def test_the_workwear_run(self):
        """The response this guard exists for, verbatim from the 08-25 batch."""
        text = (
            "Navy chore coat, white tee, dark denim, brown boots. "
            "Next time you're in front of the closet, tell me what is missing or worn out and we"
        )
        assert trim_incomplete_tail(text) == "Navy chore coat, white tee, dark denim, brown boots."

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("Wear the boots. They hold up because", "Wear the boots."),
            ("That's the base. Swap the tee if", "That's the base."),
            ("Go with the blazer. It reads sharper when", "Go with the blazer."),
            ("Take the chore coat. I'd size up but", "Take the chore coat."),
            ("Navy chinos work. Grab the belt and I", "Navy chinos work."),
            ("Wear it open. Cuff the denim so I", "Wear it open."),
            ("That's the fit. The collar sits better than", "That's the fit."),
            ("Keep the boots. You want something that you", "Keep the boots."),
        ],
    )
    def test_severed_tails(self, text, expected):
        assert trim_incomplete_tail(text) == expected

    def test_dangling_announcement(self):
        """J5 — a complete sentence in the wrong place, not a severed one."""
        assert trim_incomplete_tail("That's the fit. One thing.") == "That's the fit."

    def test_question_mark_survives_as_the_kept_sentence(self):
        assert trim_incomplete_tail("What are you working with? I'd start with the") == ("What are you working with?")


class TestFalsePositives:
    @pytest.mark.parametrize(
        "text",
        [
            # The case the board named by hand: a short final sentence containing "and".
            "Jacket and boots. That is the fit.",
            "Navy blazer and white oxford.",
            # Terminal punctuation present — the guard must not even look.
            "I think so.",
            "That's what it's made of.",
            "Nothing to worry about.",
            "Throw it on. I don't want to.",
            "Either works — this or that.",
            "You can wear it with the boots or the sneakers.",
            "What do you have to work with?",
            "Is that the one you meant?",
            # Documented-correct A1 repair output, missing only a final period.
            # See _NAKED_FUNCTION_TAIL_RE: "that" and "it" close real sentences.
            "That's the base with that",
            "You nailed it",
            # An announcement that actually announces something.
            "One thing — a watch would finish it.",
            "A couple of things: the collar, and the length.",
        ],
    )
    def test_kept_intact(self, text):
        assert trim_incomplete_tail(text) == text


class TestNeverMakesItWorse:
    def test_never_empties_a_turn(self):
        """A turn that is nothing BUT a fragment is left for the malformed gate.

        Silence is worse than a fragment, and the honest repair for that turn is a
        regeneration rather than an amputation.
        """
        assert trim_incomplete_tail("and we") == "and we"
        assert trim_incomplete_tail("tell me what is missing or worn out and we") == (
            "tell me what is missing or worn out and we"
        )

    @pytest.mark.parametrize("value", [None, "", "   ", 17, [], {"a": 1}])
    def test_non_string_and_blank_passthrough(self, value):
        assert trim_incomplete_tail(value) == value

    def test_output_is_never_longer(self):
        text = "Wear the boots. They hold up because"
        assert len(trim_incomplete_tail(text)) <= len(text)


class TestCapture:
    def test_trim_is_recorded_as_a_stage(self):
        text = "Navy chore coat, white tee. Tell me what is worn out and we"
        begin_rewrite_capture(text)
        trim_incomplete_tail(text)
        cap = rewrite_capture()
        stages = [s for s in cap["stages"] if s["stage"] == "truncation"]
        assert len(stages) == 1
        assert stages[0]["patterns_fired"] == ["dangling_connective"]
        # The INPUT was malformed, so this is not a rewriter fire — it is a repair.
        # `_is_malformed` reads the same tail as `severed_complement`; the two lists
        # overlap without being identical, and this stage is deliberately the wider
        # of the two (it repairs, so a miss costs a shipped fragment; the gate fails
        # a run, so a miss there costs only a report line).
        assert stages[0]["rejected"] is None
        assert stages[0]["inherited_malformation"] == "severed_complement"
        assert cap["validity_fires"] == 0

    def test_clean_response_records_no_stage(self):
        begin_rewrite_capture("Jacket and boots. That is the fit.")
        trim_incomplete_tail("Jacket and boots. That is the fit.")
        assert [s for s in rewrite_capture()["stages"] if s["stage"] == "truncation"] == []
