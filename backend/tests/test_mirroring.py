"""A13 — mirror a preference once, then translate it into styling.

`coach-workwear-cold-52782638` T4–T8 repeats the user's "no tie, no pocket square,
no costume" framing back at him three times. Echoing once shows it landed; the
second time it stops being listening and becomes a tic.

THE PRECISION BAR IS THE WHOLE TEST. Explicit callback using the user's own phrasing
is a DELIBERATE rare register (~the 20% case in the taste-identity coaching
registers), so a detector that fires on the first echo is flagging the feature. And
a detector that fires on "the navy blazer" appearing in both halves of a styling
conversation is flagging the conversation working.
"""

import pytest

from controller.coaching_keywords import asks_for_recap, cut_camera_invite, declines_camera
from controller.response_rewriter import (
    begin_rewrite_capture,
    suppress_restatement,
    detect_unqualified_superlative,
    detect_self_repetition,
    detect_unassembled_endorsement,
    detect_mirroring,
    detect_owned_purchase_claims,
    rewrite_capture,
    suppress_repeat_question,
)


class TestMirroring:
    def test_the_second_echo_is_the_finding(self):
        user = ["i want it sharp but no costume, no fussy stuff"]
        prior = ["No costume, no fussy stuff. Got it."]
        hits = detect_mirroring("Right — no costume, no fussy stuff. Chambray and chinos.", user, prior)
        assert hits
        assert "no costume" in " ".join(hits)

    def test_the_first_echo_is_not(self):
        user = ["i want it sharp but no costume, no fussy stuff"]
        hits = detect_mirroring("No costume, no fussy stuff. Got it.", user, [])
        assert hits == []

    def test_a_phrase_she_originated_is_not_mirroring(self):
        """Her own repetition is A12's problem, not this one, and they need different fixes."""
        hits = detect_mirroring(
            "Clean, relaxed, pulled together.",
            ["what should i wear tonight"],
            ["Clean, relaxed, pulled together."],
        )
        assert hits == []

    def test_the_garment_under_discussion_is_not_mirroring(self):
        """Both of them saying "the navy blazer" is the conversation, not a tic."""
        user = ["does the navy blazer work here"]
        prior = ["The navy blazer works."]
        hits = detect_mirroring("The navy blazer over dark denim.", user, prior)
        assert hits == []

    def test_scaffolding_alone_never_fires(self):
        user = ["what should i wear for it"]
        prior = ["what should i wear for it"]
        assert detect_mirroring("what should i wear for it", user, prior) == []

    def test_nested_runs_report_once(self):
        """ "no tie no pocket square no costume" and its sub-runs are ONE echo."""
        phrase = "no tie no pocket square no costume"
        hits = detect_mirroring(f"{phrase} — that's the brief.", [phrase], [phrase])
        assert len(hits) == 1

    def test_it_lands_in_the_capture(self):
        """A finding that never reaches the transcript is not finished."""
        begin_rewrite_capture("x")
        detect_mirroring(
            "No costume, no fussy stuff again.", ["no costume, no fussy stuff"], ["no costume, no fussy stuff"]
        )
        assert rewrite_capture()["mirrored_phrases"]

    def test_a_clean_turn_reads_as_measured_and_zero(self):
        """The key is present-and-empty, not absent — those are different findings.

        Read through `rewrite_capture()`, never off the module attribute:
        `begin_rewrite_capture` REBINDS the global, so a name imported at module load
        points at the previous turn's dict forever.
        """
        begin_rewrite_capture("x")
        assert rewrite_capture()["mirrored_phrases"] == []
        assert rewrite_capture()["owned_purchase_claims"] == []

    @pytest.mark.parametrize(
        "args",
        [
            ("", ["a"], ["a"]),
            (None, ["a"], ["a"]),
            ("text", None, None),
            ("text", [None, 3, {}], [None]),
        ],
    )
    def test_junk_is_safe(self, args):
        assert detect_mirroring(*args) == []


class TestOwnedPurchaseDetector:
    def test_it_needs_state_to_fire(self):
        from controller.item_state import observe_user_turn

        states = observe_user_turn({}, "i have a navy polo", turn=1)
        begin_rewrite_capture("x")
        assert detect_owned_purchase_claims("Just grab the navy polo.", states)
        assert rewrite_capture()["owned_purchase_claims"]

    def test_without_state_the_same_sentence_is_clean(self):
        """The point of the gate: "grab the polo" is a fine sentence on its own."""
        assert detect_owned_purchase_claims("Just grab the navy polo.", {}) == []
        assert detect_owned_purchase_claims("Just grab the navy polo.", None) == []


