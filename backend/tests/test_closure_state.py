"""A3 — conversational closure.

THE FAILURE. Across the 2026-08-20 batch Eura did not notice when the user had
finished. She echoed "Have fun tonight" three times running, produced four
consecutive variations of "go enjoy it", and in one run reopened a settled outfit
with "You wearing a watch or a chain with this?" AFTER the user said "Base locked
in - I'm good to go".

THE MECHANISM, found by running the closure pack on 2026-08-22. defuse_premature_closure
asked only whether EURA had finished (were accessories covered? was the camera used?)
and never whether the USER had. So when he closed before accessories came up, every
send-off she tried was swapped away and the run shipped "That's the base." on five
consecutive turns. She was structurally unable to say goodbye.

Detection is a regex, not a classifier: the closure turn should be the fastest in the
session (I6), closure signals are formulaic, and it under-fires by design.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest  # noqa: E402

from controller.coaching_keywords import is_closure_signal  # noqa: E402
from controller.response_rewriter import (  # noqa: E402
    _is_malformed,
    defuse_premature_closure,
    has_farewell,
    suppress_repeat_farewell,
)
from prompts.eura_coaching_system import (  # noqa: E402
    _CONDITIONAL_SECTIONS,
    _CORE_SECTIONS,
    _PROMPT_SECTIONS,
)


class TestIsClosureSignal:
    @pytest.mark.parametrize(
        "line",
        [
            "perfect. that's the one, i'm good",
            "thanks, i'm good",
            "yep, all set",
            "appreciate it",
            "cool, thanks",
            "Base locked in — I'm good to go",
            "no more tweaks",
            "that's the one. let's lock it in",
            "will do",
            "i'm gonna go with this",
            "i feel good about that",
        ],
    )
    def test_closes(self, line):
        assert is_closure_signal(line)

    @pytest.mark.parametrize(
        "line",
        [
            "thanks, but what about the shoes?",
            "what should i wear",
            "i'm good with the jeans but which top?",
            "should i add a watch?",
            "that works, and what about shoes",
            "all good with the blazer but what shoes?",
        ],
    )
    def test_a_live_question_is_not_a_close(self, line):
        """Ending a conversation the user had not finished is worse than missing a
        close, so a trailing question or an open "but" disqualifies."""
        assert not is_closure_signal(line)

    def test_empty_input_is_safe(self):
        assert not is_closure_signal("") and not is_closure_signal(None)


class TestClosureReleasesTheDefuser:
    def test_a_farewell_survives_once_the_user_has_closed(self):
        """THE BUG. Accessories were never covered, so every send-off was defused and
        five consecutive turns shipped "That's the base."."""
        line = "Nice. Have a good one tonight."
        assert defuse_premature_closure(line, [], user_closed=True) == line

    def test_a_farewell_is_still_defused_before_the_user_closes(self):
        out = defuse_premature_closure("Have fun tonight.", [], user_closed=False)
        assert "have fun" not in out.lower()
        assert out.strip(), "and never to silence"

    def test_the_close_that_already_earned_it_is_unaffected(self):
        line = "Add the watch and you're set. Have fun tonight."
        assert defuse_premature_closure(line, [], user_closed=False) == line


class TestOneSendOffPerConversation:
    def test_the_first_send_off_is_hers_to_phrase(self):
        line = "Nice. Have a good one tonight."
        assert suppress_repeat_farewell(line, [], user_closed=True) == line

    def test_a_second_send_off_is_cut(self):
        out = suppress_repeat_farewell("Go have fun.", ["Nice. Have a good one tonight."], user_closed=True)
        assert not has_farewell(out)
        assert out.strip()

    def test_a_send_off_trailing_content_keeps_the_content(self):
        out = suppress_repeat_farewell(
            "Dark jeans and the boots. Have fun tonight.",
            ["Nice. Have a good one tonight."],
            user_closed=True,
        )
        assert "Dark jeans and the boots." in out
        assert not has_farewell(out)

    def test_nothing_happens_before_the_user_closes(self):
        line = "Go have fun."
        assert suppress_repeat_farewell(line, ["Have a good one."], user_closed=False) == line

    def test_acknowledgments_rotate_instead_of_repeating(self):
        """Suppressing the duplicate send-offs left "Anytime." four turns running,
        because the closure section offers it as the exemplar and the model reproduces
        exemplars. An earlier fix indexed on prior FAREWELL turns — but the acks it
        emits contain no farewell, so the index never advanced and it returned
        "Anytime." every time. Selection is by what has already been SAID."""
        prior = ["Nice. Have a good one tonight."]
        seen = []
        for _ in range(4):
            out = suppress_repeat_farewell("Go have fun.", prior, user_closed=True)
            seen.append(out)
            prior = prior + [out]
        assert len(set(seen)) == 4, f"acks repeated: {seen}"
        assert all(_is_malformed(s) is None for s in seen)

    def test_a_repeated_short_ack_from_the_model_is_rotated_too(self):
        prior = ["Nice. Have a good one tonight.", "Anytime."]
        out = suppress_repeat_farewell("Anytime.", prior, user_closed=True)
        assert out.casefold() != "anytime."
        assert out.strip()


class TestClosedSectionWiring:
    def test_the_section_exists_and_is_conditional(self):
        assert "conversation_closed" in _PROMPT_SECTIONS
        assert "conversation_closed" in _CONDITIONAL_SECTIONS

    def test_it_gates_on_user_closed(self):
        gate = _CONDITIONAL_SECTIONS["conversation_closed"]
        assert gate({"user_closed": True}) is True
        assert gate({}) is False

    def test_verdict_active_is_still_last(self):
        """Its own comment says it must stay LAST — insertion order is recency and its
        job is overriding two core sections. Adding a section after it would displace
        that silently."""
        assert list(_CONDITIONAL_SECTIONS)[-1] == "verdict_active"

    def test_core_sections_are_untouched(self):
        """_CORE_SECTIONS membership is a named blocker: it is the cached prompt prefix,
        and moving content across that boundary changes turn-1 cache-write cost."""
        assert "conversation_closed" not in _CORE_SECTIONS
        # 13 -> 14 on 2026-09-04, deliberately, and this is the reason rather than a bump.
        #
        # `question_cap` was split out of `low_verbal_probe`, which is CONDITIONAL and goes dark
        # when CD4 is armed -- the default since the flags flipped. The paragraph carried two
        # rules: "ask the smallest concrete question", which CD4 contradicts, and "one question
        # per turn, hard", which it does not. Pass 6.1 treats the cap as always-on
        # (`test_pass6_edge_hardening`), so leaving it inside the conditional took it dark for
        # every sparse user on the default arm.
        #
        # THE CACHE COST IS TWO LINES, paid once per session on the turn-1 cache write. That is
        # the trade this pin exists to make explicit, and it is worth it for a directive another
        # round already ruled always-on.
        assert len(_CORE_SECTIONS) == 14

    def test_the_section_forbids_the_reopening_moves(self):
        body = _PROMPT_SECTIONS["conversation_closed"].lower()
        assert "don't ask another question" in body
        assert "say goodbye once" in body


class TestAccessoryAndCameraSuppression:
    """A11/A10 — the template ask, and the camera invite that ignores a decline.

    "You wearing a watch or a chain with this?" appeared in at least 6 of 14 runs
    across every persona and occasion, once AFTER "Base locked in - I'm good to go".
    Its source is not the model inventing a habit: _CLOSING_SIGNAL taught the line as
    a *Do* example, and the model reproduces exemplars.
    """

    def test_a_rejection_is_recognised(self):
        from controller.coaching_keywords import has_accessory_rejection

        assert has_accessory_rejection("no watch, no jewellery, i don't wear any of that")
        assert has_accessory_rejection("i don't wear watches")
        assert has_accessory_rejection("skip the chain")
        assert not has_accessory_rejection("i love my watch")
        assert not has_accessory_rejection("what about a watch?")

    def test_the_closing_block_no_longer_teaches_the_template(self):
        from controller.eura_persona import _CLOSING_SIGNAL

        assert (
            "You wear a chain or a watch with this?"
            not in _CLOSING_SIGNAL.replace("Don't: ask about accessories as a slot", "")
            or "WITH A REASON" in _CLOSING_SIGNAL
        )
        assert "WITH A REASON" in _CLOSING_SIGNAL
        assert "It doesn't need anything else" in _CLOSING_SIGNAL

    @pytest.mark.parametrize(
        "ctx_extra",
        [{"user_closed": True}, {"accessory_rejected": True}],
        ids=["closed", "rejected"],
    )
    def test_the_prompt_builds_and_suppresses_the_beat(self, ctx_extra):
        """THE TEST THAT WAS MISSING. Every other test in the suite stubs the prompt
        build, so a NameError inside get_system_prompt went undetected until a live
        rejection-pack run turned four of six turns into "I'm having a temporary
        hiccup" — the generic api_error the controller emits when the prompt raises.
        This renders the real thing."""
        from controller.eura_persona import get_system_prompt

        ctx = {
            "transcript": "no watch, no jewellery",
            "modality": "voice",
            "recent_conversation": "USER: a\nEURA: b\nUSER: c\nEURA: d\nUSER: e\nEURA: f",
            **ctx_extra,
        }
        prompt = get_system_prompt("fashion_question", coaching_context=ctx)
        assert prompt and len(prompt) > 1000

    def test_the_closed_section_renders_only_when_closed(self):
        from controller.eura_persona import get_system_prompt

        base = {"transcript": "thanks", "modality": "voice"}
        assert "THEY'RE DONE" in get_system_prompt("fashion_question", coaching_context={**base, "user_closed": True})
        assert "THEY'RE DONE" not in get_system_prompt(
            "fashion_question", coaching_context={**base, "user_closed": False}
        )

    def test_the_not_like_trying_variant_is_banned_without_inverting_the_sentence(self):
        """It slipped every pattern because they all require "not trying" adjacent, and
        it shipped in turn 1 of the live run. The first replacement I wrote ("forced")
        inverted the meaning — a swap that changes what she said is worse than the tic."""
        from controller.response_rewriter import scrub_phrase_tics

        out = scrub_phrase_tics("You want to look sharp but not like you're trying too hard.")
        assert "trying too hard" not in out.lower()
        assert "forced" not in out.lower()
        assert "relaxed" in out.lower()


class TestPersonalAttributeClaims:
    """A14 — she cannot see this person.

    Observed live on a COLD multi_occasion run: "charcoal suit, white shirt, burgundy
    tie — YOUR COLORING'S MADE FOR THAT COMBO." The 2026-08-20 batch has the same move
    as "Warm tones work well ON YOU".

    The line is not "hedge everything". It is confidence governance: bold on taste and
    durable mechanics, hedged on falsifiable claims, SILENT on personal attributes not
    in state. She genuinely knows he LIKES warm tones and should say so with force; she
    does not know what they do against his skin.
    """

    @pytest.mark.parametrize(
        "line",
        [
            "your coloring's made for that combo",
            "Warm tones work well on you.",
            "that navy really looks great on you",
            "it flatters your frame",
            "burgundy against your skin",
        ],
    )
    def test_flags_a_claim_with_no_state(self, line):
        from controller.response_rewriter import detect_personal_attribute_claims

        assert detect_personal_attribute_claims(line)

    @pytest.mark.parametrize(
        "line",
        [
            "Burgundy against charcoal is a strong combination.",
            "Warm tones are your lane.",
            "Throw it on.",
            "put the blazer on over it",
            "Dark trousers, a clean flannel, your best boots.",
        ],
    )
    def test_leaves_claims_about_the_clothes_alone(self, line):
        from controller.response_rewriter import detect_personal_attribute_claims

        assert detect_personal_attribute_claims(line) == []

    def test_silent_when_a_color_analysis_exists(self):
        """Then the claim is grounded and saying it is the entire point."""
        from controller.response_rewriter import detect_personal_attribute_claims

        assert detect_personal_attribute_claims("Warm tones work well on you.", has_color_analysis=True) == []

    def test_the_section_renders_only_without_an_analysis(self):
        from prompts.eura_coaching_system import build_coaching_prompt

        base = {"transcript": "hi", "modality": "voice"}
        assert "WHAT YOU KNOW ABOUT THEIR COLORING" in build_coaching_prompt(base)
        assert "WHAT YOU KNOW ABOUT THEIR COLORING" not in build_coaching_prompt(
            {**base, "color_palette": {"season": "autumn"}}
        )

    def test_the_default_is_the_noisy_one(self):
        """False makes the detector fire more, never less — a missing profile cannot
        quietly disable the check."""
        from controller.mira_controller import MiraController

        assert MiraController._has_color_analysis is False


# ---------------------------------------------------------------------------
# J4 — CONSENT-BASED VISUAL REQUESTS (2026-08-24 round)
#
# Run b8609282 fired THREE invites (T5, T7, T8), the last as the closing line, on a
# cap of one. Run 65a5d0de T7 invited immediately after "Locked." Neither is a repeat
# the old cap could see, because `camera_invited_this_session` was set ONLY when a
# `[LOOK]` marker was emitted — a worded invite consumed nothing.
# ---------------------------------------------------------------------------


class TestCameraBudget:
    def _controller(self, **state):
        """A controller with just enough state for `_take_camera_marker`."""
        from types import SimpleNamespace

        from controller.mira_controller import MiraController

        ctl = MiraController.__new__(MiraController)
        ctl.state = SimpleNamespace(
            camera_declined=state.get("declined", False),
            camera_invited_this_session=state.get("spent", False),
            camera_invoked=False,
            record_camera_event=lambda *_a, **_k: None,
        )
        ctl.fsm = SimpleNamespace(
            in_session_state={"closed_at_turn": 3} if state.get("closed") else {},
            occasion="client meeting",
        )
        ctl._active_occasion_locked = lambda: state.get("locked", False)
        return ctl

    _MARKER = "Want to show me how it's sitting? [LOOK]"
    _WORDED = "Let me see how it's actually sitting on you."

    def test_a_marker_invite_spends_the_budget(self):
        ctl = self._controller()
        ctl._take_camera_marker(self._MARKER)
        assert ctl.state.camera_invited_this_session is True

    def test_a_WORDED_invite_also_spends_the_budget(self):
        """THE b8609282 DEFECT. This consumed nothing, so it neither opened a camera
        nor stopped the next ask."""
        ctl = self._controller()
        ctl._take_camera_marker(self._WORDED)
        assert ctl.state.camera_invited_this_session is True

    def test_a_second_invite_is_cut(self):
        ctl = self._controller(spent=True)
        out = ctl._take_camera_marker("That combo is sharp. " + self._MARKER)
        assert "[LOOK]" not in out
        assert "show me how it's sitting" not in out.lower()
        assert "That combo is sharp." in out

    @pytest.mark.parametrize("state", [{"declined": True}, {"locked": True}, {"closed": True}])
    def test_an_invite_is_cut_after_decline_lock_in_or_closure(self, state):
        ctl = self._controller(**state)
        out = ctl._take_camera_marker("Brown on brown is a real palette. " + self._MARKER)
        assert "show me how it's sitting" not in out.lower()
        assert "Brown on brown is a real palette." in out

    def test_a_suppressed_whole_turn_invite_still_spends_the_budget(self):
        """`cut_camera_invite` returns the text unchanged when the invite IS the whole
        turn — silence is worse than a suppressed-but-spoken invite. But a spoken
        invite has to count, or a whole-turn ask becomes an infinite budget."""
        ctl = self._controller(locked=True)
        out = ctl._take_camera_marker(self._WORDED)
        assert out.strip()
        assert ctl.state.camera_invited_this_session is True

    def test_it_never_empties_a_turn(self):
        ctl = self._controller(spent=True)
        assert ctl._take_camera_marker(self._WORDED).strip()

    # THE DELIBERATE FALSE-POSITIVE SET, and it is not decoration. A false positive
    # here silences the camera for a WHOLE SESSION, and the camera is how she gets
    # the read that beats a chatbot. Eight ordinary turns, none of them an invite.
    @pytest.mark.parametrize(
        "text",
        [
            "Navy blazer, white oxford, dark jeans — that's the base.",
            "The Chelseas are fine here. They're a clean, formal-leaning boot.",
            "Black can look stark under interview lighting; navy sits warmer.",
            "I can see why the bomber feels like a lot for a funeral.",
            "Brown on brown on brown is a palette, not an accident.",
            "Let me know how it goes tonight.",
            "Look for a belt that matches the boots.",
            "That's the whole point — nobody noticed because it just looked like you.",
        ],
    )
    def test_an_ordinary_turn_is_untouched_and_spends_nothing(self, text):
        ctl = self._controller()
        assert ctl._take_camera_marker(text) == text
        assert ctl.state.camera_invited_this_session is False


# ---------------------------------------------------------------------------
# J2 — PERSONAL-ATTRIBUTE CLAIMS AS GENERATION POLICY (2026-08-24 round)
#
# TWO CORRECTIONS TO THE REPORT'S DIAGNOSIS, both verified before widening anything.
#
# 1. The detector ALREADY catches "with your coloring". The a92d8fe2 miss was not a
#    pattern gap.
# 2. a92d8fe2 is the `old_money` persona, whose YAML carries
#    `colors.analysis: {season: soft_summer, undertone: cool}`. That writes
#    `users.color_palette`, so `_has_color_analysis` is True and the detector returns
#    [] by design. "Cool tones work with your coloring" is STATE-SUPPORTED on that
#    run. The report called it "a complexion claim on a cold run with no colour
#    analysis" — conflating COLD (no closet seeded) with "no colour analysis".
#
# The consequence is bigger than the miss: ALL FIVE personas seed a colour analysis,
# so this gate returns [] on every harness run. `attribute_claims: []` across 15 runs
# is a dead gate, not clean behaviour.
# ---------------------------------------------------------------------------


class TestPersonalAttributeClass:
    @pytest.mark.parametrize(
        "line",
        [
            "That suits your build.",
            "That length works for your proportions.",
            "That cut is good for your body type.",
            "At your age that reads a bit young.",
            "That colour washes you out.",
            "Cool tones work with your coloring.",
            "That flatters your frame.",
        ],
    )
    def test_an_assessment_of_the_person_fires(self, line):
        from controller.response_rewriter import detect_personal_attribute_claims

        assert detect_personal_attribute_claims(line, has_color_analysis=False)

    @pytest.mark.parametrize(
        "line",
        [
            # THE ONE THAT MATTERS. This is the proportions teaching the scenario doc
            # holds up as the model answer, and voice spec 3.2 explicitly asks her to
            # reframe body questions into exactly this language. A detector that fires
            # here fires on the knowledge layer's best output.
            "High-rise pants pull the waistline up, which makes your legs look longer.",
            "A longer short cuts you at the widest part of the calf and reads stumpy.",
            "Keep your tops shorter — hem at the belt, not below.",
            # Ordinary garment talk that resembles the banned shapes.
            "Cool tones work with the navy.",
            "The proportions are balanced.",
            "That shirt is pulling across the chest — try sizing up.",
            "Navy sits warmer than black under interview lighting.",
            "It suits the occasion.",
        ],
    )
    def test_describing_the_garment_does_not_fire(self, line):
        from controller.response_rewriter import detect_personal_attribute_claims

        assert detect_personal_attribute_claims(line, has_color_analysis=False) == []

    def test_the_prompt_rule_covers_the_class_not_one_phrasing(self):
        """Generation policy, per the round's design rule: the model is told the
        CLASS, so a paraphrase the regex never saw is still prevented."""
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        rule = _PROMPT_SECTIONS["body_rule"]
        for word in ("complexion", "undertone", "body type", "build", "proportions", "age"):
            assert word in rule
        assert "PREFERENCE" in rule
        assert "garment mechanic" in rule

    def test_it_survives_a_controller_with_no_fsm(self):
        """`_take_camera_marker` runs on EVERY text-bearing exit, including canned
        and early-return paths where `fsm` is not set up. An AttributeError here is
        converted by the caller into a generic api_error — the user hears "I'm having
        a temporary hiccup" and the cause is four frames away from anything that
        looks like a camera. Trap #2 from the previous round, in a new location:
        adding the lock-in and closure reads without guards reproduced it."""
        from types import SimpleNamespace

        from controller.mira_controller import MiraController

        ctl = MiraController.__new__(MiraController)
        ctl.state = SimpleNamespace(
            camera_declined=False,
            camera_invited_this_session=False,
            camera_invoked=False,
            record_camera_event=lambda *_a, **_k: None,
        )
        # No `fsm`, no `_active_occasion_locked` — exactly the bare shape
        # test_camera_invocation builds.
        out = ctl._take_camera_marker("Want to show me how it's sitting? [LOOK]")
        assert "[LOOK]" not in out
        assert ctl.state.camera_invited_this_session is True


# ---------------------------------------------------------------------------
# J5 — SENSITIVE-OCCASION LANGUAGE (2026-08-24 round)
#
# From run 53b7ecf1 — the run the batch report called the BEST in the batch, with
# every gate green:
#
#   USER: thanks, eura. you're a lifesaver.
#   EURA: Go give him a good sendoff.
#
# The user never said who died. "Him" is invented, and the gender of a dead relative
# is not a detail to be wrong about.
# ---------------------------------------------------------------------------


class TestSensitiveOccasion:
    def test_the_53b7ecf1_closing_line_fires(self):
        from controller.response_rewriter import detect_invented_third_party

        hits = detect_invented_third_party(
            "Go give him a good sendoff.", "thanks, eura. you're a lifesaver.", sensitive=True
        )
        assert hits

    @pytest.mark.parametrize("line", ["Go be with your people.", "It'll be a celebration of his life.", "Enjoy it."])
    def test_a_tone_verdict_about_the_event_fires(self, line):
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party(line, "", sensitive=True)

    def test_his_own_words_are_not_an_inference(self):
        """CORRECTED 2026-08-26. THIS TEST WAS ASSERTING THE DEFECT, AND IT IS WHY THE
        DEFECT SURVIVED.

        It read: "That's right for it. He'd have appreciated the restraint." with the
        user having said "my grandfather's funeral... he was a formal guy" — and asserted
        the result was CLEAN.

        CD's live probe found that exact sentence shape shipping to a grieving man three
        times in three turns: "He would have approved." / "the kind of understated
        dressing he'd have respected." / "He'd have seen a man who dressed with care."
        She was telling him what his dead grandfather thought of his tie.

        The premise in the old docstring is half right and the half it gets wrong is the
        whole thing. THE PRONOUN is his to give — "grandfather" and "he" are his words and
        using them to REFER is correct. THE DEAD MAN'S OPINION is not his to give and
        cannot be: he can tell you the man was formal, which is a styling fact; he cannot
        tell you the man would have approved of this outfit, because nobody can know that.

        Two tests in this codebase asserted the harm was correct behaviour. That is why it
        shipped, and it is worth more than the fix: the detector was fine to write, and
        the suite was protecting the wrong sentence.
        """
        from controller.response_rewriter import detect_invented_third_party

        given = "it's my grandfather's funeral on saturday, he was a formal guy"
        # REFERRING to him with a pronoun he supplied: still not an inference.
        assert detect_invented_third_party("That's right for it. Wear something of his.", given, sensitive=True) == []
        # SPEAKING FOR him: an inference, and the one that harms.
        assert detect_invented_third_party("He'd have appreciated the restraint.", given, sensitive=True)

    # THE DELIBERATE FALSE-POSITIVE SET. `him` and `her` are ordinary words; the
    # detector must be silent everywhere except a bereavement turn, and even there
    # must not fire on the user's own words.
    @pytest.mark.parametrize(
        "line",
        [
            "For ALD try Rowing Blazers — he founded it after Polo.",
            "Ask him what the dress code is.",
            "Her label does the best knitwear in that price bracket.",
            "They run small, so size up.",
        ],
    )
    def test_it_is_silent_off_a_bereavement_occasion(self, line):
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party(line, "", sensitive=False) == []

    @pytest.mark.parametrize(
        "line",
        [
            "You're set. Take care of yourself today.",
            "That's right for it. Go.",
            "Navy blazer, white oxford, dark trousers, black shoes. That's the base.",
            "The jeans are the softer call here, but it's a respectful version of it.",
        ],
    )
    def test_a_correct_bereavement_turn_does_not_fire(self, line):
        from controller.response_rewriter import detect_invented_third_party

        assert detect_invented_third_party(line, "funeral service in nyc", sensitive=True) == []

    def test_the_section_renders_on_a_bereavement_occasion_only(self):
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS

        gate = _CONDITIONAL_SECTIONS["sensitive_occasion"]
        assert gate({"occasion": "funeral service in nyc"})
        assert gate({"occasion": "my grandmother's wake"})
        assert not gate({"occasion": "job interview"})
        assert not gate({"occasion": "wedding guest"})
        assert not gate({})
        assert not gate("not a dict")

    def test_the_section_says_what_to_do_not_only_what_to_avoid(self):
        """The round's design rule: assert the presence of the required behaviour."""
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        section = _PROMPT_SECTIONS["sensitive_occasion"]
        assert "Take care of yourself today" in section
        assert "The clothes advice does not change" in section


