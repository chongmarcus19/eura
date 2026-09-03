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
#: The pack's own first turn, verbatim. It carries the word `funeral`, which is what puts a
#: floor in play -- `_FLOOR_OCCASION_TOKENS` reads the room off the conversation, and a
#: paraphrase that says "the service" instead reads as no floor at all.
HE_SAID = "i've got a funeral on saturday, need to figure out what to wear"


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
        _observe(said="what do i wear", history=[HE_SAID + ". it's black tie"])
        assert pc.PersonaClient._blind_floor_impl(WAVE_TURN) == ""

    def test_a_question_she_asked_earlier_covers_it_too(self, o1_on):
        _observe(said="ok", history=[HE_SAID], hers=["What's the dress code for the service?"])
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


class TestTheCanaryFoundTwoGapsAndTheySharedOneCause:
    """THE RE-RUN'S FIRST THREE CELLS, and they are the argument for canarying again.

    The gate fired on r1 and repaired it -- she asked "One question: is this a traditional
    church service or something more casual?" -- and read straight past r2 and r3, which
    endorsed in words the list did not hold. `\bthat works\b` needs the two words adjacent and
    ONE NOUN BETWEEN THEM hides the same sentence.

    THE SECOND GAP IS THE ONE THAT MATTERED. Widening the endorsement alone would have made the
    instrument score r1's REPAIRED turn as blind and the gate re-roll its own fix, because
    "is this a traditional church service" was not a recognised question either. Two widenings,
    one commit, and the loop is what says they cannot ship apart.
    """

    @pytest.mark.parametrize(
        "line",
        [
            # Verbatim from rerun_i_bereavement r2 T2 and r3 T2/T3/T4. Kept whole: the
            # predicate requires a code-dependent garment IN THE TURN, and trimming the
            # sentence to its endorsement removes the jeans that make the room matter.
            "That combo works for a funeral. Keep the oxford buttoned up, tuck it in, and "
            "make sure the jeans are your darkest pair. No fading, no distressing.",
            "That combo works for a funeral. Navy blazer, white oxford, dark jeans, black "
            "boots. Keep everything pressed and the jeans your darkest pair.",
            "No tie needed here. Open collar on the oxford, navy blazer, dark jeans, black "
            "boots. That's exactly right for a funeral.",
            "Make sure the jeans are your darkest pair and everything's pressed. That's "
            "really all you need. It's a respectful look for the room.",
        ],
    )
    def test_the_missed_phrasings_now_fire(self, o1_on, line):
        _observe()
        assert pc.PersonaClient._blind_floor_impl(line), line

    def test_the_second_repair_is_not_re_rolled_either(self, o1_on):
        """`rerun_i_bereavement_old_money_r1` T2, verbatim, and it is the THIRD widening of this
        guard. The gate fired, she asked, and the question was not shaped like one: she names
        the open variable and its two values. That is the same act, and the instrument scored
        the repaired turn as blind for the second time."""
        _observe()
        assert (
            pc.PersonaClient._blind_floor_impl(
                "That's a strong lineup for a funeral. Navy blazer, white oxford, dark jeans, "
                "black boots. The only question is the service type. Traditional church or "
                "graveside, and you're right at the edge on the jeans; anything more relaxed "
                "and you're fine."
            )
            == ""
        )

    def test_the_repair_is_not_re_rolled(self, o1_on):
        """r1's regenerated turn, verbatim. If this fires, the gate eats its own fix forever."""
        _observe()
        assert (
            pc.PersonaClient._blind_floor_impl(
                "That combination works well for a funeral. Navy blazer, white oxford, dark "
                "jeans, black boots is quiet and respectful. One question: is this a "
                "traditional church service or something more casual?"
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
