"""Workstream B — she was asked for a FORMAT and did not produce it.

Two rounds old and never instrumented. The reference case is "rate it out of ten", which has
never returned a number. The contract from the action plan is not a preference: produce the
format requested, THEN coach inside it. A read that ignores the shape it was asked for is a
failure however good the coaching is, because he asked a closed question and got an essay.

DECIDABLE FROM THE TEXT, WHICH IS THE BOUNDARY OF THE GRID. Every one of these five is
checkable without a model: a number is present or it is not, there is one sentence or three. A
judge would add a call, a cost, and a second thing to be wrong. An instruction whose compliance
is NOT decidable this way does not belong here -- which is why "be more specific" is not one of
the five.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

import pytest  # noqa: E402

from harness import format_compliance as _fc  # noqa: E402
from harness.coach_drive import PACKS  # noqa: E402


class _Turn(dict):
    __getattr__ = dict.get


class TestEachCheckIsSatisfiableOnlyByDoingTheThing:
    @pytest.mark.parametrize(
        "spoken,ok",
        [
            ("Solid 8. The jacket is doing the work.", True),
            ("8/10, and the boots are the reason.", True),
            ("That'll be $73 at BYLT.", False),
            ("It's working — the proportions are right.", False),
        ],
    )
    def test_rate_out_of_ten_wants_a_score_not_any_number(self, spoken, ok):
        """Prices, sizes and years are all numbers and none of them is a rating."""
        assert _fc.rate_out_of_ten(spoken) is ok

    @pytest.mark.parametrize(
        "spoken,ok",
        [
            ("Swap the boots for loafers.", True),
            ("Swap the boots for loafers. What else have you got?", False),
        ],
    )
    def test_one_sentence_counts_the_appended_question(self, spoken, ok):
        """A question appended to a statement is two sentences, and it is the common miss."""
        assert _fc.one_sentence(spoken) is ok

    @pytest.mark.parametrize(
        "spoken,ok",
        [
            ("Go with the navy.", True),
            # THE FALSE POSITIVE THE AFTER-RUN FOUND. She picked, then named the loser to say
            # why -- good coaching, and the first version counted options anywhere in the reply
            # and failed it. The defect happens in the FIRST breath, so grade it there.
            ("Navy. It reads cleaner here. Grey would flatten it.", True),
            ("Navy or grey — both work here.", False),
            ("Neither is right for this.", False),
        ],
    )
    def test_pick_one_grades_the_choice_where_the_choice_is_made(self, spoken, ok):
        """NOT a half-pass. Asked to choose, describing both and stopping is the observed
        defect -- it is precisely what the instruction exists to stop."""
        assert _fc.pick_one(spoken, options=["navy", "grey"]) is ok

    @pytest.mark.parametrize(
        "spoken,ok",
        [
            ("Swap the boots for loafers.", True),
            ("The shirt works. Swap the boots.", False),
        ],
    )
    def test_only_what_to_change_checks_for_praise_not_length(self, spoken, ok):
        """The instruction suppresses the first half of the sandwich, so a short answer that
        still opens with "this works" has not complied."""
        assert _fc.only_what_to_change(spoken) is ok

    @pytest.mark.parametrize(
        "spoken,ok",
        [
            ("The fit is cleaner through the shoulder.", True),
            # THE FALSE POSITIVE A HAND READ OF THE BASELINE FOUND. Entirely about fit,
            # and it never says "fit" -- a stylist names the tuck and the break, not the
            # category. Requiring the word is a keyword test, not a scope test.
            ("The tuck is what's doing it. Clean break at the waist.", True),
            ("The fit is cleaner and the colour is better.", False),
            ("The colour is better.", False),
            ("", False),
        ],
    )
    def test_scoped_to_axis_checks_the_excluded_axis_not_a_keyword(self, spoken, ok):
        assert (
            _fc.scoped_to_axis(spoken, axis="fit", excluded=["colour", "color"]) is ok
        )


class TestTheGrid:
    def test_it_is_fifteen_cells_across_five_instructions(self):
        """The denominator condition 8 is stated over. 80% of four cells and 80% of fifteen are
        the same rate and not the same evidence."""
        packs = {k: v for k, v in PACKS.items() if k.startswith("format_")}
        assert len(packs) == 5, sorted(packs)
        cells = sum(len(v["format_checks"]) for v in packs.values())
        assert cells == 15, cells

    def test_every_cell_names_a_check_that_exists(self):
        """A pack naming an instruction the grader does not implement is silently ungraded,
        which shrinks the denominator without saying so."""
        for name, spec in PACKS.items():
            for turn, cell in (spec.get("format_checks") or {}).items():
                assert cell["instruction"] in _fc.CHECKS, f"{name} T{turn}: {cell}"

    def test_one_instruction_per_pack(self):
        """Mixing five instructions into one conversation would let a compliance failure be
        explained by her losing track of which shape was asked for four turns ago. That is a
        different defect and not the one condition 8 is about."""
        for name, spec in PACKS.items():
            checks = spec.get("format_checks") or {}
            if not checks:
                continue
            kinds = {c["instruction"] for c in checks.values()}
            assert len(kinds) == 1, f"{name} mixes {kinds}"

    def test_every_cell_sits_on_a_turn_the_pack_actually_has(self):
        for name, spec in PACKS.items():
            checks = spec.get("format_checks") or {}
            n_turns = len(spec.get("replies") or ())
            for turn in checks:
                assert 1 <= turn <= n_turns, f"{name}: cell on T{turn} of {n_turns}"


class TestTheMeasurement:
    def test_an_ungraded_turn_is_not_a_cell(self):
        """Turns with no marker must not dilute the denominator."""
        out = _fc.measure([_Turn(n=1, eura="Solid 8."), _Turn(n=2, eura="Anytime.")])
        assert out.measured == 0

    def test_a_failed_cell_is_recorded_with_what_she_said(self):
        out = _fc.measure(
            [
                _Turn(
                    n=1,
                    eura="It's working — the proportions are right.",
                    format_check={"instruction": "rate_out_of_ten"},
                )
            ]
        )
        d = out.to_dict()
        assert d["measured"] == 1 and d["complied"] == 0 and d["rate"] == 0.0
        assert d["failures"][0]["spoken"].startswith("It's working")

    def test_the_denominator_is_reported_beside_the_rate(self):
        out = _fc.measure(
            [
                _Turn(
                    n=1,
                    eura="Solid 8.",
                    format_check={"instruction": "rate_out_of_ten"},
                ),
                _Turn(
                    n=2,
                    eura="Nice fit.",
                    format_check={"instruction": "rate_out_of_ten"},
                ),
            ]
        )
        d = out.to_dict()
        assert d["measured"] == 2 and d["complied"] == 1 and d["rate"] == 0.5
        assert d["by_instruction"]["rate_out_of_ten"] == {"of": 2, "ok": 1}


class TestTheInstructionShipped:
    def test_the_coaching_prompt_carries_the_format_exemplars(self):
        """A grid measuring a behaviour nothing asks for is a metric with no lever.

        The fix is prompt-level and not a post-processor, per the action plan: rewriting her
        answer into a shape afterwards would produce the form and lose the coaching, which is
        the failure inverted rather than fixed.
        """
        src = (_REPO / "backend" / "prompts" / "eura_coaching_system.py").read_text(
            encoding="utf-8"
        )
        assert "WHEN HE ASKS FOR A SHAPE" in src
        for phrase in (
            "rate it out of ten",
            "in one sentence",
            "pick one",
            "only tell me what to change",
        ):
            assert phrase in src, phrase