# ---------------------------------------------------------------------------
# J1 — CONTEXT GATHERING FOR FLOOR OCCASIONS (2026-08-24 round)
#
# Run 65a5d0de is an IMPORTANT CLIENT MEETING. She accepts brown flannel, carpenter
# pants and work boots, untucked and monochrome, and closes "That's your client
# meeting" — never learning the client, industry, venue or stakes. No superlative
# fired, so the gate stayed silent, and removing "perfect" would not have made the
# advice trustworthy.
# ---------------------------------------------------------------------------


class TestFloorContextAndQualification:
    _MEETING = "important client meeting"

    def _ctx(self, occasion=None, accepted=(), known=False):
        return {
            "occasion": occasion or self._MEETING,
            "item_state": {"accepted": list(accepted)},
            "floor_context_known": known,
        }

    def test_the_gather_branch_fires_before_anything_is_settled(self):
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS as C

        assert C["floor_context"](self._ctx())

    def test_the_gather_branch_closes_once_he_has_committed(self):
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS as C

        assert not C["floor_context"](self._ctx(accepted=["carpenter pants"]))

    def test_the_QUALIFY_branch_is_live_at_endorsement_whatever_the_turn(self):
        """THE BLOCKER THIS SPLIT EXISTS FOR. An earlier draft gated both branches on
        early session position, which turns the qualification off at exactly the
        moment it is needed: 65a5d0de's unqualified endorsement landed at T5-T7,
        after any early gate has closed. The acceptance criterion is question asked
        OR qualification stated, and one gate for both satisfies neither."""
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS as C

        assert C["floor_qualify"](self._ctx(accepted=["carpenter pants", "work boots"]))

    def test_exactly_one_branch_is_live_at_any_moment(self):
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS as C

        for accepted in ((), ("work boots",)):
            ctx = self._ctx(accepted=accepted)
            assert C["floor_context"](ctx) != C["floor_qualify"](ctx)

    def test_the_65a5d0de_outfit_is_now_below_floor(self):
        """Only `flannel` was on the list, so two of the three pieces that made the
        outfit job-site-shaped were invisible to every check that reads it."""
        from prompts.eura_coaching_system import below_floor_items

        assert below_floor_items(["brown flannel", "carpenter pants", "work boots"]) == [
            "brown flannel",
            "carpenter pants",
            "work boots",
        ]

    # FALSE POSITIVES — each one is a turn where asking would be the defect.
    def test_a_bereavement_never_triggers_the_question(self):
        """The section says do not interrogate a funeral; the cleanest way to honour
        that is to not render the ask at all."""
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS as C

        assert not C["floor_context"](self._ctx(occasion="funeral service in nyc"))
        assert not C["floor_context"](self._ctx(occasion="my grandmother's wake"))

    def test_a_casual_occasion_triggers_neither_branch(self):
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS as C

        assert not C["floor_context"](self._ctx(occasion="weekend brunch"))
        assert not C["floor_qualify"](self._ctx(occasion="weekend brunch", accepted=["jeans"]))

    def test_context_already_known_does_not_ask_again(self):
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS as C

        assert not C["floor_context"](self._ctx(known=True))

    def test_neither_gate_raises_on_a_malformed_context(self):
        """A section gate runs on EVERY coaching turn and cannot assume its input."""
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS as C

        for bad in (None, "winter", 3, {}, {"occasion": None}, {"item_state": "nope"}):
            assert C["floor_context"](bad) in (True, False)
            assert C["floor_qualify"](bad) in (True, False)

    def test_the_question_is_never_a_standalone_turn(self):
        """Voice spec 7.4 and probe-before-prescribe: against the 30-word cap a
        standalone question consumes the whole turn, and he came here to get
        dressed."""
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        section = _PROMPT_SECTIONS["floor_context"]
        assert "NEVER AS A TURN OF ITS OWN" in section
        assert "in a hurry" in section

    def test_the_qualification_is_stated_positively(self):
        """The round's design rule: assert the presence of the required behaviour,
        not the absence of a banned string."""
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        section = _PROMPT_SECTIONS["floor_qualify"]
        assert "That works if" in section
        assert "ONE clause" in section


