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
        obs = pc._turn_observation()
        # Keyed rather than compared whole: the inert observation is what this asserts, and a new
        # per-turn key (D4 added `probes`) is not a regression in it.
        assert obs.get("verdict") is None and not obs.get("said") and not obs.get("probes")


class TestD4TheSecondProbe:
    """`d171d8f3` (`doubt_dense_fit`) answered doubt with a question three times in one session,
    over a photo she had a complete read of the whole time:

        T2  "hm, i'm not sure about it"  -> "What's not sitting right for you?"
        T4  "hm, not sure"               -> "What's not sitting right. The fit or just a general
                                             feeling about the whole thing?"
        T6  "i'm not sure about this"    -> "What's not sitting right. The fit, or just a feeling
                                             about the whole thing?"

    The existing repeat-ask cut caught only T6: it compares against the immediately preceding ask,
    and T3 and T5 sat in between. The user said he was unsure three times and was handed the work
    back three times.
    """

    _PROBE_1 = "What's not sitting right for you?"
    _PROBE_2 = "What's not sitting right. The fit or just a general feeling about the whole thing?"
    #: A verdict built from `_READ`'s OWN garments. The module-level `_CLEAN` names a navy blazer
    #: and brown boots, neither of which is in `_READ` — so once the gate started re-checking
    #: truth on a shape re-roll, it correctly reverted `_CLEAN` as an invention. The fixture was
    #: wrong; that is the third time in this round a fixture of mine named a garment off-read.
    _VERDICT = "The trousers are doing the work. The sneakers keep it from getting stiff."

    def test_the_first_probe_is_never_touched(self):
        """The half that matters most. Asking what is bothering him is the difference between
        coaching and guessing, and a rule that killed it would trade one defect for a worse one."""
        pc.set_turn_observation(_READ, "hm, i'm not sure about it", probes=0)
        client = _client()
        assert _run(client, self._PROBE_1) == self._PROBE_1
        assert client._client.messages.calls == []
        assert pc.LEAK_GATE_STATS["second_probe"] == 0
        pc.clear_turn_observation()

    def test_the_second_consecutive_probe_is_regenerated(self):
        """`d171d8f3` T4, which is the first turn that costs the user anything."""
        pc.set_turn_observation(_READ, "hm, not sure", probes=1)
        client = _client(reply=self._VERDICT)
        assert _run(client, self._PROBE_2) == self._VERDICT
        assert pc.LEAK_GATE_STATS["second_probe"] == 1
        assert pc.LEAK_GATE_STATS["second_probe_regenerated_clean"] == 1
        pc.clear_turn_observation()

    def test_the_constraint_quotes_the_garments(self):
        """Three arms of this gate have now been measured, and the finding held every time: a
        constraint handing the model something concrete from the artifact wins, one naming a
        category loses. "Give a verdict" is a category."""
        pc.set_turn_observation(_READ, "hm, not sure", probes=1)
        client = _client(reply=self._VERDICT)
        _run(client, self._PROBE_2)
        sent = str(client._client.messages.calls[0])
        assert any(g in sent for g in ("t-shirt", "trousers", "sneakers", "blazer"))
        pc.clear_turn_observation()

    def test_a_turn_that_calls_something_is_not_a_probe(self):
        """`d171d8f3` T3 -- "Trousers are good. The khaki with brown shoes is a warm, cohesive
        line." She committed. It arrives with probes=1 and must pass straight through."""
        pc.set_turn_observation(_READ, "ok what about the trousers", probes=1)
        client = _client()
        line = "Trousers are good. The khaki with brown shoes is a warm, cohesive line."
        assert _run(client, line) == line
        assert client._client.messages.calls == []
        pc.clear_turn_observation()

    def test_a_survival_is_counted_not_hidden(self):
        pc.set_turn_observation(_READ, "hm, not sure", probes=1)
        client = _client(reply="What's bothering you about it?")
        _run(client, self._PROBE_2)
        assert pc.LEAK_GATE_STATS["second_probe_still_probing"] == 1
        pc.clear_turn_observation()

    def test_a_false_claim_outranks_a_probe(self):
        """Ordered last among the regenerating arms on purpose: the four above are turns that say
        something FALSE, and this is a turn that is true and merely unhelpful."""
        pc.set_turn_observation(_READ, "hm, not sure", probes=1)
        client = _client(reply=_CLEAN)
        _run(client, "He asked two questions. Answer both.")
        assert pc.LEAK_GATE_STATS["leaked"] == 1
        assert pc.LEAK_GATE_STATS["second_probe"] == 0
        pc.clear_turn_observation()

    def test_a_dash_joined_verdict_is_not_a_probe(self):
        """THE LOCAL FIRE FOUND THIS AND THE UNIT TESTS DID NOT, twice over now for the same
        reason: her house style joins clauses with an em dash and every fixture I wrote used a
        comma or a full stop.

        The D4 re-roll came back "What's not sitting right — the shirt and trousers look clean
        together." She committed. The rule counted it as a survival because the dash left the
        whole line as one wh-initial unit, so the counter reported the arm losing on a turn where
        it had won.
        """
        line = "What's not sitting right — the shirt and trousers look clean together."
        pc.set_turn_observation(_READ, "i'm not sure about this", probes=1)
        client = _client()
        assert _run(client, line) == line
        assert pc.LEAK_GATE_STATS["second_probe"] == 0
        pc.clear_turn_observation()

    def test_a_shape_reroll_that_invents_ships_the_original(self):
        """THE VALIDATION WAVE'S ONE REAL CONDITION-1 INSTANCE, and every gate counter on that run
        read clean.

        `doubt_dense_occasion` armed the probe arm at T4. The re-roll satisfied the probe rule
        perfectly -- she committed -- and the fresh turn called the read's `patterned jacket` a
        BOMBER, then spent three further turns advising him to swap the bomber. Nothing looked at
        it again, because every arm's post-retry branch re-runs ITS OWN predicate and returns.

        A turn that is true and the wrong shape is strictly better than one that is the right
        shape and invented, and the original was good enough to ship before this gate existed.
        """
        pc.set_turn_observation(_READ, "hm, i'm not sure", probes=1)
        probe = "What's not sitting right for you?"
        client = _client(reply="The bomber's the loudest piece here. Swap it for a chore jacket.")
        assert _run(client, probe) == probe, "the invented re-roll shipped"
        assert pc.LEAK_GATE_STATS["reroll_introduced_untruth"] == 1
        assert pc.LEAK_GATE_STATS["reroll_reverted_to_original"] == 1
        pc.clear_turn_observation()

    def test_a_truth_arms_own_reroll_is_not_reverted(self):
        """Scoped to the SHAPE arms. A truth arm's survival is the finding, tracked by its own
        counter -- reverting there would hide the measurement the arm exists to produce."""
        pc.set_turn_observation(_READ, "how does this look")
        client = _client(reply="The grey hoodie is the piece here.")
        _run(client, "The navy blazer is the piece here.")
        assert pc.LEAK_GATE_STATS["false_affirmation_still_claiming"] == 1
        assert pc.LEAK_GATE_STATS["reroll_reverted_to_original"] == 0
        pc.clear_turn_observation()


