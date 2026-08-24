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
        assert len(_CORE_SECTIONS) == 13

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