class TestRepeatQuestion:
    """A12/6c — the deterministic pass, because three prose attempts did not hold it.

    The measured, unfixed failure carried into this session: the rejection pack asks
    "What shoes are you working with?" on T3 and verbatim again on T4, with the
    prompt's BACKOFF RULE ("one ask, one rephrase max") in place the whole time.
    """

    _PRIOR = ["Navy blazer, dark denim. What shoes are you working with?"]

    def test_a_verbatim_repeat_is_cut(self):
        out = suppress_repeat_question("Good. What shoes are you working with?", self._PRIOR)
        assert out == "Good."

    def test_the_first_rephrase_is_allowed(self):
        """ "one ask, one REPHRASE max" — cutting the rephrase would enforce a rule
        nobody wrote, and the rephrase is often the one that gets an answer."""
        out = suppress_repeat_question("Good call. What shoes have you got?", self._PRIOR)
        assert "What shoes have you got?" in out

    def test_the_third_ask_on_one_topic_is_cut(self):
        prior = self._PRIOR + ["Right. What shoes have you got?"]
        out = suppress_repeat_question("Ok. Which shoes are we going with?", prior)
        assert out == "Ok."

    def test_a_new_question_is_untouched(self):
        out = suppress_repeat_question("Nice. What jacket do you have?", self._PRIOR)
        assert "What jacket do you have?" in out

    def test_a_repeat_that_is_the_whole_turn_is_kept(self):
        """Silence is worse than a repeated question, every time. Logged, not cut."""
        text = "What shoes are you working with?"
        assert suppress_repeat_question(text, self._PRIOR) == text

    def test_the_same_ask_in_different_words_is_one_topic(self):
        """The failure content-word keying cannot reach. "Walk me through what you've
        got" and "what are you working with" share ZERO words and are one request; a
        live rejection run made both one turn apart, plus a third variant."""
        prior = ["Perfect. Walk me through what you've got to work with."]
        assert suppress_repeat_question("Noted. So what are you working with?", prior) == "Noted."

    @pytest.mark.parametrize(
        "later",
        [
            "Noted. So what are you working with?",
            "Right. What have you got to work with?",
            "You haven't told me what you're wearing yet — walk me through it.",
            "Fair. What's in your closet for this?",
        ],
    )
    def test_every_observed_phrasing_collapses_to_one_topic(self, later):
        """All four were made by live runs within a turn or two of each other."""
        prior = ["Perfect. Walk me through what you've got to work with."]
        out = suppress_repeat_question(later, prior)
        assert out != later or out.count("?") == 0, out

    def test_a_different_ask_is_not_swept_into_the_topic(self):
        """The topic table is short and evidence-driven for this reason: a
        speculative entry suppresses a question she needed to ask."""
        prior = ["Perfect. Walk me through what you've got to work with."]
        out = suppress_repeat_question("Nice. What colours do you like?", prior)
        assert "What colours do you like?" in out

    def test_a_contentless_question_never_registers(self):
        """ "Yeah?" has no subject; keying it would suppress every short prompt."""
        assert suppress_repeat_question("Yeah?", ["Yeah?"]) == "Yeah?"

    def test_the_cut_lands_in_the_capture(self):
        begin_rewrite_capture("x")
        suppress_repeat_question("Good. What shoes are you working with?", self._PRIOR)
        assert rewrite_capture()["repeat_questions"] == ["What shoes are you working with?"]

    @pytest.mark.parametrize("args", [("", ["a?"]), (None, ["a?"]), ("text?", None), ("text?", [None, 3])])
    def test_junk_is_safe(self, args):
        out = suppress_repeat_question(*args)
        assert out == args[0]


class TestMirroringSection:
    def test_it_renders_on_every_coaching_turn(self):
        """Always-on, but CONDITIONAL — _CORE_SECTIONS is the cached prefix and moving
        content across that boundary changes turn-1 cache-write cost."""
        from controller.eura_persona import get_system_prompt
        from prompts.eura_coaching_system import _CORE_SECTIONS

        out = get_system_prompt("fashion_question", coaching_context={"transcript": "x", "modality": "voice"})
        assert "SAY IT BACK ONCE" in out
        assert "mirroring" not in _CORE_SECTIONS


