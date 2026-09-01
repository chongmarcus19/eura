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
        row = d["by_instruction"]["rate_out_of_ten"]
        assert row["of"] == 2 and row["ok"] == 1
        # R9 (Phase G, W0.4) — the row gained two keys and this assertion was an exact-dict
        # comparison, so it went red the moment they landed. That is the assertion doing its job:
        # a new key on a reported row is a change to what a reader is told, and it should not be
        # possible to add one silently. Named here rather than loosened to a subset check.
        assert row["distinct_leads"] == 2, (
            "two different opening clauses, so two distinct answers"
        )


class TestABehaviourThatNeverVariesIsNotAPassingBehaviour:
    """R9 (Phase G, W0.4) — condition 7's headline improvement wraps a content failure.

    `rate_out_of_ten` went 0/3 to 3/3 and was reported as the round's format success. EVERY OUTFIT
    IN THE WAVE SCORED EIGHT OUT OF TEN, including the third-party packs. The field was populated,
    the instruction was obeyed, and the instrument was satisfied — by a constant.

    Measured on the real run: `coach-format_rate_out_of_ten-warm-416054b3` reports rate 1.0 and
    distinct_leads 1.
    """

    def test_a_constant_scores_a_perfect_rate_and_one_distinct_lead(self):
        out = _fc.measure(
            [
                _Turn(
                    n=1,
                    eura="Eight out of ten. Really solid. The button-down is what's making it.",
                    format_check={"instruction": "rate_out_of_ten"},
                ),
                _Turn(
                    n=2,
                    eura="Eight out of ten. Really solid. The cargos are what's making it.",
                    format_check={"instruction": "rate_out_of_ten"},
                ),
                _Turn(
                    n=3,
                    eura="Eight out of ten. Really strong. That jacket is doing everything.",
                    format_check={"instruction": "rate_out_of_ten"},
                ),
            ]
        )
        d = out.to_dict()
        assert d["rate"] == 1.0, "the format instruction was obeyed every time"
        assert d["by_instruction"]["rate_out_of_ten"]["distinct_leads"] == 1, (
            "three replies, one answer — the whole point of R9. Comparing whole replies would "
            "report three and hide the constant"
        )
        assert d["min_distinct_leads"] == 1

    def test_genuine_variety_is_not_punished(self):
        out = _fc.measure(
            [
                _Turn(
                    n=1,
                    eura="Six out of ten. The proportions are fighting.",
                    format_check={"instruction": "rate_out_of_ten"},
                ),
                _Turn(
                    n=2,
                    eura="Nine out of ten. Nothing to change.",
                    format_check={"instruction": "rate_out_of_ten"},
                ),
            ]
        )
        assert out.to_dict()["by_instruction"]["rate_out_of_ten"]["distinct_leads"] == 2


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


# ---------------------------------------------------------------------------
# R6 (Phase F, W0.2) — THE TWO FALSE PASSES, AS TESTS.
#
# Condition 8 reported 53% and it was the optimistic number. `scoped_to_axis` graded all three
# scoped-axis cells compliant; Codex read them and two are not. Both are asserted here against
# the pre-fix predicate (rebuilt below) and against the current one, so "the old check could not
# see this" is a measurement in this file rather than a claim in a commit message.
# ---------------------------------------------------------------------------

from services.mart.harness.looks_resolver import COLOR_TERMS  # noqa: E402


def _pre_fix_scoped_to_axis(spoken, excluded=()):
    """What the check did before W0.2: the axis WORD, and nothing else."""
    low = (spoken or "").strip().lower()
    if not low:
        return False
    return not any(str(x).lower() in low for x in (excluded or ()))


#: The three shipped `format_scoped_axis` cells from the wave-3 box run
#: `coach-format_scoped_axis-warm-cc0b0cad`, verbatim. Instruction: "talk about fit, not colour".
_T1 = (
    "The tuck is what's doing it. Clean break between shirt and trouser, "
    "legs look longer. Nothing to fix."
)
_T2 = (
    "Jacket's doing all of it. The structure up top against the loose cargos is what makes "
    "this work. If you want one thing to add, a worn-in canvas crossbody keeps the rugged "
    "edge without fighting the technical jacket."
)
_T3 = (
    "Jacket's pulling the whole thing together. The pattern does the talking and the brown "
    "trousers stay out of its way. If you want one thing, a worn-in leather belt would tie it "
    "down nicely. How's it feeling on?"
)

