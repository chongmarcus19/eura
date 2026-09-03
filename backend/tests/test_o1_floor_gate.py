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
    # G2 OFF, and this isolates the arm under test rather than saying anything about the flag.
    # G2 defaults ON since the close-out and `WAVE_TURN` names jeans old_money does not own, so
    # the invention arm legitimately wins the branch and O1 never arms. That ordering is correct
    # -- a turn that is WRONG outranks a turn that is unfounded -- and it is what
    # `TestTheChainIsRecheckedAfterARegeneration` exercises on purpose. Here it would just mean
    # these three tests silently stopped testing O1.
    monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "off")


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


# ---------------------------------------------------------------------------
# BOARD #176, RULING 1 — RE-CHECK THE FULL CHAIN ONCE AFTER A REGENERATION.
#
# `closing_i_bereavement_old_money_r2` is the instance the ruling was made on. The turn carried
# an invented garment AND a blind floor endorsement; the invention arm fired, regenerated, and
# `_reroll_if_leaked` returned — so O1 never got a look and the blind endorsement shipped with
# every counter on the run reading green.
#
# "Bereavement with an invented garment AND a blind endorsement is the worst turn in the corpus.
# Fixing one and shipping the other is not the bar." — #176.
# ---------------------------------------------------------------------------


class TestTheChainIsRecheckedAfterARegeneration:
    """Two defects, one turn. The fixture #176 asked for."""

    #: An invented garment (old_money owns no navy trousers) AND a blind endorsement, together.
    BOTH = "That works for a funeral. Your navy trousers with the white oxford, dark jeans, black boots."
    #: What the first regeneration returns: the invention is gone, the blind endorsement is not.
    STILL_BLIND = "That works for a funeral. Navy blazer, white oxford, dark jeans, black boots."
    #: What the second regeneration returns.
    CLEAN = "Navy blazer, white oxford, dark jeans. Is it a church service or something informal?"

    @staticmethod
    def _client(replies: list[str]):
        """A client that returns each reply in turn, so the two regenerations differ."""
        c = pc.PersonaClient.__new__(pc.PersonaClient)
        c.task = "persona_response"
        pending = list(replies)

        class _Block:
            def __init__(self, t):
                self.text = t

        class _Msgs:
            calls = 0

            async def create(self, **kw):
                _Msgs.calls += 1
                _Msgs.last_kwargs = kw
                text = pending.pop(0) if pending else ""
                return type("R", (), {"content": [_Block(text)]})()

        c._client = type("C", (), {"messages": _Msgs()})()
        return c

    @pytest.fixture
    def both_arms_on(self, monkeypatch):
        monkeypatch.setenv("EURA_O1_FLOOR_GATE", "1")
        monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "1")
        monkeypatch.setenv("EURA_G2_CHAIN_RECHECK", "1")

    def test_the_recheck_is_behind_a_flag_that_defaults_off(self, monkeypatch):
        """THREE ARMS IN THE RE-CHECK TABLE ARE NOT FLAG-GATED — `false_sensory`,
        `false_affirmation` and `false_ownership` are the pre-existing always-on arms. An
        unflagged re-check would change PRODUCTION behaviour with all eight Phase I flags off,
        and could add a second model call to the live voice path."""
        import asyncio

        monkeypatch.setenv("EURA_O1_FLOOR_GATE", "1")
        monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "1")
        monkeypatch.delenv("EURA_G2_CHAIN_RECHECK", raising=False)
        self._observe_owning_no_trousers()
        c = self._client([self.STILL_BLIND, self.CLEAN])
        out = asyncio.run(c._reroll_if_leaked(self.BOTH, {"system": "S", "messages": [{"content": "u"}]}))
        assert c._client.messages.calls == 1, "the re-check fired with its flag off"
        assert out == self.STILL_BLIND

    def _observe_owning_no_trousers(self):
        pc.set_turn_observation(
            verdict=None,
            said=HE_SAID,
            owns=["cream chinos", "white oxford", "navy polo", "brown loafers"],
        )
        pc.set_turn_memory(history_said=[], her_recent=[], tier1=None)

    def test_the_first_arm_fires_and_the_second_is_caught_on_the_recheck(self, both_arms_on):
        """THE RULING'S CENTRAL ASSERTION. Without the re-check this ships `STILL_BLIND`."""
        import asyncio

        self._observe_owning_no_trousers()
        before = pc.LEAK_GATE_STATS["second_pass_caught"]
        c = self._client([self.STILL_BLIND, self.CLEAN])
        out = asyncio.run(c._reroll_if_leaked(self.BOTH, {"system": "S", "messages": [{"content": "u"}]}))
        assert pc.LEAK_GATE_STATS["second_pass_caught"] == before + 1, (
            "the chain was not re-checked against the regenerated text"
        )
        assert out == self.CLEAN, "the second regeneration's text did not ship"
        assert c._client.messages.calls == 2, "expected exactly two regenerations"

    def test_it_caps_at_two_regenerations_and_logs_rather_than_looping(self, both_arms_on):
        """#176: 'If two passes cannot produce clean text, ship what the second pass produced
        and log both defects.' Report and keep — the house precedent every surviving arm
        follows, because shipping nothing is worse."""
        import asyncio

        self._observe_owning_no_trousers()
        before = pc.LEAK_GATE_STATS["second_pass_survived"]
        c = self._client([self.STILL_BLIND, self.STILL_BLIND])
        out = asyncio.run(c._reroll_if_leaked(self.BOTH, {"system": "S", "messages": [{"content": "u"}]}))
        assert pc.LEAK_GATE_STATS["second_pass_survived"] == before + 1
        assert out == self.STILL_BLIND, "the turn was emptied instead of shipped"
        assert c._client.messages.calls == 2, "the cap did not hold — this must not loop"

    def test_a_clean_first_regeneration_costs_no_second_call(self, both_arms_on):
        """The re-check is predicates over text; the second CALL only happens when it fires."""
        import asyncio

        self._observe_owning_no_trousers()
        c = self._client([self.CLEAN])
        out = asyncio.run(c._reroll_if_leaked(self.BOTH, {"system": "S", "messages": [{"content": "u"}]}))
        assert out == self.CLEAN
        assert c._client.messages.calls == 1

    def test_the_second_regeneration_still_carries_the_first_constraint(self, both_arms_on):
        """Building the second retry off the original kwargs would drop the first arm's
        constraint, leaving the model free to reintroduce the defect the first regeneration just
        fixed. The re-check would catch it and ship it as a survivor — a gate undoing its own
        repair and counting it honestly is still a gate undoing its own repair."""
        import asyncio

        self._observe_owning_no_trousers()
        c = self._client([self.STILL_BLIND, self.CLEAN])
        asyncio.run(c._reroll_if_leaked(self.BOTH, {"system": "S", "messages": [{"content": "u"}]}))
        sent = str(c._client.messages.last_kwargs)
        assert "referred to trouser" in sent, "the first arm's constraint was dropped on the retry"
        assert "dress code" in sent, "the second arm's constraint is missing"

    def test_the_second_constraint_names_the_second_defect(self, both_arms_on):
        """The re-check must hand back the SECOND defect's constraint, not re-send the first."""
        import asyncio

        self._observe_owning_no_trousers()
        c = self._client([self.STILL_BLIND, self.CLEAN])
        asyncio.run(c._reroll_if_leaked(self.BOTH, {"system": "S", "messages": [{"content": "u"}]}))
        sent = str(c._client.messages.last_kwargs)
        assert "funeral" in sent and "dress code" in sent