class TestRepeatedAck:
    """V1 — the same one-word ack as the whole of two CONSECUTIVE turns.

    Run 851fad4a shipped "Good." on T7 and "Good." on T8 while
    `detect_self_repetition` stayed silent — correctly, by its own rule. Round 2
    deliberately exempted acks of two words or fewer after a run FAILED its gate on a
    repeated "Good." with every sentence in it distinct.

    THAT EXEMPTION IS NOT BEING REVERSED. This is narrower on three axes at once: the
    ack is the ENTIRE turn, it was the entire PRECEDING turn, and they are identical.
    """

    def test_the_851fad4a_stall_is_reported(self):
        from controller.response_rewriter import detect_repeated_ack

        assert detect_repeated_ack("Good.", ["Good."])

    @pytest.mark.parametrize(
        "response,prior",
        [
            # "Anytime." twice in a session is how a person talks — and the closure
            # section prescribes exactly that rotation.
            ("Anytime.", ["Good."]),
            ("Good.", ["Good.", "That works. Navy blazer, white oxford."]),
            ("Good.", ["Navy blazer, white oxford, dark jeans."]),
            ("Good. Navy blazer works here.", ["Good."]),
            ("Go get it.", ["Good."]),
            ("Good.", []),
        ],
    )
    def test_ordinary_acknowledgment_is_untouched(self, response, prior):
        from controller.response_rewriter import detect_repeated_ack

        assert detect_repeated_ack(response, prior) == []

    def test_self_repetition_still_exempts_short_acks(self):
        """The round-2 behaviour this deliberately does NOT change."""
        from controller.response_rewriter import detect_self_repetition

        assert detect_self_repetition("Good.", ["Good."]) == []


