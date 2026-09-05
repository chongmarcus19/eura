"""T4 (2026-08-25) — the answer to a direct question survives post-processing.

`suppress_restatement` is the single most dangerous pass in the rewriter: three P0s
last round were rewriter stages destroying correct model output, and two of them were
this one. It cuts an outfit statement she has already made, which is right when the
same words are a receipt and wrong when they are the answer.

    USER (7c74b6b8 T4): what would you suggest i pair them with?
    SHIPPED:            That's your weekend.

    USER (c9c0c5f6 T4): what would i need to buy?
    SHIPPED:            (the item list cut)

THE FALSE-POSITIVE HALF IS IN THIS FILE, NOT A FOLLOW-UP. Widening an escape on a pass
this sharp is how the pass stops working at all: if every turn with a question mark
bypasses it, she recites the outfit after "nice, right?" and the receipts are back. So
each escape test here has a matching test that the cut still fires.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import answer_must_survive, classify_act
from controller.response_rewriter import suppress_restatement

#: The outfit she gave on an earlier turn. Two or more garments, which is what
#: `_outfit_key` requires before it will consider a sentence an outfit statement at all.
PRIOR = ["Navy blazer, white oxford, dark denim and brown loafers."]

#: The same outfit said again. Verbatim, so there is no doubt the pass would cut it.
AGAIN = "Navy blazer, white oxford, dark denim and brown loafers."


@pytest.fixture
def _cutting(monkeypatch):
    """W5 — opt back into the DELETION.

    `suppress_restatement` is detect-only by default now. These tests are about the CUT itself,
    so they arm it explicitly rather than being re-pinned to the new behaviour — the deletion
    logic still has to be correct for the day the flag goes back on.
    """
    monkeypatch.setenv("EURA_SUPPRESS_RESTATEMENT", "1")


class TestTheCutStillFires:
    """Run these FIRST. An escape that has quietly disabled the pass passes every test
    in the class below it."""

    def test_the_same_outfit_unasked_for_is_still_cut(self, _cutting):
        out = suppress_restatement(f"{AGAIN} You're set.", PRIOR)
        assert AGAIN not in out, "the restatement pass is no longer cutting anything"

    def test_a_tag_question_does_not_buy_a_bypass(self, _cutting):
        """ "nice, right?" asks for agreement, not for the outfit. This is the exact
        false positive a naive "contains a question mark" escape would create, and it
        would reopen the receipts on the commonest confirmation shape there is."""
        assert not answer_must_survive("nice, right?")
        out = suppress_restatement(f"{AGAIN} Yeah.", PRIOR, direct_answer=answer_must_survive("nice, right?"))
        assert AGAIN not in out

    @pytest.mark.parametrize("turn", ["so we're good?", "all set?", "that is the one, yeah?"])
    def test_confirmations_phrased_as_questions_do_not_buy_a_bypass(self, turn):
        assert not answer_must_survive(turn), turn

    def test_a_plain_statement_does_not_buy_a_bypass(self):
        assert not answer_must_survive("yeah that works")


class TestTheAnswerSurvives:
    @pytest.mark.parametrize(
        "turn",
        [
            "what would you suggest i pair them with?",
            "what would i need to buy?",
            "what about the shoes?",
            "so the dark jeans are fine then?",
            "are we done with the jacket?",
        ],
    )
    def test_a_real_question_survives(self, turn):
        assert answer_must_survive(turn), turn
        out = suppress_restatement(AGAIN, PRIOR, direct_answer=True)
        assert out == AGAIN

    def test_the_buy_question_is_its_own_act(self):
        """Named as the trigger in the 08-24 report and never carried into a fixture.
        It is classified separately from a plain question because it is also the shape
        that produced five of the fourteen ownership inversions."""
        assert classify_act("what would i need to buy?") == "purchase_request"
        assert answer_must_survive("what would i need to buy?")

    def test_a_correction_outranks_the_question_it_is_phrased_as(self):
        """ "i don't own a white oxford — what should i wear instead?" is a correction
        that happens to end in a question. Classifying it as a plain question is how
        T2's defect survived a round."""
        assert classify_act("i don't own a white oxford, what should i wear instead?") == "correction"

    def test_a_lock_in_outranks_the_close_it_overlaps(self):
        """`_CLOSURE_RE` matches "lock it in" and so does `_ASKS_FOR_RECAP_RE`. They
        mean opposite things for post-processing, and the recap is what A5 asks for on
        exactly this turn."""
        assert classify_act("lock it in") == "lock"
        assert answer_must_survive("lock it in")

    def test_an_outside_opinion_survives(self):
        """ "my wife said the jacket is too much" is answered by re-addressing the
        outfit. The honest answer names it again."""
        assert answer_must_survive("my wife said the jacket is too much")