class TestShortAckRepetition:
    """A12 — "Good." twice is how people talk.

    A live multi_occasion run failed its output gate on a repeated "Good." while
    every SENTENCE in it was distinct. Same over-reach as failing a stranded
    preposition: a gate that fires on correct behaviour gets waved through, and then
    it is worth less than no gate.
    """

    @pytest.mark.parametrize("ack", ["Good.", "Nice.", "Fair.", "Right.", "Got it.", "Anytime."])
    def test_a_short_acknowledgment_may_repeat(self, ack):
        assert detect_self_repetition(ack, [ack]) == []

    def test_a_repeated_ack_does_not_shield_a_repeated_sentence(self):
        out = detect_self_repetition("Good. That's the base.", ["Good. That's the base."])
        assert out == ["That's the base."]

    @pytest.mark.parametrize(
        "line",
        ["That's the base.", "Have a good one tonight.", "Navy blazer over dark denim."],
    )
    def test_a_real_sentence_still_fails(self, line):
        assert detect_self_repetition(line, [line]) == [line]


class TestUnassembledEndorsement:
    """A7's second criterion, which had no coverage at all.

    "Zero instances of Eura endorsing an outfit that was never assembled."
    `coach-old_money-warm-241bee5e` closes with "That dinner's going to go well"
    about a dinner she never dressed him for; a live run on this branch closed with
    "go enjoy both of them" while the wedding was still unresolved.
    """

    @pytest.mark.parametrize(
        "line",
        [
            "Nice — go enjoy both of them.",
            "You've got both sorted.",
            "That dinner's going to go well.",
            "You're all set for both.",
        ],
    )
    def test_it_fires_when_something_is_open(self, line):
        assert detect_unassembled_endorsement(line, ["wedding next month"])

    def test_nothing_open_means_nothing_to_flag(self):
        """The same sentence is CORRECT once both occasions are locked."""
        assert detect_unassembled_endorsement("Nice — go enjoy both of them.", []) == []
        assert detect_unassembled_endorsement("Nice — go enjoy both of them.", None) == []

    def test_naming_the_open_one_is_not_an_endorsement(self):
        """The required behaviour must not trip the gate that polices its absence."""
        line = "Wedding's still open whenever you want it. Have a good one tonight."
        assert detect_unassembled_endorsement(line, ["wedding next month"]) == []

    def test_a_single_occasion_send_off_is_untouched(self):
        assert detect_unassembled_endorsement("Have a good one tonight.", ["wedding"]) == []

    def test_it_lands_in_the_capture(self):
        begin_rewrite_capture("x")
        detect_unassembled_endorsement("Go enjoy both of them.", ["wedding"])
        assert rewrite_capture()["unassembled_endorsements"]

    @pytest.mark.parametrize("args", [("", ["w"]), (None, ["w"]), (3, ["w"])])
    def test_junk_is_safe(self, args):
        assert detect_unassembled_endorsement(*args) == []