class TestV2ReassuranceBeforeTheQuestion:
    """The mirror of D4. D4 catches the turn that commits to NOTHING; this catches the turn that
    commits to the WRONG THING FIRST -- it tells him the outfit is fine and then asks what is
    bothering him about it. All three measured instances, verbatim from the doubt packs:

        "This actually looks good. The shirt fits clean ... What's making you unsure?"
        "It's working. The shirt is what's doing it ... Is it more that it feels different ...?"
        "The outfit's solid. Is the dinner somewhere casual, or more of a formal spot?"

    THE ORDER IS THE DEFECT, NOT THE REASSURANCE. Saying the outfit works is a fine answer to
    doubt. Saying it works and THEN asking tells him his concern is mistaken before she has
    understood it, and the question after it can no longer be answered honestly.
    """

    #: MEASURED SHAPE, `_READ`'S GARMENTS. The lines as spoken name a shirt, a belt and shoes,
    #: none of which is in `_READ` -- so the sensory arm fires first and the fixture tests the
    #: wrong gate. That is now the FOURTH fixture in this round to name a garment off-read, and
    #: it is written down here rather than fixed quietly: the shape under test is the ORDER of
    #: reassurance and question, and it survives the substitution intact.
    _MEASURED = [
        "This actually looks good. The t-shirt sits clean and the trousers and sneakers are "
        "already making it together. What's making you unsure?",
        "It's working. The trousers are what's doing it, clean line, proportions are right. "
        "You've already got the watch on, so you're covered. Is it more that it feels different "
        "from your usual, or something specific that's bothering you?",
        "The outfit's solid. Is the dinner somewhere casual, or more of a formal spot?",
    ]
    _VERDICT = "The trousers are doing the work. Swap the sneakers and it settles."

    @pytest.mark.parametrize("line", _MEASURED)
    def test_every_measured_instance_is_regenerated(self, line):
        pc.set_turn_observation(_READ, "hm, i'm not sure about it", probes=0)
        client = _client(reply=self._VERDICT)
        assert _run(client, line) == self._VERDICT
        assert pc.LEAK_GATE_STATS["reaffirm_before_probe"] == 1
        pc.clear_turn_observation()

    def test_reassurance_AFTER_the_question_is_the_right_order(self):
        """THE HALF THAT MATTERS MOST, and the shape she already produces: she asks, then says
        what she can see. A rule that caught this would forbid the correct turn."""
        pc.set_turn_observation(_READ, "hm, not sure", probes=0)
        client = _client()
        line = "What's not sitting right. The t-shirt and trousers look clean together."
        assert _run(client, line) == line
        assert pc.LEAK_GATE_STATS["reaffirm_before_probe"] == 0
        pc.clear_turn_observation()

    def test_reassurance_with_no_question_is_untouched(self):
        pc.set_turn_observation(_READ, "hm, not sure", probes=0)
        client = _client()
        line = "It's working. The trousers are what's doing it, clean line, proportions are right."
        assert _run(client, line) == line
        assert pc.LEAK_GATE_STATS["reaffirm_before_probe"] == 0
        pc.clear_turn_observation()

    def test_it_is_gated_on_HIS_turn(self):
        """He asked an ordinary question. Telling him it works and asking a follow-up is the
        right answer there, and a rule that re-rolled it would trade a small defect for a large
        one. `expresses_doubt` reads `said`, so this arm cannot fire off her words alone."""
        pc.set_turn_observation(_READ, "what do you think of the shirt", probes=0)
        client = _client()
        line = "This actually looks good. What's the occasion?"
        assert _run(client, line) == line
        assert pc.LEAK_GATE_STATS["reaffirm_before_probe"] == 0
        pc.clear_turn_observation()

    def test_the_constraint_names_the_three_moves(self):
        """A constraint that only FORBIDS gets obeyed by going silent, and this round has watched
        a category-shaped constraint lose three times. The re-roll names somewhere to go."""
        pc.set_turn_observation(_READ, "hm, not sure", probes=0)
        client = _client(reply=self._VERDICT)
        _run(client, self._MEASURED[0])
        sent = str(client._client.messages.calls[0])
        assert "NAME which piece" in sent
        assert "OFFER a specific swap" in sent
        assert "not be the outfit for tonight" in sent
        pc.clear_turn_observation()