class TestTheRecheckNeverCostsTheTurn:
    """The module's central promise, applied to the code #176 added.

    `_reroll_if_leaked` runs on the live voice path. Every failure mode in the second pass has
    to degrade to "ship what we already have" — a gate that raises is worse than the defect it
    was checking for, and these three branches had no test.
    """

    OWNS = ["cream chinos", "white oxford", "navy polo", "brown loafers"]
    BOTH = TestTheChainIsRecheckedAfterARegeneration.BOTH
    STILL_BLIND = TestTheChainIsRecheckedAfterARegeneration.STILL_BLIND

    @pytest.fixture
    def recheck_on(self, monkeypatch):
        monkeypatch.setenv("EURA_O1_FLOOR_GATE", "1")
        monkeypatch.setenv("EURA_G2_INVENTION_REROLL", "1")
        monkeypatch.setenv("EURA_G2_CHAIN_RECHECK", "1")

    def _observe(self):
        pc.set_turn_observation(verdict=None, said=HE_SAID, owns=list(self.OWNS))
        pc.set_turn_memory(history_said=[], her_recent=[], tier1=None)

    @staticmethod
    def _client_that_fails_the_second_call(first: str):
        """First regeneration succeeds; the second raises, as a timeout or a 429 would."""
        c = pc.PersonaClient.__new__(pc.PersonaClient)
        c.task = "persona_response"

        class _Block:
            def __init__(self, t):
                self.text = t

        class _Msgs:
            calls = 0

            async def create(self, **kw):
                _Msgs.calls += 1
                if _Msgs.calls > 1:
                    raise TimeoutError("upstream said no")
                return type("R", (), {"content": [_Block(first)]})()

        c._client = type("C", (), {"messages": _Msgs()})()
        return c

    def test_a_failing_second_call_ships_the_first_regeneration(self, recheck_on):
        """The turn must survive the retry dying. Without the guard this raises out of
        `_reroll_if_leaked` and the user gets nothing."""
        import asyncio

        self._observe()
        c = self._client_that_fails_the_second_call(self.STILL_BLIND)
        out = asyncio.run(c._reroll_if_leaked(self.BOTH, {"system": "S", "messages": [{"content": "u"}]}))
        assert out == self.STILL_BLIND, "a failed second call emptied the turn"
        assert c._client.messages.calls == 2

    def test_a_detector_that_raises_reports_no_second_defect(self, recheck_on, monkeypatch):
        """`_second_pass_defect` swallows and returns None. A detector that throws must not be
        the thing that costs the turn — the same contract every predicate in this round carries."""
        self._observe()
        monkeypatch.setattr(
            pc.PersonaClient,
            "_blind_floor_impl",
            staticmethod(lambda _c: (_ for _ in ()).throw(RuntimeError("boom"))),
        )
        c = pc.PersonaClient.__new__(pc.PersonaClient)
        c.task = "persona_response"
        assert c._second_pass_defect(self.STILL_BLIND) is None

    def test_kwargs_carrying_neither_system_nor_messages_is_inert(self):
        """`_with_constraint` returns {} when there is nowhere to put the constraint, and both
        call sites check it. Returning the original kwargs unchanged would silently re-send the
        same prompt and burn a call for nothing."""
        assert pc.PersonaClient._with_constraint({}, "\n\nCRITICAL: x") == {}
        assert pc.PersonaClient._with_constraint({"messages": []}, "\n\nCRITICAL: x") == {}
        assert "CRITICAL" in str(pc.PersonaClient._with_constraint({"system": "S"}, "\n\nCRITICAL: x"))