class TestFloorPlainEndorsement:
    """A9, board #11 defect 1 and its board #14 correction.

    The model reaches for the plainer word: "That works for a funeral" endorsed cargos
    and a bomber and the superlative gate was silent, because it catches "perfect" and
    "exactly right".
    """

    _K = {"floor_occasion": True, "below_floor": True}

    @pytest.mark.parametrize(
        "text",
        ["That works for a funeral.", "It works, honestly.", "You're fine.", "No one will notice."],
    )
    def test_a_plain_endorsement_of_a_below_floor_outfit_fires(self, text):
        assert detect_unqualified_superlative(text, **self._K)

    def test_it_is_silent_when_the_outfit_is_not_below_floor(self):
        """ "That works" is a perfectly good sentence about a compliant outfit, and
        about most outfits on most occasions.

        CORRECTED 2026-08-26. The old docstring said "`below_floor` is the whole gate."
        IT IS NOT, and this test passed anyway because it picked the one sentence family
        that IS gated on it. `_PLAIN_ENDORSEMENT_RE` is added only when `below_floor`;
        `_UNQUALIFIED_SUPERLATIVE_RE` fires on ANY superlative at a floor occasion,
        compliant outfit or not.

        Third instance of the class CD named in board #34: a test whose chosen sentence
        makes the behaviour look right. The other two asserted that telling a grieving
        man his grandfather approved was correct output. This one is milder — it hides a
        GAP rather than a harm — but it is the reason the gap went unnoticed for rounds:
        the suite said the gate was conditional and it is half unconditional.

        Both halves are now asserted, so the property is documented as it actually is.
        """
        assert detect_unqualified_superlative("That works.", floor_occasion=True, below_floor=False) == []

    def test_a_SUPERLATIVE_fires_even_when_the_outfit_clears_the_floor(self):
        """THE HALF THE OLD DOCSTRING DENIED, and CD's owed item, now in the suite
        instead of only on the board.

        Confirmed on two independent live probes: `occasion_switch` T4 and a funeral
        turn about a charcoal suit — both outfits CLEAR their floor, both flagged.

        Whether that is right is a product question and not this round's: the module's
        own docstring frames A9 as "a below-floor outfit called ideal", which this is
        not. Asserted as the CURRENT behaviour so the next person sees the real shape
        rather than the shape the suite used to claim.
        """
        assert detect_unqualified_superlative("That's exactly right", floor_occasion=True, below_floor=False)

    def test_it_is_silent_off_a_floor_occasion(self):
        assert detect_unqualified_superlative("That works.", floor_occasion=False, below_floor=True) == []

    @pytest.mark.parametrize(
        "text",
        [
            "If not, what's your cleanest, darkest flannel? We can make it work.",
            "We can make this work.",
            "I can make it work with what you've got.",
        ],
    )
    def test_offering_to_make_it_work_is_not_an_endorsement(self, text):
        """It is the OPPOSITE — acknowledging a constraint and offering to work inside
        it, which is what A9 asks for. The first draft flagged this on the very run
        that proved the rest of the fix."""
        assert detect_unqualified_superlative(text, **self._K) == []

    def test_praising_a_compliant_recommendation_is_untouched(self):
        assert (
            detect_unqualified_superlative("Navy or charcoal would be perfect.", floor_occasion=True, below_floor=True)
            == []
        )


class TestNearRepeatQuestion:
    """Board #16 item 1. An exact-match check will never catch a stylist rephrasing
    herself, and rephrasing is the only way this failure appears in the wild.

    Live interview run, one turn apart, immediately after he answered:
      T2  "What else do you have besides the flannel — any plain tees, henleys,
           anything like that?"
      T3  "What else do you have up top besides the flannel — any plain tees or
           henleys?"
    """

    _PRIOR = "What else do you have besides the flannel — any plain tees, henleys, anything like that?"
    _REPHRASE = "What else do you have up top besides the flannel — any plain tees or henleys?"

    def test_the_rephrase_is_cut(self):
        assert suppress_repeat_question(f"Fair. {self._REPHRASE}", [self._PRIOR]) == "Fair."

    # ------------------------------------------------------------------
    # THE DELIBERATE FALSE-POSITIVE SET (board #16's design rule).
    #
    # Every detector written from a single observed string gets a set of CORRECT
    # English that resembles it, written at the same time. This one earned its keep
    # immediately: "What's the venue like?" / "What's the dress code like?" shared
    # {like, what's} and was cut, because the question SCAFFOLDING was being counted
    # as content. Two different questions collapsed by their frame, not their subject.
    # ------------------------------------------------------------------
    @pytest.mark.parametrize(
        "prior,later",
        [
            ("What shoes do you have?", "What jacket do you have?"),
            ("Do you want the navy or the charcoal?", "Do you want the boots or the sneakers?"),
            ("What's the venue like?", "What's the dress code like?"),
            ("What shoes do you have?", "What black shoes do you have?"),
            ("What colours do you like?", "What fabrics do you like?"),
            ("What's your office like, formal or relaxed?", "What are you pairing it with?"),
        ],
    )
    def test_a_different_question_survives(self, prior, later):
        assert later in suppress_repeat_question(f"Right. {later}", [prior])

    def test_a_single_content_word_ask_is_never_a_near_repeat(self):
        """ "What shoes?" and "What BLACK shoes?" share {shoes} at ratio 1.0. The
        two-shared-word floor is what stops every one-word ask colliding."""
        assert "black shoes" in suppress_repeat_question(
            "Right. What black shoes do you have?", ["What shoes do you have?"]
        )


