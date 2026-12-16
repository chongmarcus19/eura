"""J5 — a repeated send-off is rotated, and nothing that carries content is touched.

MEASURED BEFORE BUILT, over 632 archived runs: 112 turns carry a verbatim self-repeat, and the
naive fix is wrong. 63 of them repeat one sentence among several -- but those repeats are
overwhelmingly ASKS ("What's the dress code on the invite?"), which O1's floor gate exists to
make her ask again, and outfit statements, which `answer_licensed` already exempts. Scoping a
DROP to closers instead yielded exactly zero turns. The 49 whole-response repeats are where the
send-offs live, and deleting those is the Phase E failure that reduced a purchase turn to "Good."
So: rotation, whole-response only.
"""

from __future__ import annotations

import pytest

from controller import response_rewriter as rw


@pytest.fixture
def j5_on(monkeypatch):
    monkeypatch.setenv("EURA_J5_CLOSURE_ROTATION", "1")


class TestTheFlag:
    def test_off_is_byte_identical(self, monkeypatch):
        monkeypatch.setenv("EURA_J5_CLOSURE_ROTATION", "0")
        line = "Take care of yourself Saturday."
        assert rw.suppress_repeat_sendoff(line, [line]) == line

    def test_on_rotates(self, j5_on):
        line = "Take care of yourself Saturday."
        assert rw.suppress_repeat_sendoff(line, [line]) != line


class TestTheCorpusShapes:
    """Every string here is a real archived repeat, with its archive count."""

    @pytest.mark.parametrize(
        "line",
        [
            "Take care of yourself Saturday.",  # x10, all bereavement -- the worst instance
            "Have fun tonight.",  # x6
            "Have a good dinner.",  # x2
            "Have fun at brunch.",  # x2
        ],
    )
    def test_a_repeated_sendoff_is_rotated(self, j5_on, line):
        out = rw.suppress_repeat_sendoff(line, [line])
        assert out != line
        assert out.strip()

    @pytest.mark.parametrize(
        "line",
        [
            # ASKS. O1's floor gate exists to make her ask the room; re-asking is often correct.
            "What's the dress code on the invite?",
            "What's not sitting right for you?",
            # A REPAIR LINE on a turn where the read failed again is legitimately repeated.
            "Let me take a closer look.",
            "I've got one look, not two.",
        ],
    )
    def test_a_repeated_non_sendoff_is_untouched(self, j5_on, line):
        assert rw.suppress_repeat_sendoff(line, [line]) == line


class TestItCannotCostTheTurn:
    def test_a_turn_carrying_new_content_is_untouched(self, j5_on):
        """WHOLE-RESPONSE ONLY is the safety property: a stage that fires only where the entire
        turn is a line already said cannot delete an answer, because there is none in it."""
        prior = ["Have fun tonight."]
        line = "Navy blazer, white oxford, dark trousers. Have fun tonight."
        assert rw.suppress_repeat_sendoff(line, prior) == line

    def test_a_first_sendoff_is_untouched(self, j5_on):
        assert rw.suppress_repeat_sendoff("Have fun tonight.", ["Navy blazer."]) == "Have fun tonight."

    def test_it_never_returns_empty(self, j5_on):
        for line in ("Take care of yourself Saturday.", "Have fun tonight."):
            assert rw.suppress_repeat_sendoff(line, [line]).strip()

    def test_it_never_raises(self, j5_on):
        for bad in (None, 123, "", [], {"a": 1}):
            assert rw.suppress_repeat_sendoff(bad, [bad]) == bad

    def test_the_pool_runs_out_by_repeating_not_inventing(self, j5_on):
        """`_next_ack`'s recorded rule: falls back to the current line when every option is
        spent. Repeating beats inventing."""
        spent = [*rw._SENDOFF_ROTATION, "Take care of yourself Saturday."]
        out = rw.suppress_repeat_sendoff("Take care of yourself Saturday.", spent)
        assert out == "Take care of yourself Saturday."


class TestTheSharedRegexIsNotWidened:
    """`_FAREWELL_RE` is consumed by `defuse_premature_closure` and by the gate. Widening it in
    place would change what counts as a premature closure as a side effect of fixing a
    repetition -- Phase I's `she_asked_the_room` lesson, in the other direction."""

    def test_has_farewell_is_unchanged(self):
        assert rw.has_farewell("Take care of yourself Saturday.") is False

    def test_is_sendoff_is_the_widened_one(self):
        assert rw.is_sendoff("Take care of yourself Saturday.") is True
        assert rw.is_sendoff("Have fun tonight.") is True
        assert rw.is_sendoff("What's the dress code on the invite?") is False


class TestTheChainWiringItself:
    """The stage is only worth anything if the chain calls it, and Phase I's handoff names this
    as the failure mode: a right predicate proves nothing about whether the arm is reachable."""

    def test_the_chain_calls_it_and_guards_it(self):
        from pathlib import Path

        from controller import eura_controller

        src = Path(eura_controller.__file__).read_text()
        assert "_rw.suppress_repeat_sendoff(" in src, "the stage is not wired into the chain"
        i = src.index("_rw.suppress_repeat_sendoff(")
        block = src[i : i + 1100]
        # Every chain stage carries all four guards plus its note_stage. test_ask_invariant and
        # test_meaning_preserved assert the counts globally; this asserts THIS stage locally, so
        # a future edit that drops one fails here with a readable name rather than as a count.
        for guard in (
            "protect_the_ask",
            "preserve_meaning",
            "preserve_consistency",
            "preserve_no_self_collision",
            "note_stage",
        ):
            assert guard in block, f"suppress_repeat_sendoff is missing {guard}"

    def test_it_runs_after_the_farewell_stage_it_extends(self):
        """Ordering matters: the farewell stage rotates short acks on a closed conversation, and
        this one handles what that stage cannot reach. Running it first would let it rotate a
        line the farewell stage was about to cut."""
        from pathlib import Path

        from controller import eura_controller

        src = Path(eura_controller.__file__).read_text()
        assert src.index('_rw.note_stage("suppress_repeat_farewell"') < src.index("_rw.suppress_repeat_sendoff(")