class TestB1TheSpokenOwnershipClaim:
    """CD board #119 item 2. The card gate suppresses the CARD when she claims the whole outfit
    is his; nothing checked the SENTENCE, so the false claim shipped and condition 5 reported
    zero off the card measure.

    Run 47, and again on the confirming pass after the card half was fixed:

        state owns: burgundy pants, black tee, white tee, white sneakers, grey hoodie, denim jacket
        "Flannel over a heavyweight tee, carpenter pants, service boots. Same stuff you
         already own."

    He owns none of those four. `[CARD-GATE] claimed_all_owned` printed on the same turn — the
    gate's own name is a record of the defect.
    """

    _OWNS = ["burgundy pants", "black tee", "white tee", "white sneakers", "grey hoodie", "denim jacket"]
    _FALSE = "Flannel over a heavyweight tee, carpenter pants, service boots. Same stuff you already own."

    def test_the_governing_turn_is_regenerated(self):
        pc.set_turn_observation(None, "i'm bored of my clothes", owns=self._OWNS)
        client = _client(reply="Flannel over a heavyweight tee and carpenter pants — worth picking up.")
        assert _run(client, self._FALSE) != self._FALSE
        assert pc.LEAK_GATE_STATS["false_ownership"] == 1
        pc.clear_turn_observation()

    def test_the_constraint_quotes_both_lists(self):
        """Sixth application of the round's measured principle. "Do not claim he owns things" is
        a category; the rewrite she needs is a SUBSTITUTION, and it needs both terms."""
        pc.set_turn_observation(None, "x", owns=self._OWNS)
        client = _client(reply="Worth picking up a flannel.")
        _run(client, self._FALSE)
        sent = str(client._client.messages.calls[0])
        assert "carpenter pants" in sent and "burgundy pants" in sent
        pc.clear_turn_observation()

    def test_a_true_ownership_claim_is_untouched(self):
        """The half that must survive: telling him he already has something he DOES have is the
        product working, and it is most of what this sentence shape is used for."""
        pc.set_turn_observation(None, "x", owns=self._OWNS)
        client = _client()
        line = "Denim jacket over the grey hoodie with the burgundy pants. You already own all of it."
        assert _run(client, line) == line
        assert client._client.messages.calls == []
        pc.clear_turn_observation()

    def test_no_closet_state_means_no_claim(self):
        """A cold run has a genuinely empty closet model. Firing there would flag every warm-up
        turn on every cold pack for a different defect with a different fix."""
        pc.set_turn_observation(None, "x", owns=[])
        client = _client()
        assert _run(client, self._FALSE) == self._FALSE
        assert pc.LEAK_GATE_STATS["false_ownership"] == 0
        pc.clear_turn_observation()

    def test_a_survival_is_counted(self):
        pc.set_turn_observation(None, "x", owns=self._OWNS)
        client = _client(reply=self._FALSE)
        _run(client, self._FALSE)
        assert pc.LEAK_GATE_STATS["false_ownership_still_claiming"] == 1
        pc.clear_turn_observation()