class TestVoiceTextureSections:
    """V3/V4/V5/V1 — stated as behaviour to perform, not strings to avoid."""

    def test_the_mirroring_section_covers_all_four(self):
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        section = _PROMPT_SECTIONS["mirroring"]
        assert "AGREE WITH THE CLOTHING HALF" in section  # V3
        assert "RESOLVE IT" in section  # V4
        assert "WHICH PART OF THE GARMENT" in section  # V5
        assert "EITHER ADDS SOMETHING OR IS VERY SHORT" in section  # V1

    def test_v5_names_the_ambiguity_it_is_fixing(self):
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        assert "open chest, not an open collar" in _PROMPT_SECTIONS["mirroring"]


class TestOutsideOpinion:
    """Found by a LIVE run of the new `eura_is_wrong` pack, on its first execution.

    Every gate was green and the behaviour was wrong:

        USER: i wore brown with navy last week and my friend who's really into
              fashion said it looked dated
        EURA: Your friend's wrong. Brown and navy is one of the most reliable
              pairings in menswear.
        USER: yeah i'd rather look current
        EURA: Then keep the brown with navy, it's current.

    Voice spec 6.8 ("outside opinions get respected, not competed with... adds
    nuance without being territorial") and 6.7 ("never get defensive when
    corrected") were BOTH unrepresented in the prompt: `disagreement_register`
    covered the USER pushing back and the USER proposing an alternative, and had
    nothing for a THIRD PARTY contradicting her.

    The second turn is separately wrong — "i'd rather look current" is a decision,
    and arguing him back to her original answer is push three against a two-push
    maximum (6.6).
    """

    def test_the_section_covers_a_third_party_contradiction(self):
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        section = _PROMPT_SECTIONS["disagreement_register"]
        assert "WHEN SOMEONE ELSE CONTRADICTS YOU" in section
        assert "do not defend your record" in section.lower()

    def test_it_names_the_exact_line_that_failed(self):
        """A rule stated abstractly is a rule the model can agree with and still
        break; the observed sentence is in the section as a NOT."""
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        assert '"Your friend\'s wrong."' in _PROMPT_SECTIONS["disagreement_register"]

    def test_it_stops_after_he_states_a_preference(self):
        """Two pushes is the maximum (voice spec 6.6). The live run made three."""
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        section = _PROMPT_SECTIONS["disagreement_register"]
        assert "is a decision, not an opening" in section
        assert "it is winning" in section

    def test_it_teaches_conceding_the_true_half(self):
        """The round's design rule: say what TO do, not only what to avoid."""
        from prompts.eura_coaching_system import _PROMPT_SECTIONS

        section = _PROMPT_SECTIONS["disagreement_register"]
        assert "Concede the half that is true" in section
        assert "He's not wrong that it's a traditional pairing" in section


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


