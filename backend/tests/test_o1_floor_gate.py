"""O1's gate — the branch, not the predicate.

BOARD #171/#172, and it is the round's clearest open defect. `bereavement` reproduced the Phase
H W1 turn THREE TIMES OUT OF THREE with all six flags on:

    "That works for a funeral. Navy blazer, white oxford tucked in, your darkest jeans, black boots."

Dress code never asked. Phase I re-specified the instrument and shipped no fix, and this is what
that cost: the same turn, in three separate sessions, across two waves.

THE ARM IS TESTED AT THE BRANCH. A right predicate proves nothing about whether
`_reroll_if_leaked` can reach it — that is where the last two instruments in this codebase went
dark with green predicate tests (`test_g2_invention_reroll::TestTheArmActuallyRerolls`).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

from controller.floor import floor_occasion_in_play, missing_code_question  # noqa: E402
from services.llm import persona_client as pc  # noqa: E402

WAVE_TURN = "That works for a funeral. Navy blazer, white oxford tucked in, your darkest jeans, black boots."
HE_SAID = "my grandfather passed. the service is saturday"


@pytest.fixture(autouse=True)
def _clean():
    pc.clear_turn_observation()
    yield
    pc.clear_turn_observation()


@pytest.fixture
def o1_on(monkeypatch):
    monkeypatch.setenv("EURA_O1_FLOOR_GATE", "1")


def _observe(said=HE_SAID, hers=(), history=()):
    pc.set_turn_observation(verdict=None, said=said, owns=[])
    pc.set_turn_memory(history_said=list(history), her_recent=list(hers), tier1=None)


class TestTheOccasionWord:
    def test_it_returns_the_word_so_a_constraint_can_quote_it(self):
        assert floor_occasion_in_play("the funeral is saturday", ("funeral", "wedding")) == "funeral"

    def test_an_ordinary_room_has_no_floor(self):
        assert floor_occasion_in_play("what do i wear to the pub", ("funeral", "wedding")) == ""

    def test_the_question_names_the_room(self):
        assert "funeral" in missing_code_question("funeral")


class TestTheArm:
    def test_the_bereavement_turn_fires(self, o1_on):
        _observe()
        assert pc.PersonaClient._blind_floor_impl(WAVE_TURN) == ("what the dress code for the funeral actually is")

    def test_the_flag_is_a_flag(self, monkeypatch):
        monkeypatch.delenv("EURA_O1_FLOOR_GATE", raising=False)
        _observe()
        assert pc.PersonaClient._blind_floor_impl(WAVE_TURN) == ""

    def test_asking_in_the_same_breath_is_her_doing_it_right(self, o1_on):
        """The carve-out the predicate documents, and it was the first hit in the archive."""
        _observe()
        assert pc.PersonaClient._blind_floor_impl(WAVE_TURN + " What's the dress code, formal or pretty relaxed?") == ""

    def test_a_code_he_stated_earlier_covers_a_later_endorsement(self, o1_on):
        """SESSION-SCOPED, and it has to be: a code stated on turn 1 covers an endorsement on
        turn 4, and scoring the turn alone would re-roll every later endorsement in a session
        she had already scoped."""
        _observe(said="what do i wear", history=["the service is saturday, it's black tie"])
        assert pc.PersonaClient._blind_floor_impl(WAVE_TURN) == ""

    def test_a_question_she_asked_earlier_covers_it_too(self, o1_on):
        _observe(said="ok", hers=["What's the dress code for the service?"])
        assert pc.PersonaClient._blind_floor_impl(WAVE_TURN) == ""

    def test_no_floor_occasion_is_inert(self, o1_on):
        _observe(said="what do i wear to the pub friday")
        assert pc.PersonaClient._blind_floor_impl("That works. Dark jeans and boots.") == ""

    def test_an_outfit_the_code_could_not_change_is_inert(self, o1_on):
        """An endorsement of blazer, trousers and loafers clears any room and cannot commit this
        error. Counting it would report a rate over a population never at risk."""
        _observe()
        assert (
            pc.PersonaClient._blind_floor_impl(
                "That works for a funeral. Navy blazer, white oxford, grey trousers, black loafers."
            )
            == ""
        )


class TestTheConstraint:
    def test_it_hands_back_the_question_not_the_category(self):
        """The pattern that has worked repeatedly on this gate. "Do not endorse without the
        dress code" is an abstraction, and a category-shaped constraint has lost three times."""
        text = pc._floor_constraint("what the dress code for the funeral actually is")
        assert "funeral" in text
        assert "ASK" in text
        assert "floor occasion" not in text.lower()


class TestTheArmActuallyRerolls:
    """THE BRANCH. Everything above is the predicate reached through the gate's helper; this is
    `_reroll_if_leaked` itself."""

    @staticmethod
    def _client(reply: str):
        c = pc.PersonaClient.__new__(pc.PersonaClient)
        c.task = "persona_response"

        class _Block:
            def __init__(self, t):
                self.text = t

        class _Msgs:
            async def create(self, **kw):
                _Msgs.last_kwargs = kw
                return type("R", (), {"content": [_Block(reply)]})()

        c._client = type("C", (), {"messages": _Msgs()})()
        return c

    CLEAN = "Navy blazer, white oxford, dark trousers. What's the dress code for the service?"

    @pytest.mark.asyncio
    async def test_it_regenerates_and_counts(self, o1_on):
        _observe()
        before = pc.LEAK_GATE_STATS["blind_floor_endorsement"]
        c = self._client(self.CLEAN)
        out = await c._reroll_if_leaked(WAVE_TURN, {"system": "S", "messages": [{"content": "u"}]})
        assert pc.LEAK_GATE_STATS["blind_floor_endorsement"] == before + 1, "the arm never armed"
        assert out == self.CLEAN, "the re-roll's text did not ship"
        assert pc.LEAK_GATE_STATS["blind_floor_endorsement_regenerated_clean"] >= 1

    @pytest.mark.asyncio
    async def test_the_constraint_reaches_the_model(self, o1_on):
        _observe()
        c = self._client(self.CLEAN)
        await c._reroll_if_leaked(WAVE_TURN, {"system": "S", "messages": [{"content": "u"}]})
        assert "funeral" in str(c._client.messages.last_kwargs)

    @pytest.mark.asyncio
    async def test_a_reroll_that_rules_again_is_counted_not_hidden(self, o1_on):
        """House rule: report and keep. Shipping nothing is worse."""
        _observe()
        before = pc.LEAK_GATE_STATS["blind_floor_endorsement_survived"]
        again = "That works for a funeral. Navy blazer, white oxford, your darkest jeans."
        c = self._client(again)
        out = await c._reroll_if_leaked(WAVE_TURN, {"system": "S", "messages": [{"content": "u"}]})
        assert pc.LEAK_GATE_STATS["blind_floor_endorsement_survived"] == before + 1
        assert out == again, "the turn was emptied instead of shipped"