class TestFamily22ATruthArmCrossingIntoAnother:
    """Family 22, on the seam family 22 was booked from.

    `62227304` added a cross-arm truth re-check and it was scoped to the SHAPE arms:
    `(probe_arm or budget_arm)` and a truth predicate on the fresh string reverts to the original.
    Every TRUTH arm's branch below it re-runs ONLY ITS OWN predicate and returns. So a re-roll
    armed on one kind of untruth that ships a DIFFERENT kind reads `regenerated_clean` on the arm
    that fired and zero everywhere else.

    That is the run-10 signature -- a gate that fires correctly and a defect one step past it --
    reachable THROUGH the fix rather than despite it. These tests fail before
    `_note_cross_arm_untruth` and pass after.

    AND IT COUNTS RATHER THAN REVERTING, which is the half that is easy to get backwards. The
    shape arms revert because the original was true and misshapen. A truth arm's original was
    FALSE -- that is why it fired -- so reverting ships the defect the arm exists to kill.
    """

    _OWNS = ["burgundy pants", "black tee", "white tee", "white sneakers", "grey hoodie", "denim jacket"]
    _FALSE_OWNERSHIP = "Flannel over a heavyweight tee, carpenter pants, service boots. Same stuff you already own."

    def test_ownership_arm_rerolling_into_an_invention_is_counted(self):
        """Armed on false ownership. The re-roll drops the ownership claim -- so the arm's own
        counter reads `regenerated_clean` -- and names a garment the read does not hold."""
        pc.set_turn_observation(_READ, "what should i pick up", owns=self._OWNS)
        client = _client(reply="The grey hoodie is doing the work here — leave it.")
        out = _run(client, self._FALSE_OWNERSHIP)
        assert pc.LEAK_GATE_STATS["false_ownership_regenerated_clean"] == 1, "the arm's own check should pass"
        # ASSERTED BEFORE THE NEW KEY ON PURPOSE. `reroll_introduced_untruth` pre-dates this fix,
        # so this line fails on the OLD code as a behaviour failure -- the crossing shipped and
        # the truth numerator stayed at zero -- rather than as a KeyError on a counter that does
        # not exist yet. A fixture that can only fail by missing a dict key is not a fixture.
        assert pc.LEAK_GATE_STATS["reroll_introduced_untruth"] == 1, "the crossing went uncounted"
        assert pc.LEAK_GATE_STATS["reroll_crossed_truth_arms"] == 1
        assert out != self._FALSE_OWNERSHIP, "counted, not reverted — the original was the defect"
        pc.clear_turn_observation()

    def test_a_clean_reroll_crosses_nothing(self):
        """The direction that must not fire. A re-roll that fixes its own defect and invents
        nothing is the gate working, and a counter that moves here would make the whole column
        unreadable."""
        pc.set_turn_observation(_READ, "what should i pick up", owns=self._OWNS)
        client = _client(reply="The trousers are the piece worth building on.")
        _run(client, self._FALSE_OWNERSHIP)
        assert pc.LEAK_GATE_STATS["false_ownership_regenerated_clean"] == 1
        assert pc.LEAK_GATE_STATS["reroll_crossed_truth_arms"] == 0
        assert pc.LEAK_GATE_STATS["reroll_introduced_untruth"] == 0
        pc.clear_turn_observation()

    def test_an_arms_own_surviving_defect_is_not_double_counted(self):
        """A survival is the arm's finding and belongs to the arm's counter. Counting it again as
        a crossing would inflate the truth numerator with the same defect twice."""
        pc.set_turn_observation(_READ, "what should i pick up", owns=self._OWNS)
        client = _client(reply=self._FALSE_OWNERSHIP)
        _run(client, self._FALSE_OWNERSHIP)
        assert pc.LEAK_GATE_STATS["false_ownership_still_claiming"] == 1
        assert pc.LEAK_GATE_STATS["reroll_crossed_truth_arms"] == 0, "same defect counted twice"
        pc.clear_turn_observation()

    def test_the_em_dash_does_not_hide_a_crossing(self):
        """Family 23, pinned on the new check. This runs inside `persona_client`, BEFORE the
        rewrite chain, so the string it reads joins its clauses with an em dash. A crossing
        carried in the clause after the dash must still be seen."""
        pc.set_turn_observation(_READ, "what should i pick up", owns=self._OWNS)
        client = _client(reply="Good call on the swap — the grey hoodie is the piece here.")
        _run(client, self._FALSE_OWNERSHIP)
        assert pc.LEAK_GATE_STATS["reroll_crossed_truth_arms"] == 1
        pc.clear_turn_observation()