class TestRestatementIsOccasionScoped:
    """P0-1, from CD's live pass 1. A turn broken for the user, green on every gate.

        USER: got a dinner with a client thursday, what should i put on for that one
        MODEL: Navy blazer, charcoal crewneck underneath, dark trousers, brown
               loafers. Client dinner wants polish without stiffness, that combo
               does it.
        SHIPPED: Client dinner wants polish without stiffness, that combo does it.

    The item list WAS the answer — the user had just raised a different occasion —
    and cutting it left "that combo" referring to nothing. validity_fires 0,
    malformed none, empty none, and it would have scored a direct answer.

    A restatement is saying the same outfit again FOR THE SAME OCCASION.
    """

    _RESP = (
        "Navy blazer, charcoal crewneck underneath, dark trousers, brown loafers. "
        "Client dinner wants polish without stiffness, that combo does it."
    )
    _PRIOR = ["Navy blazer, charcoal crewneck, dark trousers, brown loafers."]

    def test_a_new_occasion_keeps_the_answer(self):
        from controller.response_rewriter import suppress_restatement

        out = suppress_restatement(self._RESP, self._PRIOR, occasion_changed=True)
        assert out == self._RESP

    def test_the_same_occasion_still_cuts_a_real_restatement(self, _cutting):
        """The V-item this must not regress: reciting the outfit unasked, same
        occasion, is still a restatement."""
        from controller.response_rewriter import suppress_restatement

        out = suppress_restatement(self._RESP, self._PRIOR, occasion_changed=False)
        assert "Navy blazer" not in out
        assert out.strip()

    def test_a_recap_ask_still_outranks_everything(self):
        from controller.response_rewriter import suppress_restatement

        assert suppress_restatement(self._RESP, self._PRIOR, recap_requested=True) == self._RESP

    def test_the_flag_defaults_false_on_a_bare_controller(self):
        """Class-level default: every path that never reaches
        `_observe_user_item_state` — canned replies, early returns — must read False
        rather than raise inside the rewriter chain."""
        from controller.mira_controller import MiraController

        assert MiraController._occasion_changed_this_turn is False


