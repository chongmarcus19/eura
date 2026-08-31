"""A1 — the leaked-reasoning gate. IT REGENERATES; IT NEVER EDITS.

CD said it would read the Phase F plan for two things and this is the second: does the gate
re-roll rather than delete, and is it built from a rule. A gate that strips the scratchpad and
ships the remainder is the A3 trap under a new name -- Phase E spent a P0 on a stage that deleted
content and found a second one at close reducing a purchase turn to the single word "Good."

R6: the four Phase E instances are fixtures, asserted against the shared rule.
"""

from __future__ import annotations

import asyncio

import pytest

from controller.utterance_address import leaks_in
from services.llm import persona_client as pc

#: The four shipped turns, verbatim.
_SCRATCHPAD = (
    "Wait, I need to re-read this. He's asking me to compare the two outfits he showed me. "
    "Let me think about what I actually saw. First outfit: green trousers, white shirt."
)
_THIRD_PERSON = "He asked two questions. Answer both."
_REPHRASE = "Wait, let me rephrase that."
_CLEAN = "That works. The navy blazer is doing the heavy lifting — wear it with the brown boots."


class _FakeBlock:
    def __init__(self, text):
        self.text = text


class _FakeResponse:
    def __init__(self, text):
        self.content = [_FakeBlock(text)]


class _FakeMessages:
    def __init__(self, reply, *, raises=None, delay=0.0):
        self.reply, self.raises, self.delay = reply, raises, delay
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.raises:
            raise self.raises
        return _FakeResponse(self.reply)


class _FakeClient:
    def __init__(self, messages):
        self.messages = messages


def _client(task="persona_response", *, reply=_CLEAN, raises=None, delay=0.0):
    c = pc.PersonaClient.__new__(pc.PersonaClient)
    c.task = task
    c._client = _FakeClient(_FakeMessages(reply, raises=raises, delay=delay))
    return c


@pytest.fixture(autouse=True)
def _reset_stats():
    for k in pc.LEAK_GATE_STATS:
        pc.LEAK_GATE_STATS[k] = 0
    yield


def _run(client, content, kwargs=None):
    return asyncio.run(client._reroll_if_leaked(content, kwargs or {"messages": [{"content": "x"}]}))


class TestItRegeneratesRatherThanEditing:
    @pytest.mark.parametrize("leaked", [_SCRATCHPAD, _THIRD_PERSON, _REPHRASE])
    def test_the_leaked_string_is_discarded_whole(self, leaked):
        """THE CONSTRAINT CD NAMED. Not truncated, not stripped of the offending sentence --
        replaced. The returned turn is the regenerated one and contains nothing of the original."""
        out = _run(_client(reply=_CLEAN), leaked)
        assert out == _CLEAN
        assert "Wait" not in out and "He asked" not in out

    def test_the_regenerated_turn_is_a_complete_answer_not_a_fragment(self):
        """The A3 trap, asserted directly: a gate that removed text would leave the remainder,
        which on `_THIRD_PERSON` is the empty string."""
        out = _run(_client(reply=_CLEAN), _THIRD_PERSON)
        assert out.strip().endswith(".")
        assert len(out.split()) > 5

    def test_a_clean_turn_is_never_re_rolled(self):
        client = _client()
        assert _run(client, _CLEAN) == _CLEAN
        assert client._client.messages.calls == []
        assert pc.LEAK_GATE_STATS["leaked"] == 0

    def test_the_constraint_is_appended_to_the_retry(self):
        client = _client(reply=_CLEAN)
        _run(client, _THIRD_PERSON)
        assert len(client._client.messages.calls) == 1
        blob = str(client._client.messages.calls[0])
        assert "second person" in blob or "DIRECTLY TO HIM" in blob