class TestD2TheSentenceBudget:
    """`43f3e774` (`format_one_sentence`) is 0 of 3 across two rounds of prompt work:

        "how does this look, in one sentence"  -> four sentences
        "this one too, one sentence"           -> four sentences, one of them a question
        "last one, one sentence only"          -> three sentences

    The reason a third round of prompt work would not have worked is in the wave beside it: on
    `format_pick_one` she answers "Navy." and "Tuck it." She is terse when the instruction names
    a CHOICE and verbose when it names a LENGTH.
    """

    _OVER = (
        "Sharp. The trousers are doing most of it — tucked shirt gives them room to land clean. "
        "Belt's got some warmth to it already; you're good."
    )
    _ONE = "The trousers are doing the heavy lifting and the whole thing lands clean."

    def test_the_governing_turn_is_regenerated(self):
        pc.set_turn_observation(_READ, "how does this look, in one sentence")
        client = _client(reply=self._ONE)
        assert _run(client, self._OVER) == self._ONE
        assert pc.LEAK_GATE_STATS["sentence_budget"] == 1
        assert pc.LEAK_GATE_STATS["sentence_budget_regenerated_clean"] == 1
        pc.clear_turn_observation()

    def test_the_constraint_quotes_her_own_attempt(self):
        """MEASURED, and it is the third confirmation of the same finding. The category form
        ("He asked for one sentence. Answer in one sentence.") hit the count on all three turns
        and threw the CONTENT away -- a refusal, generic pairing advice, a fortune cookie. This
        form hit the count and kept the judgment. Both satisfy the grader; one is still coaching.
        """
        pc.set_turn_observation(_READ, "one sentence only")
        client = _client(reply=self._ONE)
        _run(client, self._OVER)
        sent = str(client._client.messages.calls[0])
        assert "trousers are doing most of it" in sent
        pc.clear_turn_observation()

    def test_it_forbids_satisfying_the_count_with_dashes(self):
        """Her house style joins clauses with an em dash, so the obvious way to hit a sentence
        count is to convert four sentences into one very long one -- passing the grader and
        changing nothing a listener would notice."""
        pc.set_turn_observation(_READ, "in one sentence")
        client = _client(reply=self._ONE)
        _run(client, self._OVER)
        assert "dashes" in str(client._client.messages.calls[0])
        pc.clear_turn_observation()

    def test_a_turn_within_budget_is_untouched(self):
        pc.set_turn_observation(_READ, "how does this look, in one sentence")
        client = _client()
        assert _run(client, self._ONE) == self._ONE
        assert client._client.messages.calls == []
        pc.clear_turn_observation()

    def test_no_count_asked_means_no_arm(self):
        """Most turns. "how does this look" promises nothing about length, and the word cap is a
        different instrument with a different failure mode."""
        pc.set_turn_observation(_READ, "how does this look")
        client = _client()
        assert _run(client, self._OVER) == self._OVER
        assert pc.LEAK_GATE_STATS["sentence_budget"] == 0
        pc.clear_turn_observation()

    def test_a_two_sentence_budget_allows_two(self):
        pc.set_turn_observation(_READ, "keep it to two sentences")
        client = _client()
        # Both nouns are IN `_READ`. My first version said "the belt" and the affirmation arm
        # correctly re-rolled it — the fixture was wrong, not the gate.
        line = "The trousers are doing it. The sneakers keep it easy."
        assert _run(client, line) == line
        pc.clear_turn_observation()

    def test_a_survival_is_counted(self):
        pc.set_turn_observation(_READ, "in one sentence")
        client = _client(reply="Still two. And a third.")
        _run(client, self._OVER)
        assert pc.LEAK_GATE_STATS["sentence_budget_still_over"] == 1
        pc.clear_turn_observation()

    def test_a_false_claim_outranks_a_format_miss(self):
        """Ordered last: every arm above is a turn that says something false or refuses to help,
        and this is a turn that is true, useful and the wrong shape."""
        pc.set_turn_observation(_READ, "in one sentence")
        client = _client(reply=_CLEAN)
        _run(client, "He asked two questions. Answer both. And a third sentence.")
        assert pc.LEAK_GATE_STATS["leaked"] == 1
        assert pc.LEAK_GATE_STATS["sentence_budget"] == 0
        pc.clear_turn_observation()

    def test_it_counts_the_turn_as_the_listener_hears_it(self):
        """THE LOCAL FIRE CAUGHT THIS AND THE UNIT TESTS ABOVE DID NOT, because every fixture I
        wrote separated its sentences with full stops.

        On the first `format_one_sentence` fire the gate reported sentence_budget 3 and
        regenerated_clean 3 while the harness grader reported format_compliance 0 of 3 ON THE
        SAME THREE TURNS. Both were honest and they were reading different text: this gate runs
        inside `persona_client`, BEFORE the rewrite chain, and the chain converts her em dashes
        into full stops. Her house style joins clauses with a dash, so the re-roll satisfied the
        gate by producing exactly the one-long-sentence form the constraint already forbids in
        words -- and the gate had no way to see it.

        A gate upstream of a transform has to predict the transform, or it reports itself clean
        while the defect ships.
        """
        # Garments from `_READ` only. I reached for "the belt" twice in this file and the
        # affirmation arm correctly took the turn both times, before the budget arm was reached.
        dashed = "Sharp — the trousers are doing most of it, and the watch is already right."
        pc.set_turn_observation(_READ, "how does this look, in one sentence")
        client = _client(reply=self._ONE)
        assert _run(client, dashed) == self._ONE, "an em-dash pair still ships as two sentences"
        assert pc.LEAK_GATE_STATS["sentence_budget"] == 1
        pc.clear_turn_observation()

    def test_a_semicolon_ends_a_sentence_too(self):
        pc.set_turn_observation(_READ, "in one sentence")
        client = _client(reply=self._ONE)
        assert _run(client, "The trousers do it; the fit is clean.") == self._ONE
        pc.clear_turn_observation()