class TestThirdPersonLeak:
    """Board #16 item 4. `voice_mode` is reasoning ADDRESSED TO Eura and refers to the
    user in the third person throughout — so the model had a third-person register to
    imitate, and did:

      "They're planning tomorrow's outfit, not wearing it yet — nothing to see."

    He is standing right there. Conditional section, so the cached core is untouched.
    """

    def _prompt(self):
        from controller.eura_persona import get_system_prompt

        return get_system_prompt("fashion_question", coaching_context={"transcript": "x", "modality": "voice"})

    def test_the_rule_renders_on_a_voice_turn(self):
        out = self._prompt()
        assert "YOU ALWAYS SPEAK TO THEM AS" in out
        assert "Deciding is silent" in out

    def test_the_observed_leak_is_named_as_the_wrong_example(self):
        assert "They're planning tomorrow's outfit" in self._prompt()

    def test_the_cached_core_is_untouched(self):
        """`voice_mode` is conditional. If this ever moves into _CORE_SECTIONS the
        cache hash changes and that is a named blocker, not a side effect."""
        from prompts.eura_coaching_system import _CORE_SECTIONS

        assert "voice_mode" not in _CORE_SECTIONS


class TestAsksForRecap:
    """The discriminator between a recap and a recitation. The same sentence is
    correct or wrong depending on who asked for it, so this is what licenses one."""

    @pytest.mark.parametrize(
        "text",
        [
            "ok lock it in",
            "what should i wear",
            "so what is the actual outfit",
            "ok so what's the actual outfit",
            "give me the final look",
            "what's the fit",
            "sum it up",
            "can you recap that",
        ],
    )
    def test_a_request_for_the_outfit_licenses_a_recap(self, text):
        assert asks_for_recap(text)

    # ------------------------------------------------------------------
    # DELIBERATE FALSE-POSITIVE SET. A false positive here suppresses nothing —
    # it LICENSES a recitation, which is the failure this is meant to stop. The
    # asymmetry is why the pattern is narrow.
    # ------------------------------------------------------------------
    @pytest.mark.parametrize(
        "text",
        [
            "nah the crewneck feels like im playing dress up. not wearing that",
            "what about shoes",
            "ok that could work",
            "i don't have the grey sweater anymore",
            "thanks",
            "what colours do you like",
            "i'm not into charcoal trousers",
            "how should a blazer fit in the shoulder",
            "is there a rule for when to tuck",
        ],
    )
    def test_an_ordinary_turn_does_not(self, text):
        assert not asks_for_recap(text)


@pytest.fixture
def _cutting(monkeypatch):
    """W5 — opt back into the DELETION.

    `suppress_restatement` is detect-only by default now: it records the cut and ships the text
    unchanged, because five accreted exemptions and two measured content-losses say it is not
    ready to run unsupervised. These tests are about the CUT itself, so they arm it explicitly
    rather than being re-pinned to the new behaviour — the deletion logic still has to be correct
    for the day the flag goes back on.
    """
    monkeypatch.setenv("EURA_SUPPRESS_RESTATEMENT", "1")