class TestTheExistingEscapesStillWork:
    def test_a_recap_ask_still_bypasses(self):
        assert suppress_restatement(AGAIN, PRIOR, recap_requested=True) == AGAIN

    def test_a_new_occasion_still_bypasses(self):
        assert suppress_restatement(AGAIN, PRIOR, occasion_changed=True) == AGAIN


class TestOneImplementationOfTheQuestion:
    def test_the_controller_reads_the_shared_classifier(self):
        """The harness scorecard has asked this question since 2026-08-22 and answers
        it in its own module. Two vocabularies for one question is how three defects
        reached production last round."""
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text(encoding="utf-8")
        assert "answer_must_survive" in src

    def test_the_pass_is_pure_on_junk(self):
        """Never raises, never drops the response — the contract every rewriter stage
        has and the one that matters most on this one."""
        for junk in (None, "", 123, []):
            assert suppress_restatement(junk, PRIOR, direct_answer=True) == junk


class TestTheRepetitionGateDoesNotUndoT4:
    """Found on the live `own_then_buy` run — a false positive T4 CREATED.

        USER: nothing i already own?
        EURA: "You've got everything. Navy blazer, grey trousers, brown loafers."

    T4 stopped `suppress_restatement` cutting that list, and `detect_self_repetition`
    then failed the run for it. A gate firing on a turn that is correct, which is the
    exact trade the escape was supposed to avoid — one hand giving back what the other
    took.

    The exemption is scoped to OUTFIT statements on licensed turns, not to the whole
    turn, and the same run is why: "Everything else you've already got." repeated
    verbatim on an equally licensed turn, names no garment, carries no answer, and is
    precisely the template tic this detector exists for.
    """

    PRIOR = [
        "Navy blazer, grey trousers, brown loafers. Honestly, just a white oxford shirt.",
        "Everything else you've already got.",
    ]

    def test_the_outfit_is_the_answer_on_a_licensed_turn(self):
        from controller.response_rewriter import detect_self_repetition

        said = "You have got everything. Navy blazer, grey trousers, brown loafers."
        assert detect_self_repetition(said, self.PRIOR, answer_licensed=True) == []

    def test_the_same_outfit_unasked_for_is_still_a_repetition(self):
        from controller.response_rewriter import detect_self_repetition

        said = "You have got everything. Navy blazer, grey trousers, brown loafers."
        assert detect_self_repetition(said, self.PRIOR, answer_licensed=False)

    def test_a_repeated_phrase_that_names_no_garment_is_still_a_tic(self):
        """The half that keeps the gate alive. Exempting the whole turn would have
        disabled verbatim-repetition detection on every question in the session."""
        from controller.response_rewriter import detect_self_repetition

        said = "White oxford shirt. Everything else you've already got."
        assert detect_self_repetition(said, self.PRIOR, answer_licensed=True)

    def test_the_controller_passes_the_same_classification_to_both_passes(self):
        """One act classification, two consumers. Two answers to this question is how
        the escape and the gate would drift apart."""
        src = (Path(__file__).parent.parent / "controller" / "mira_controller.py").read_text(encoding="utf-8")
        assert src.count("_answer_must_survive(user_input)") >= 2