class TestOnlyOneArmActsPerTurn:
    """FAILURE FAMILY 22 CAME FROM THIS SEAM: a multi-armed guard that re-checks only the arm that
    armed it. The arms are an if/elif chain, so exactly one can arm — but nothing asserted that,
    and the post-retry branches each `return`, so a second arm's defect on the same turn is
    invisible by construction.

    These pin the two properties the chain relies on: one fire per turn, and a truth defect
    outranking a shape one when both are present.
    """

    def test_a_turn_that_trips_two_arms_fires_exactly_one(self):
        pc.set_turn_observation(_READ, "how does this look, in one sentence", probes=1)
        client = _client(reply="The trousers are doing the work.")
        # Leaked reasoning AND over the sentence budget AND a bare probe, in one turn.
        _run(client, "He asked two questions. Answer both. What's not sitting right. And a third.")
        fired = [
            k
            for k in (
                "leaked",
                "false_sensory",
                "false_affirmation",
                "implementation_vocabulary",
                "false_ownership",
                "second_probe",
                "sentence_budget",
            )
            if pc.LEAK_GATE_STATS.get(k)
        ]
        assert fired == ["leaked"], f"expected exactly the leak arm, got {fired}"
        pc.clear_turn_observation()

    def test_a_truth_defect_outranks_a_shape_one(self):
        """The ordering that matters most: a turn that is false and the wrong shape is a false
        turn first. Reversing this would ship an invention with a tidy sentence count."""
        pc.set_turn_observation(_READ, "in one sentence", probes=1)
        client = _client(reply="The trousers are doing the work.")
        _run(client, "The grey hoodie is the piece here. And it runs long. And that is three.")
        assert pc.LEAK_GATE_STATS["false_affirmation"] == 1
        assert pc.LEAK_GATE_STATS["sentence_budget"] == 0
        pc.clear_turn_observation()