class TestTheFailurePathShipsSomethingRatherThanNothing:
    def test_a_timeout_ships_the_original_and_says_so(self, caplog):
        """THE CASE THE PLAN'S FIRST DRAFT DID NOT SPECIFY. Three bad options; shipping nothing
        is worst, and a repair template would claim a transmission failure that did not happen,
        which is the exact defect Phase E closed. So the leaked string ships, loudly."""
        client = _client(reply=_CLEAN, delay=pc._LEAK_RETRY_TIMEOUT + 0.5)
        with caplog.at_level("ERROR"):
            out = _run(client, _THIRD_PERSON)
        assert out == _THIRD_PERSON
        assert "REGENERATION FAILED" in caplog.text
        assert pc.LEAK_GATE_STATS["regeneration_failed"] == 1

    def test_an_exception_ships_the_original_and_says_so(self, caplog):
        client = _client(raises=RuntimeError("api down"))
        with caplog.at_level("ERROR"):
            assert _run(client, _THIRD_PERSON) == _THIRD_PERSON
        assert "REGENERATION FAILED" in caplog.text

    def test_a_leak_that_survives_regeneration_is_kept_and_reported(self, caplog):
        """Report-and-keep, the house precedent: `suppress_repeat_question` keeps a whole-turn
        repeat rather than emptying the turn, because silence is worse than the repetition."""
        client = _client(reply=_REPHRASE)
        with caplog.at_level("ERROR"):
            out = _run(client, _THIRD_PERSON)
        assert out == _REPHRASE
        assert "LEAK SURVIVED REGENERATION" in caplog.text
        assert pc.LEAK_GATE_STATS["regenerated_still_leaking"] == 1

    def test_the_retry_timeout_is_not_the_clients_thirty_seconds(self):
        """A re-roll inheriting _REQUEST_TIMEOUT could add 30s to a voice turn on top of the
        9-14s reads recorded before the coaching call even starts."""
        assert pc._LEAK_RETRY_TIMEOUT < pc._REQUEST_TIMEOUT / 2


class TestTheRuleIsSharedWithTheInstrument:
    def test_the_gate_uses_the_same_function_the_harness_measures(self):
        assert pc._leaks_in is leaks_in

    def test_only_the_coaching_tasks_are_gated(self):
        client = _client(task="taste_extraction")
        assert _run(client, _THIRD_PERSON) == _THIRD_PERSON
        assert client._client.messages.calls == []


class TestTheRateIsReportable:
    def test_the_counters_support_the_decision_trigger(self):
        """The plan pre-registers 15%: above it, A1 is a generation problem and moves to
        workstream C. "Report the rate" is not a plan; a threshold is."""
        client = _client(reply=_CLEAN)
        for line in (_CLEAN, _THIRD_PERSON, _CLEAN, _REPHRASE):
            _run(client, line)
        s = pc.leak_gate_stats()
        assert s["checked"] == 4
        assert s["leaked"] == 2
        assert s["regenerated_clean"] == 2


# ---------------------------------------------------------------------------
# A2 (W1.2) — SHE ASKED HIM TO IDENTIFY WHAT SHE HAD ALREADY READ.
#
# The same regeneration machinery as A1, a different rule, and the rule is the one the harness
# instrument measures with -- validated on all 36 wave-3 box runs at 5 flags and zero false
# positives before it was moved into `controller`.
# ---------------------------------------------------------------------------

from controller.observation_use import asks_him_to_supply_the_look  # noqa: E402

#: `photo_long_session` T7, verbatim. Vision succeeded at 10188ms and named four garments.
_LETS_HEAR_IT = "Let's hear it."
_READ = {
    "perception": {
        "garments": [
            {"description": "t-shirt"},
            {"description": "trousers"},
            {"description": "sneakers"},
            {"description": "watch"},
        ],
        "framing": {"occluded": [], "full_body_visible": True},
    }
}


@pytest.fixture
def _observation():
    pc.set_turn_observation(_READ, "ok here's what i'm thinking for the wedding")
    yield
    pc.clear_turn_observation()


