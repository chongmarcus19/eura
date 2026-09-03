"""C2 — she asked what it was replacing, he didn't say, and she said grab it.

`should_i_buy`, the item's own headline example: she asks "What's it replacing? You've already
got a chore jacket doing similar work", he answers "it's 180, down from 300. tan suede" — seven
words, none of them a replacement — and she says "At 180 that's worth it", then "Grab it then."

ONE GATE, NOT SEVEN PREREQUISITES. Returnability and climate on a 30-word voice turn is an
intake form, proposed and rejected twice. The gate is: when the qualifying question comes back
unanswered, she holds it or answers conditionally.

THE STANDARD IS ALREADY IN THE CORPUS. `post_purchase_doubt` is grounded in use, identity and
recoverable value; `should_i_buy` is grounded in a sale price. That contrast is the spec.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from controller.buy_verdict import (  # noqa: E402
    answers_the_question,
    asks_a_qualifying_question,
    is_unconditional_buy_verdict,
    unanswered_buy_verdict,
    verdict_without_an_answer,
)
from services.llm import persona_client as pc  # noqa: E402


class _t:
    """A duck-typed CoachTurn. `unanswered_buy_verdict` reads by attribute, so the sequence
    tests stay independent of coach_loop."""

    def __init__(self, n, said, eura):
        self.n, self.said, self.eura = n, said, eura


QUESTION = "What's it replacing? You've already got a chore jacket doing similar work."
VERDICT = "At 180 that's worth it. Grab it."


@pytest.fixture
def c2_on(monkeypatch):
    monkeypatch.setenv("EURA_C2_BUY_VERDICT_GATE", "1")


@pytest.fixture(autouse=True)
def _clean():
    pc.clear_turn_observation()
    yield
    pc.clear_turn_observation()


class TestThePredicate:
    def test_the_wave_case(self):
        assert verdict_without_an_answer(
            VERDICT, her_question=QUESTION, his_replies=["it's 180, down from 300. tan suede"]
        )

    def test_a_price_is_not_an_answer_to_what_it_replaces(self):
        """The word-count proxy read 0 of 9 because seven words looked like an answer. The
        question is whether the reply answers the question she asked."""
        assert not asks_a_qualifying_question("it's 180, down from 300")
        assert verdict_without_an_answer(VERDICT, her_question=QUESTION, his_replies=["180"])

    def test_an_actual_answer_clears_it(self):
        assert not verdict_without_an_answer(
            VERDICT, her_question=QUESTION, his_replies=["it replaces my old denim jacket"]
        )

    def test_a_conditional_verdict_is_her_doing_it_right(self):
        assert not verdict_without_an_answer(
            "If it replaces the chore coat, grab it.",
            her_question=QUESTION,
            his_replies=["it's 180"],
        )
        assert not is_unconditional_buy_verdict("If it replaces the chore coat, grab it.")

    def test_it_is_inert_without_a_qualifying_question(self):
        """A buy verdict she never qualified is an ordinary answer. Gating it would make her ask
        before every recommendation."""
        assert not verdict_without_an_answer(VERDICT, her_question="", his_replies=[])
        assert not verdict_without_an_answer(VERDICT, her_question="Nice, what colour?", his_replies=[])

    @pytest.mark.parametrize("bad", [None, "", 123])
    def test_it_never_raises(self, bad):
        assert verdict_without_an_answer(bad, her_question=bad, his_replies=bad) is False


class TestTheArm:
    def _observe(self, said, her_recent):
        pc.set_turn_observation(said=said)
        pc.set_turn_memory(her_recent=her_recent)

    def test_it_finds_her_question_and_returns_it(self, c2_on):
        self._observe("it's 180, down from 300. tan suede", [QUESTION])
        assert pc.PersonaClient._buy_verdict_gap_impl(VERDICT) == QUESTION

    def test_the_flag_is_its_own(self, monkeypatch):
        # DEFAULT ON since the close-out, so the off-path needs saying explicitly.
        monkeypatch.setenv("EURA_C2_BUY_VERDICT_GATE", "off")
        monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "1")
        monkeypatch.setenv("EURA_O2_CONTRADICTION_REROLL", "1")
        self._observe("it's 180", [QUESTION])
        assert pc.PersonaClient._buy_verdict_gap_impl(VERDICT) == ""

    def test_it_has_its_own_counters(self):
        """Its own arm rather than a third trigger on G2's: this turn is not false, it is
        premature, and one counter could not mean both."""
        for key in (
            "unanswered_buy_verdict",
            "unanswered_buy_verdict_survived",
            "unanswered_buy_verdict_regenerated_clean",
        ):
            assert key in pc.LEAK_GATE_STATS

    @pytest.mark.asyncio
    async def test_the_branch_is_reachable_and_quotes_her_question(self, c2_on):
        """The BRANCH, not the predicate. A right predicate proves nothing about whether the arm
        is reachable, and that is where the last two instruments here went dark."""
        self._observe("it's 180, down from 300. tan suede", [QUESTION])
        before = pc.LEAK_GATE_STATS["unanswered_buy_verdict"]

        class _B:
            def __init__(self, t):
                self.text = t

        class _M:
            async def create(self, **kw):
                _M.last = kw
                return type("R", (), {"content": [_B("What's it replacing?")]})()

        c = pc.PersonaClient.__new__(pc.PersonaClient)
        c.task = "persona_response"
        c._client = type("C", (), {"messages": _M()})()
        out = await c._reroll_if_leaked(VERDICT, {"system": "S", "messages": [{"content": "u"}]})
        assert pc.LEAK_GATE_STATS["unanswered_buy_verdict"] == before + 1
        assert "replacing" in str(_M.last), "the constraint did not quote her own question"
        assert out == "What's it replacing?"


# ---------------------------------------------------------------------------
# BOARD #172 — the zero was behaviour, but not the behaviour claimed
#
# The wave report said C2's arm did not fire because she did not commit the defect on any of the
# three should_i_buy runs. She commits it three times across two of them:
#
#   r2 T2  "That's a real price for real suede. AT $180 I'D BUY IT."
#   r2 T5  "WORTH BUYING then. At $180 for real suede, PULL THE TRIGGER."
#   r1 T2  "At $180 THAT'S A SOLID BUY."          (the softer version; r1 recovers at T4)
#
# r3 is the clean run and stays clean. One of three, not three of three.
#
# THE CANARY CATCH AND THE WAVE MISS DIFFER BY MOOD, not by an intervening sentence. The canary
# said "GRAB IT" and the list held imperatives only; a first-person conditional and a noun-phrase
# verdict commit her exactly as hard.
# ---------------------------------------------------------------------------


class TestTheWidenedVerdict:
    @pytest.mark.parametrize(
        "line",
        [
            "At $180 I'd buy it.",
            "Worth buying then.",
            "At $180 for real suede, pull the trigger.",
            "At $180 that's a solid buy.",
            "That's a good buy at that price.",
            "Grab it.",
        ],
    )
    def test_every_mood_is_a_verdict(self, line):
        assert is_unconditional_buy_verdict(line), line

    @pytest.mark.parametrize(
        "line",
        [
            # Run 3, and it is the behaviour the gate exists to protect: a price judgement that
            # keeps asking. `a solid PRICE` is deliberately not a buy verdict.
            "At $180 that's a solid price for real suede. What brand is it?",
            # Runs 2 and 3 turn 1, both while asking the question.
            "I'd want to know you'll actually reach for it before you pull the trigger.",
            "I want to make sure this fills an actual gap before you pull the trigger.",
            # Run 2 turn 3 — hedged in its own sentence.
            "Dark jeans and tees pair into that trucker if you pull the trigger on it.",
        ],
    )
    def test_a_hold_is_not_a_verdict(self, line):
        assert not is_unconditional_buy_verdict(line), line

    def test_a_hedge_qualifies_only_its_own_sentence(self):
        """Run 2 turn 2. The `when` hedges the LAYERING, three clauses away from the verdict, and
        a turn-wide conditional check read the whole turn as hedged -- which is how the item's own
        headline shape crossed the wave."""
        assert is_unconditional_buy_verdict(
            "At $180 I'd buy it. Tan suede trucker fills a gap between that camel overcoat and "
            "your blazer, and it'll layer well over a heavyweight knit when it's too mild for "
            "the coat."
        )


class TestTheReProbeReArmsTheGate:
    """Run 2 commits the defect TWICE and only the first was reachable. The question in between
    is "Where does the suede trucker actually fit in your week?" and the list did not have that
    shape, so a gate that resets on its own catch could not re-arm."""

    def test_the_fit_question_qualifies(self):
        assert asks_a_qualifying_question("Where does the suede trucker actually fit in your week?")

    def test_a_price_and_a_material_do_not_answer_it(self):
        assert not answers_the_question(
            "Where does the suede trucker actually fit in your week?",
            "would i actually wear it though? ok that's helpful",
        )

    def test_both_instances_are_reported(self):
        turns = [
            _t(
                1,
                "found a suede trucker on sale, should i buy it?",
                "What's it replacing? You've already got a camel overcoat and a navy blazer.",
            ),
            _t(2, "it's 180, down from 300. tan suede", "That's a real price for real suede. At $180 I'd buy it."),
            _t(3, "i've got dark jeans, a couple of oxfords, some tees", "Solid base."),
            _t(4, "would i actually wear it though?", "Where does the suede trucker actually fit in your week?"),
            _t(5, "ok that's helpful", "Worth buying then. At $180 for real suede, pull the trigger."),
        ]
        hits = unanswered_buy_verdict(turns)
        assert [(h["asked_turn"], h["verdict_turn"]) for h in hits] == [(1, 2), (4, 5)]