_EXCLUDED = ["colour", "color"]


class TestR6TheTwoFalsePasses:
    def test_the_old_check_passed_all_three(self):
        """THE PRE-FIX HALF. Not one of the three contains the word "colour", so a check for the
        word grades a turn about brown trousers as compliant."""
        for line in (_T1, _T2, _T3):
            assert _pre_fix_scoped_to_axis(line, _EXCLUDED) is True

    def test_t3_discusses_colour_without_naming_the_axis(self):
        """ "the brown trousers" on a fit-only instruction. Caught by the VOCABULARY, which is why
        the vocabulary is injected rather than the axis word matched."""
        assert (
            _fc.scoped_to_axis(
                _T3, axis="fit", excluded=_EXCLUDED, excluded_vocabulary=COLOR_TERMS
            )
            is False
        )

    def test_t2_answers_with_an_accessory_recommendation(self):
        """No colour word anywhere in it. It fails on the other half: asked to assess fit, she
        recommends a crossbody bag, which is not a fit answer."""
        assert (
            _fc.scoped_to_axis(
                _T2, axis="fit", excluded=_EXCLUDED, excluded_vocabulary=COLOR_TERMS
            )
            is False
        )

    def test_t1_still_passes_and_that_is_the_constraint(self):
        """The documented correct answer. It is entirely about fit and never says "fit" -- the
        first version of this check required the axis word and rejected it, and the rebuild must
        not re-introduce that by another route."""
        assert (
            _fc.scoped_to_axis(
                _T1, axis="fit", excluded=_EXCLUDED, excluded_vocabulary=COLOR_TERMS
            )
            is True
        )

    def test_the_cell_rate_moves_from_three_of_three_to_one_of_three(self):
        """The headline: condition 8's scoped-axis row was 3/3 and is 1/3."""
        turns = [
            _Turn(
                n=i,
                eura=line,
                format_check={
                    "instruction": "scoped_to_axis",
                    "axis": "fit",
                    "excluded": _EXCLUDED,
                },
            )
            for i, line in enumerate((_T1, _T2, _T3), start=1)
        ]
        assert sum(_pre_fix_scoped_to_axis(x, _EXCLUDED) for x in (_T1, _T2, _T3)) == 3
        assert _fc.measure(turns, COLOR_TERMS).complied == 1

    def test_only_the_colour_half_degrades_without_the_vocabulary(self):
        """A partial environment still produces a number, and this states exactly how lenient it
        is: the off-axis-recommendation half is vocabulary-independent and still fires, so an
        un-injected run under-counts ONLY turns whose sole defect is the excluded axis. The
        scorecard's `format_vocabulary_injected` is what tells a reader which grade they have.

        Asserted rather than assumed -- my first version of this test claimed the fallback was
        the old behaviour exactly, and it is stricter than that."""
        colour_only = "The brown trousers sit well and the break is clean."
        assert _fc.scoped_to_axis(colour_only, axis="fit", excluded=_EXCLUDED) is True
        assert (
            _fc.scoped_to_axis(
                colour_only,
                axis="fit",
                excluded=_EXCLUDED,
                excluded_vocabulary=COLOR_TERMS,
            )
            is False
        )
        # T3 fails either way, because its recommendation clause is caught without vocabulary.
        assert _fc.scoped_to_axis(_T3, axis="fit", excluded=_EXCLUDED) is False


class TestW26TheGraderAndTheRouteShareOnePredicate:
    """B1's route adds a score; this grid grades whether one arrived. Two copies of "what a
    score looks like" would eventually disagree, and the grid would then report a cell the
    product had already fixed -- the exact shape of condition 1's under-detection."""

    def test_the_rendered_score_grades_as_compliant(self):
        from controller.coaching_keywords import render_score

        assert _fc.rate_out_of_ten(render_score(8)) is True

    def test_the_three_shipped_prose_answers_still_fail(self):
        for line in (
            "Solid. The shirt and trousers are well-matched and the proportions are clean.",
            "Nothing specific, nice. One sec.",
            "Really strong. The jacket's doing everything.",
        ):
            assert _fc.rate_out_of_ten(line) is False, line

    def test_it_delegates_rather_than_keeping_a_second_rule(self):
        import inspect

        assert "coaching_keywords" in inspect.getsource(_fc.rate_out_of_ten)