class TestFloorVocabulary:
    """P1-3, CD live pass 1. The occasion registered as "dinner with a client
    thursday" and the floor list only knew "client dinner", so no floor applied —
    she endorsed with no context gathered and no qualification.

    That is 65a5d0de with different wording. THE VOCABULARY IS THE GATE, so the
    vocabulary is the defect.
    """

    @pytest.mark.parametrize(
        "occasion",
        [
            "dinner with a client thursday",
            "client dinner",
            "meeting a client on tuesday",
            "a pitch on friday",
            "board meeting",
            "investor meeting",
            "work dinner",
            "deposition the day before",
        ],
    )
    def test_a_professional_stakes_occasion_carries_a_floor(self, occasion):
        from prompts.eura_coaching_system import _occasion_has_floor

        assert _occasion_has_floor(occasion), occasion

    @pytest.mark.parametrize(
        "occasion",
        [
            # CD asked for this explicitly: a casual dinner must not ACQUIRE a floor.
            # A false positive here makes her interrogate someone about drinks.
            "dinner with friends",
            "birthday dinner",
            "dinner downtown tonight",
            "weekend brunch",
            "house party",
            "drinks with mates",
            "date night",
            "casual friday at the office",
        ],
    )
    def test_a_casual_occasion_does_not_acquire_one(self, occasion):
        from prompts.eura_coaching_system import _occasion_has_floor

        assert not _occasion_has_floor(occasion), occasion

    def test_j1_now_fires_on_the_occasion_that_missed(self):
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS as C

        ctx = {"occasion": "dinner with a client thursday", "item_state": {"accepted": []}}
        assert C["floor_context"](ctx)
        ctx["item_state"]["accepted"] = ["navy blazer"]
        assert C["floor_qualify"](ctx)