class TestRestatement:
    """Board #20. Three consecutive turns restating the same outfit in near-identical
    words, on turns where he had said something DIFFERENT each time."""

    _PRIOR = ["Go darkest, most solid flannel you've got, tucked in, sleeves down, and your cleanest boots."]
    _AGAIN = (
        "Fair. Darkest, most solid flannel you've got, tucked in, sleeves down, "
        "cleanest boots. That's your interview outfit."
    )

    def test_an_unasked_restatement_is_cut(self, _cutting):
        out = suppress_restatement(self._AGAIN, self._PRIOR)
        assert "flannel" not in out
        assert "Fair." in out

    def test_a_recap_he_asked_for_is_untouched(self):
        """A5 REQUIRES this on a lock-in. Suppressing it would re-break the thing this
        branch fixed."""
        out = suppress_restatement(self._AGAIN, self._PRIOR, recap_requested=True)
        assert out == self._AGAIN

    def test_a_whole_turn_restatement_is_kept_and_reported(self):
        """Emptying it trips A5's floor into emitting a recap — the very sentence being
        removed. Reported; the prompt section is what changes it."""
        begin_rewrite_capture("x")
        only = "Darkest flannel you've got, tucked, sleeves down, cleanest boots."
        assert suppress_restatement(only, self._PRIOR) == only
        assert rewrite_capture()["restatements"]

    def test_it_lands_in_the_capture_when_cut(self):
        begin_rewrite_capture("x")
        suppress_restatement(self._AGAIN, self._PRIOR)
        assert rewrite_capture()["restatements"]

    # ------------------------------------------------------------------
    # DELIBERATE FALSE-POSITIVE SET, written with the detector.
    # ------------------------------------------------------------------
    @pytest.mark.parametrize(
        "later",
        [
            # ONE garment is an answer about a slot — exactly what she should do.
            "Your cleanest boots — brown if you've got them.",
            "Brown, not black — warmer against the flannel.",
            # A genuinely different outfit is not a restatement.
            "Navy blazer, grey trousers, white oxford.",
            # A short confirmation names nothing.
            "Good — that's Monday.",
            # Two garments, but a new pairing rather than the same one back.
            "Swap the boots for clean white sneakers and keep the tee underneath.",
        ],
    )
    def test_correct_turns_survive(self, later):
        assert suppress_restatement(later, self._PRIOR) == later

    def test_nothing_prior_means_nothing_to_repeat(self):
        assert suppress_restatement(self._AGAIN, []) == self._AGAIN

    @pytest.mark.parametrize("args", [("", ["a"]), (None, ["a"]), ("x", None), ("x", [None, 3])])
    def test_junk_is_safe(self, args):
        assert suppress_restatement(*args) == args[0]


class TestAlreadyStatedSection:
    def _prompt(self, **ctx):
        from controller.eura_persona import get_system_prompt

        return get_system_prompt("fashion_question", coaching_context={"transcript": "x", "modality": "voice", **ctx})

    def test_it_fires_once_the_outfit_is_on_the_table(self):
        assert "ALREADY GIVEN HIM THIS OUTFIT" in self._prompt(outfit_already_stated=True)

    def test_it_is_silent_on_a_recap_ask(self):
        """Both halves of the gate are required — without the second it would fire on
        the lock-in turn and suppress the recap A5 exists to produce."""
        out = self._prompt(outfit_already_stated=True, recap_requested=True)
        assert "ALREADY GIVEN HIM THIS OUTFIT" not in out

    def test_it_is_silent_before_any_outfit_exists(self):
        assert "ALREADY GIVEN HIM THIS OUTFIT" not in self._prompt()

    def test_the_section_caps_back_to_back_recitations(self):
        """A recap ASK does not license an unlimited number of recaps. The rejection
        pack asks for the outfit on two consecutive turns and she gave the full list
        both times, verbatim, about one run in two."""
        out = self._prompt(outfit_already_stated=True, recap_requested=True)
        assert "ONCE" in out or "turn before this one" in self._prompt(outfit_already_stated=True)


class TestRecapLicenceIsSpentAfterOneTurn:
    """`_outfit_stated_turns` — (stated at all, stated on the immediately preceding
    turn). The second flag is what stops a licensed recap duplicating the licensed
    recap one turn earlier."""

    def _ctrl(self, history):
        from controller.eura_controller import EuraController

        c = EuraController.__new__(EuraController)
        c.state = type("S", (), {"conversation_history": history, "session_id": "s"})()
        return c

    def test_a_recap_last_turn_spends_the_licence(self):
        c = self._ctrl([{"mira": "Navy trousers, white oxford, dark leather shoes."}])
        assert c._outfit_stated_turns() == (True, True)

    def test_a_slot_answer_since_then_restores_it(self):
        """ "Brown, not black" names ONE garment — an answer about a slot, not a recap.
        A real recap two turns later is legitimate again."""
        c = self._ctrl([{"mira": "Navy trousers, white oxford, dark shoes."}, {"mira": "Brown, not black."}])
        assert c._outfit_stated_turns() == (True, False)

    def test_no_outfit_yet_means_no_licence_spent(self):
        c = self._ctrl([{"mira": "What shoes do you have?"}])
        assert c._outfit_stated_turns() == (False, False)

    def test_it_never_raises_on_junk_history(self):
        for h in ([], [{}], [{"mira": None}], [{"nope": 1}]):
            assert self._ctrl(h)._outfit_stated_turns() == (False, False)


