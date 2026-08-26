"""Goal 4 — the conversation ends.

Four separate things, and only one of them is a new mechanism.

THE VERBATIM TRIPLE HAD A PRECISE CAUSE. `_CLOSURE_WHOLE_TURN_FALLBACK` was a CONSTANT
returned unrotated when `defuse_premature_closure` cut a whole turn, while `_BASE_ROTATION` +
`_next_base` sat twenty lines above serving the span-swap path only. The rotation existed; that
path never asked for it. So a run that hit the whole-turn branch three times said "That's the
base." three times.

FILLER IS THE ACTUALLY-NEW ONE. Grep found no filler or backchannel classifier anywhere before
this — "whatever" appears once, in clarification.py. Both long free-text runs in the batch died
the same way: he says "cool", the loop treats it as a coaching turn, she proposes something,
which invites another "cool".

ONE QUESTION PER TURN IS ALSO NEW. `suppress_repeat_question` is CROSS-TURN de-duplication and
is blind to a turn that asks three fresh questions. The rule exists as prose in six prompt sites
and `eura_persona`, and mira_controller records that three prose attempts at the neighbouring
problem failed before the deterministic suppressor was built.

The false-positive half is the expensive direction in all of them: a false filler eats a
question he actually asked, and a false closure ends a conversation he had not finished.
`false_closure` is the pack for the second and is deliberately excluded from `_CLOSURE_PACKS`.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import (
    is_closure_signal,
    is_filler_turn,
    is_lock_signal,
    is_post_purchase_doubt,
    is_purchase_question,
)
from controller.response_rewriter import _defuse_once, _next_base, suppress_extra_questions


class TestTheCloseDoesNotRepeatItself:
    def test_a_whole_turn_cut_rotates_like_a_span_swap_does(self):
        prior: list[str] = []
        said = []
        for _ in range(4):
            out, fired = _defuse_once("Have fun tonight.", _next_base(prior))
            assert fired, "the send-off was defused"
            said.append(out)
            prior.append(out)
        assert len(set(said)) == 4, f"the whole-turn path repeated itself: {said}"

    def test_it_still_never_produces_silence(self):
        """The one output this stage may never produce. `Have fun tonight.` is a single span
        and cutting it returns nothing, which on the voice path is an empty TTS utterance."""
        out, _ = _defuse_once("Have fun tonight.", None)
        assert out.strip()

    def test_the_rotation_repeats_rather_than_inventing_once_it_is_spent(self):
        """Same rule `_next_ack` follows: repeating beats inventing."""
        spent = ["that's the base that's the foundation that's the core of it bones of it"]
        out, _ = _defuse_once("Have fun tonight.", _next_base(spent))
        assert out.strip()


class TestFiller:
    @pytest.mark.parametrize(
        "said",
        [
            "cool",
            "cool thanks",
            "ok cool",
            "nice, thanks",
            "yeah",
            "got it",
            "makes sense",
            "perfect",
            "sweet, thank you",
            "haha nice",
            "alright cool thanks",
            "ty",
            "word",
            "bet",
            "mhm",
            "oh nice",
        ],
    )
    def test_a_backchannel_is_filler(self, said):
        assert is_filler_turn(said), said

    @pytest.mark.parametrize(
        "said",
        [
            # ONE WORD APART FROM THE LIST ABOVE, and this is the whole difficulty.
            "cool, what about shoes?",
            "cool so should I size up?",
            "makes sense - what about the belt",
            # Content, not acknowledgement.
            "ok but the jeans",
            "yeah I have that",
            "nice, can I wear the boots",
            "thanks, one more thing",
            # A sentence built mostly from approval words is still a sentence.
            "that clean white shirt you love is good",
            # A refusal is not a backchannel, and neither is a close.
            "no",
            "stop",
            "i am done",
            "what shoes",
        ],
    )
    def test_content_is_not_filler(self, said):
        assert not is_filler_turn(said), said

    def test_filler_is_neither_a_lock_nor_a_close(self):
        """The band that had nothing to catch it. He has not settled anything and has not said
        he is finished — he has said carry on, and after a lock carrying on means stopping.

        MEASURED, and narrower than I assumed: "cool THANKS" already fires `is_closure_signal`,
        because a thanks reads as a sign-off. So filler covers the pure acknowledgement — "cool",
        "perfect", "makes sense" — which is exactly the set the long runs degenerated on, and
        the gate ordering hands the overlap to `conversation_closed`, which is stricter."""
        for said in ("cool", "perfect", "makes sense", "bet"):
            assert is_filler_turn(said), said
            assert not is_lock_signal(said), said
            assert not is_closure_signal(said), said


class TestOneQuestionPerTurn:
    def test_the_second_question_is_cut(self):
        out = suppress_extra_questions("Go with the navy. What shoes are you working with? And is this indoors or out?")
        assert out == "Go with the navy. What shoes are you working with?"

    def test_one_question_is_untouched(self):
        text = "Go with the navy. What shoes are you working with?"
        assert suppress_extra_questions(text) == text

    def test_a_turn_with_no_question_is_untouched(self):
        text = "Navy chinos, white oxford, brown loafers."
        assert suppress_extra_questions(text) == text

    def test_a_rationale_stranded_by_the_cut_goes_with_it(self):
        out = suppress_extra_questions("What shoes? That changes the trouser. Is it indoors?")
        assert "indoors" not in out
        assert out.startswith("What shoes?")

    @pytest.mark.parametrize(
        "said",
        [
            # Cutting leaves a fragment, or leaves nothing at all.
            "What shoes? And?",
            "Is it indoors? Or?",
            "?",
            "What shoes? What trousers? What jacket?",
            "Navy. Sound right? Yeah?",
            # And the ordinary shapes, which must come back unchanged rather than emptied.
            "What about it?",
            "",
            "Navy chinos, white oxford, brown loafers.",
        ],
    )
    def test_it_never_returns_silence_and_never_raises(self, said):
        """THE INVARIANT FOR A MUTATING STAGE ON THE VOICE PATH, and the reason this is the one
        rewriter change in the round that mutates rather than detects. An empty return is an
        empty TTS utterance and the user simply hears nothing — strictly worse than the second
        question shipping. A cut that empties the turn must give the turn back.

        `_guard` is the backstop, but a stage that relies on the backstop for its ordinary
        inputs is a stage that burns a `validity_fires` — which is a hard gate — every time it
        fires."""
        out = suppress_extra_questions(said)
        assert isinstance(out, str)
        assert out.strip() or not said.strip(), f"emptied {said!r}"
        assert out.count("?") <= max(1, 0 if "?" not in said else 1)

    def test_the_first_question_is_the_one_kept_not_the_best_one(self):
        """Ranking them would need to know which answer changes the recommendation, which a
        detector cannot see. She leads with what she most wants to know."""
        out = suppress_extra_questions("Is it indoors? What shoes are you working with?")
        assert out == "Is it indoors?"


class TestNeedBeforeVerdict:
    @pytest.mark.parametrize(
        "said",
        [
            "found a suede trucker jacket on sale, should i buy it?",
            "is it worth it",
            "do i need a new jacket",
            "thinking about getting the carhartt",
            "should i return it",
            "should i buy it or not",
        ],
    )
    def test_a_purchase_question_arms_the_section(self, said):
        assert is_purchase_question(said), said

    @pytest.mark.parametrize(
        "said",
        ["i just bought a leather jacket", "i ordered the boots last week"],
    )
    def test_post_purchase_doubt_arms_it_too(self, said):
        """Returning is only advice if it is returnable, and she recommended one without ever
        asking."""
        assert is_post_purchase_doubt(said), said

    @pytest.mark.parametrize(
        "said",
        ["what should i wear tonight", "should i wear the navy", "do i need to buy anything for this"],
    )
    def test_an_ordinary_styling_turn_does_not(self, said):
        assert not is_purchase_question(said), said
        assert not is_post_purchase_doubt(said), said


class TestTheSectionsAreWired:
    def test_every_gate_has_a_section_and_the_new_ones_are_present(self):
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS, _PROMPT_SECTIONS

        for name in _CONDITIONAL_SECTIONS:
            assert name in _PROMPT_SECTIONS, name
        assert "filler_turn" in _CONDITIONAL_SECTIONS
        assert "purchase_verdict" in _CONDITIONAL_SECTIONS

    def test_a_close_outranks_filler(self):
        """Two send-off rules in one prompt is how a turn says goodbye twice — which
        `conversation_closed` names as worse than not saying it at all."""
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS

        gate = _CONDITIONAL_SECTIONS["filler_turn"]
        assert gate({"filler_turn": True}) is True
        assert gate({"filler_turn": True, "user_closed": True}) is False

    def test_a_lock_does_not_outrank_filler(self):
        """A lock plus a "cool" is the exact pair that produced the command loops, and both
        sections agree about what to do."""
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS

        gate = _CONDITIONAL_SECTIONS["filler_turn"]
        assert gate({"filler_turn": True, "outfit_locked": True}) is True