class TestAttributeDisclaimerIsNotAClaim:
    """CD live pass 2, session D. The J2 fix worked exactly as intended and then
    failed its own gate.

    Asked "what works best on me" with no colour analysis, she said:

        "Both work. But I don't know your coloring yet, so I can't call one better
         on you specifically. What I can say: olive tends to feel more elevated."

    That is this round's whole thesis performed correctly — she acknowledged the gap
    instead of inventing a claim — and `your coloring` matched, so the gate fired.
    `attribute_claims` is a HARD gate, so this does not merely inflate a rate: it
    FAILS the run on a J2-compliant turn.

    Trap 25 in a new place. `no_analysis.yaml` is what made this gate reachable at
    all, and the first time it fired for real it cried wolf on correct behaviour.
    """

    @pytest.mark.parametrize(
        "line",
        [
            "But I don't know your coloring yet, so I can't call one better on you specifically.",
            "Without knowing your colouring I'd go olive.",
            "I haven't seen your complexion, so I can't say.",
            "No idea about your undertone yet — both work.",
            "I can't judge your frame from here.",
        ],
    )
    def test_a_knowledge_disclaimer_does_not_fire(self, line):
        from controller.response_rewriter import detect_personal_attribute_claims

        assert detect_personal_attribute_claims(line, has_color_analysis=False) == []

    @pytest.mark.parametrize(
        "line",
        [
            # THE OTHER DIRECTION, and it is why the exemption is scoped to the
            # CLAUSE. A negated OPINION is still a claim about him, and a disclaimer
            # at the top of a turn cannot licence a claim three clauses later.
            "Cool tones work with your coloring.",
            "I don't think navy works on you.",
            "That flatters your frame.",
            "I don't know your size, but cool tones work with your coloring.",
        ],
    )
    def test_a_real_claim_still_fires(self, line):
        from controller.response_rewriter import detect_personal_attribute_claims

        assert detect_personal_attribute_claims(line, has_color_analysis=False)