class TestA2TheGoverningInstance:
    """RULED AT BOARD #90: she should same-turn evaluate the photo when she already has the
    read, and that is a GENERATION problem fixed in the prompt. This arm reports and does not
    regenerate.

    The re-roll was not dropped on principle, it was measured and it lost. photo_long_session
    T7's first attempt was "Tell me what you've got."; the gate discarded it whole, re-asked
    with an explicit constraint, and she came back with "Let's hear it." -- the exact phrasing
    that defeated the Phase E phrase list, invented fresh on the retry. Two fires, two
    survivals. A second call that reproduces the defect is latency on the voice path and
    nothing else."""

    def test_the_phase_d_defect_is_detected(self, _observation):
        """photo_long_session T7 -- the Phase D governing defect verbatim, in the wave that
        declared it fixed. verdict_active was True and four garments were named."""
        client = _client(reply=_CLEAN)
        assert _run(client, _LETS_HEAR_IT) == _LETS_HEAR_IT
        assert pc.LEAK_GATE_STATS["asked_for_the_look"] == 1

    def test_it_does_not_spend_a_second_call(self, _observation):
        """The whole reason for the demotion. A re-roll that reproduces the defect costs a full
        coaching call on the voice path and changes nothing."""
        client = _client(reply=_CLEAN)
        _run(client, _LETS_HEAR_IT)
        assert client._client.messages.calls == []

    def test_the_counter_is_the_prompt_regression_alarm(self, _observation):
        """What the arm is FOR now: if this climbs after a prompt change, the prompt regressed.
        That is worth the check it costs, and it is all it is worth."""
        client = _client(reply=_CLEAN)
        _run(client, _LETS_HEAR_IT)
        _run(client, "Tell me what you've got.")
        assert pc.LEAK_GATE_STATS["asked_for_the_look"] == 2

    def test_a_turn_that_uses_the_read_is_untouched(self, _observation):
        client = _client()
        line = "The t-shirt and trousers work, but the sneakers won't clear a wedding."
        assert _run(client, line) == line
        assert client._client.messages.calls == []

    def test_a_scoped_repair_is_never_regenerated(self, _observation):
        """The reference behaviour, and the whole design of the rule."""
        client = _client()
        line = "I can see this, but not the boots. Show me the whole fit?"
        assert _run(client, line) == line
        assert client._client.messages.calls == []

    def test_with_no_read_in_hand_the_gate_is_inert(self):
        """Asking what he has on is CORRECT when she has nothing. The gate must not fire on a
        text turn, which is most turns."""
        pc.clear_turn_observation()
        client = _client()
        assert _run(client, "Tell me what you've got.") == "Tell me what you've got."
        assert client._client.messages.calls == []

    def test_the_gate_and_the_instrument_share_one_rule(self):
        assert pc._asks_for_the_look is asks_him_to_supply_the_look

    def test_a_stale_read_cannot_gate_the_next_turn(self):
        """Cleared at end of turn. A verdict surviving into a text turn would regenerate a
        perfectly good question -- the failure `reset_rewrite_capture` exists to prevent."""
        pc.set_turn_observation(_READ, "how does this look")
        pc.clear_turn_observation()
        client = _client()
        assert _run(client, _LETS_HEAR_IT) == _LETS_HEAR_IT


class TestTheTurnObservationIsPerContext:
    """It holds PER-USER, PER-TURN state and gates a regeneration decision, and the backend
    serves more than one user at a time -- `reference_card._CARD_OUTCOMES` chose a ContextVar for
    exactly this reason and says so in its own comment.

    With a bare module global, two sessions interleaving at an await between
    `set_turn_observation` and the coaching call would have user B's reply gated against user A's
    read: a spurious regeneration on one turn and a missed one on the other, with nothing in
    either artifact to show it.
    """

    def test_one_context_does_not_see_another_s_read(self):
        import contextvars

        pc.set_turn_observation({"perception": {"garments": [{"description": "A"}]}}, "user A")

        def _other():
            pc.set_turn_observation({"perception": {"garments": [{"description": "B"}]}}, "user B")
            return pc._turn_observation()["said"]

        assert contextvars.copy_context().run(_other) == "user B"
        assert pc._turn_observation()["said"] == "user A", "B's set leaked into A's context"
        pc.clear_turn_observation()

    def test_an_unset_context_is_inert_rather_than_stale(self):
        """`default=None`, never a mutable default -- a mutable default is ONE shared object for
        every context that never calls set(), which is the leak the card-outcomes comment
        documents having actually hit."""
        import contextvars

        pc.set_turn_observation({"perception": {"garments": [{"description": "A"}]}}, "user A")
        assert contextvars.Context().run(lambda: pc._turn_observation()["verdict"]) is None
        pc.clear_turn_observation()

    def test_clearing_makes_the_gate_inert(self):
        pc.set_turn_observation({"perception": {"garments": [{"description": "A"}]}}, "x")
        pc.clear_turn_observation()
        assert pc._turn_observation() == {"verdict": None, "said": ""}