class TestQuotedPhraseIsOffLimits:
    """Board #22 blocker 1. A cut fired INSIDE a quotation, the surrounding sentence
    stayed grammatical, the validity check saw nothing, `validity_fires` was 0 and
    `malformed_out` was null — and the user heard a mangled quotation.

    The check was testing the sentence; the damage was inside a span the sentence does
    not depend on. No grammatical test can catch that.
    """

    _QUOTED = 'Both do the "looks considered without looking like you tried" thing ALD built its name on.'

    def test_a_cut_inside_a_quotation_is_refused(self):
        from controller.response_rewriter import scrub_phrase_tics

        assert scrub_phrase_tics(self._QUOTED) == self._QUOTED

    def test_the_same_phrase_unquoted_is_still_scrubbed(self):
        """The control. Refusing inside quotes must not disable the pattern."""
        from controller.response_rewriter import scrub_phrase_tics

        out = scrub_phrase_tics("You want to look sharp but not like you're trying too hard.")
        assert "trying too hard" not in out.lower()

    @pytest.mark.parametrize(
        "text",
        ['Both do the "looks considered " thing.', "He calls it the \u2018quiet luxury \u2019 look."],
    )
    def test_whitespace_against_a_closing_quote_is_an_artifact(self, text):
        """Nobody writes `considered "`. It is the only surface signal that something
        inside the quotation was deleted."""
        from controller.response_rewriter import _is_malformed

        assert _is_malformed(text) == "punct_artifact"

    def test_a_straight_apostrophe_is_deliberately_not_covered(self):
        """THE LIMIT, WRITTEN DOWN. `\s"` and `\s\u2019` are unambiguous because the
        opening forms differ (`"` is paired by position, `\u2018` by codepoint). The
        ASCII `'` is the SAME character opening and closing, so `\s'` matches every
        legitimate opening single quote — `the 'quiet luxury' look` — and the detector
        would fire on correct English, which is the exact class CD's design rule was
        written about. The gap is real and stays open; the model writes curly quotes.
        """
        from controller.response_rewriter import _is_malformed

        assert _is_malformed("He calls it the 'quiet luxury ' look.") is None
        assert _is_malformed("He calls it the 'quiet luxury' look.") is None


class TestSpokenCameraDecline:
    """Board #22 blocker 2. `camera_declined` was set in exactly ONE place — a UI event
    the phone reports. Nothing read the user's words, so a plain-English refusal left
    the flag False all session and she invited again two turns later."""

    @pytest.mark.parametrize(
        "text",
        [
            "nah im not turning the camera on. just tell me what works",
            "i'm not doing a photoshoot, just tell me what works",
            "no camera",
            "camera stays off",
            "no pics please",
            "i'd rather not do a photo",
        ],
    )
    def test_a_spoken_refusal_is_a_decline(self, text):
        assert declines_camera(text)

    # DELIBERATE FALSE-POSITIVE SET. A false positive silences the camera for a whole
    # session, and the camera is how she gets the read that beats a chatbot.
    @pytest.mark.parametrize(
        "text",
        [
            "show me what you have",
            "can you show me the navy one",
            "i can show you later",
            "what should i wear",
            "i'm not dressed yet",
            "no watch, no jewellery",
            "take a look at the boots",
            "i'm not into charcoal trousers",
        ],
    )
    def test_an_ordinary_turn_is_not_a_decline(self, text):
        assert not declines_camera(text)

    def test_a_suppressed_invite_takes_its_sentence_with_it(self):
        """Stripping the marker alone leaves the ask standing as text with no camera
        behind it — the "ask into a void" the miss-logger already warns about."""
        out = cut_camera_invite(
            "You've got a solid fit: grey henley, black jeans, Chelsea boots. Want to show me how it's sitting?"
        )
        assert "show me" not in out
        assert "grey henley" in out

    def test_an_invite_that_is_the_whole_turn_is_kept(self):
        """Silence is worse than a suppressed-but-spoken invite — the same rule the
        repeat-question and restatement passes follow."""
        text = "Show me what you have on."
        assert cut_camera_invite(text) == text

    def test_a_reply_with_no_invite_is_untouched(self):
        text = "Navy blazer over dark denim. Clean shoes."
        assert cut_camera_invite(text) == text
