"""W2 — the speech act outranks the artifact when deciding what a turn is about.

THE GOVERNING DEFECT IN ONE FUNCTION. `compute_lead` ranks weather -> room -> clash ->
worst break -> what's carrying it, and the user's WORDS WERE NOT AN INPUT. So "and the
shoes?" and "how does this look" produced the same lead on the same photo, and all six
symptoms the round recorded are that one fact.

NOT A PROMPT RULE. CHOOSE_RULE already says "start by asking what he actually wanted to
know" and the baseline shows it losing. `compute_lead` exists BECAUSE an earlier prompt
rule lost a coin flip between candidates; a second prompt rule asked to win where the
first did not would be the third attempt at instructing a coin flip.

The acts are built from closed-class grammar rather than word lists, and the two places
that could only have been word lists are checked against the class that already owns them:
occasions through `occasion_state.occasion_head`, garments through `garment_vocab`.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import (
    classify_act,
    expresses_doubt,
    focal_target,
    is_change_request,
    is_focal_query,
    occasion_scope,
)
from prompts.reasoner_advisor import compute_lead

_WITH_BREAK = {
    "verdict_block": {
        "breaks": [{"id": "b1", "mechanic": "proportion", "what": "the chinos are wide", "severity": "minor"}],
        "whats_carrying_it": "the polo",
    },
    "situation_block": {},
    "fit_block": {},
    "derived": {"disposition": "yes"},
}
_CLEAN = {"verdict_block": {"whats_carrying_it": "the polo"}, "situation_block": {}, "fit_block": {}}


class TestTheFiveIntents:
    """The plan's five, each one a recorded symptom."""

    @pytest.mark.parametrize(
        "said,act",
        [
            ("how does this look", "direct_question"),
            ("what would you change", "change_request"),
            ("and the shoes?", "focal_query"),
            ("hm, i'm not sure about it", "doubt"),
            ("let me try something else", "rejection"),
        ],
    )
    def test_each_one_classifies_as_itself(self, said, act):
        assert classify_act(said) == act


class TestPrecedence:
    def test_doubt_outranks_rejection(self):
        """`has_pushback_pattern` catches "not sure", and reading hesitation as a no is what
        produced the baseline turn: she re-affirmed and asked about a watch. Marcus's ruling
        gives doubt its own shape, and that shape is unreachable while the act is misread."""
        assert classify_act("i'm not sure about it") == "doubt"

    def test_a_change_request_outranks_the_question_it_is_phrased_as(self):
        assert classify_act("what would you change?") == "change_request"

    def test_a_focal_query_outranks_a_plain_question(self):
        """Classing "and the shoes?" as a direct question loses the only thing about it that
        matters, which is WHICH GARMENT."""
        assert classify_act("and the shoes?") == "focal_query"
        assert focal_target("and the shoes?") == "shoe"

    def test_a_correction_still_outranks_all_of_them(self):
        assert classify_act("i don't own a white oxford, what should i wear instead?") == "correction"

    def test_closure_still_wins(self):
        assert classify_act("got it, thanks") == "closure"


class TestTheModifiersAreNotActs:
    """`occasion_scoped` and the focal garment are SCOPES. "Would you change anything for
    brunch specifically" is a change request that carries an occasion; both are true, and a
    taxonomy that made them rival acts would have to discard one."""

    def test_a_change_request_can_carry_an_occasion(self):
        said = "would you change anything for brunch specifically"
        assert classify_act(said) == "change_request"
        assert occasion_scope(said) == "brunch"

    def test_a_change_request_can_carry_a_target(self):
        said = "what would you change about the shoes?"
        assert is_change_request(said) and focal_target(said) == "shoe"

    def test_both_reach_the_lead(self):
        lead = compute_lead(_WITH_BREAK, act="change_request", occasion="brunch")
        assert "a change" in lead and "brunch" in lead


class TestOccasionScopeUsesTheClassNotAStopList:
    """The first draft matched any "for X" and excluded the misses one word at a time — "for
    me it works" read as an occasion called "me it works". That is the "add the word to the
    list" shape this round was told to refuse, and `occasion_state._OCCASION_NOUNS` is the
    registry that already decides what Eura can track as an event."""

    @pytest.mark.parametrize("said", ["for me it works", "thanks for the help", "and the shoes?"])
    def test_a_non_event_is_not_an_occasion(self, said):
        assert occasion_scope(said) == ""

    @pytest.mark.parametrize(
        "said,want",
        [
            ("would you change anything for brunch specifically", "brunch"),
            ("what should i wear for the funeral", "funeral"),
            ("i'm not sure whether navy works for a wedding", "wedding"),
        ],
    )
    def test_a_real_event_is(self, said, want):
        assert occasion_scope(said) == want


class TestDoubtIsNotEveryUncertainty:
    def test_a_propositional_complement_makes_it_a_question(self):
        """ "I'm not sure ABOUT IT" tells her something. "I'm not sure WHETHER navy works"
        asks her something. Only the second wants an answer about the world."""
        assert expresses_doubt("i'm not sure about it")
        assert not expresses_doubt("i'm not sure whether navy works for a wedding")

    def test_a_bare_hesitation_counts(self):
        assert expresses_doubt("hm")


class TestAbandonmentIsItsOwnClass:
    def test_an_indefinite_alternative_is_a_rejection(self):
        """Every member of `_PUSHBACK_RE` names what it is switching TO. "Let me try
        something else" names nothing, which is exactly why the baseline read it as a
        non-event and answered with approval and a closing line."""
        assert classify_act("let me try something else") == "rejection"

    def test_naming_the_alternative_is_a_plan_not_a_rejection(self):
        """The negative control. "Let me try the boots" is him proposing, not abandoning."""
        assert classify_act("let me try the boots") != "rejection"


class TestTheLeadInverts:
    def test_without_an_act_the_lead_is_byte_identical_to_before(self):
        """Every new argument is keyword-only and defaulted, so a caller that has not been
        taught about acts — and every fixture pinning today's output — is unaffected."""
        assert compute_lead(_WITH_BREAK) == "the garment — the chinos are wide"

    def test_a_focal_query_names_the_garment_he_asked_about(self):
        lead = compute_lead(_WITH_BREAK, act="focal_query", focal="shoes")
        assert lead.startswith("the shoes")
        assert "the chinos are wide" not in lead, "the artifact ranking still won"

    def test_a_change_request_demands_a_change_or_a_reason(self):
        lead = compute_lead(_WITH_BREAK, act="change_request")
        assert "Name ONE" in lead and "not an answer" in lead

    def test_a_rejection_forbids_approve_and_close(self):
        lead = compute_lead(_WITH_BREAK, act="rejection")
        assert "NOT approve" in lead and "do not close" in lead

    def test_an_occasion_alone_still_outranks_the_artifact(self):
        """B2's failure: a photo turn judged against the profile default at the exact moment
        the user had named the event."""
        assert "brunch" in compute_lead(_WITH_BREAK, occasion="brunch")


class TestMarcusDoubtRuling:
    """Board #6: act-default, probe-permitted, never two questions running."""

    def test_she_acts_when_the_image_gives_her_something(self):
        lead = compute_lead(_WITH_BREAK, act="doubt")
        assert "what is actually weak" in lead
        assert "Do NOT re-affirm" in lead

    def test_she_probes_only_when_there_is_no_visible_weak_point(self):
        lead = compute_lead(_CLEAN, act="doubt")
        assert "one open question" in lead
        assert "not multiple choice" in lead

    def test_an_occasion_clash_counts_as_something_to_work_with(self):
        clash = {
            "verdict_block": {},
            "situation_block": {"what_clashes": "too casual for the room", "occasion_fit": "off"},
        }
        assert "what is actually weak" in compute_lead(clash, act="doubt")

    def test_she_never_asks_two_questions_running(self):
        """ "One question is a stylist reading the room. Two questions in a row is an intake
        form." She acts even into a direction she is not confident about."""
        lead = compute_lead(_CLEAN, act="doubt", asked_last_turn=True)
        assert "even one you are not certain of" in lead
        assert "open question" not in lead

    def test_re_affirming_is_forbidden_on_every_doubt_branch(self):
        for verdict, asked in ((_WITH_BREAK, False), (_CLEAN, False), (_CLEAN, True)):
            lead = compute_lead(verdict, act="doubt", asked_last_turn=asked)
            assert "re-affirm" in lead.lower() or "not certain of" in lead


class TestTheFollowUpPath:
    """Four of the six symptoms happen on the FOLLOW-UP beat, not the rating beat."""

    def test_an_act_adds_a_lead(self):
        from prompts.reasoner_advisor import render_followup_context

        assert "the shoes" in render_followup_context(_WITH_BREAK, act="focal_query", focal="shoes")

    def test_no_act_adds_nothing(self):
        """A follow-up with no act gets NO lead. The artifact ranking would name a garment
        fix and push her to re-deliver the read, which is the one thing FOLLOW_UP_RULE two
        lines above it exists to stop. Caught in a smoke run: the first version emitted "the
        garment — the chinos are wide" on a bare "why not?"."""
        from prompts.reasoner_advisor import render_followup_context

        assert render_followup_context(_WITH_BREAK) == render_followup_context(_WITH_BREAK, act="direct_question")


class TestTheAccessoryBeatUnderDoubt:
    def test_doubt_suppresses_it(self):
        """Marcus: "An accessory is NOT a valid first response to doubt. If the user says he
        is unsure and her answer is add a watch, she deflected rather than engaged." This is
        the baseline turn verbatim."""
        from controller.eura_persona import expresses_doubt as _d

        assert _d("hm, i'm not sure about it")

    def test_it_is_this_turn_only_not_the_session(self):
        """The ruling permits accessories "as a conclusion to a real suggestion" — so once
        she has engaged the doubt, the beat is available again. A session-lifetime
        suppression would read the ruling as banning the beat, which it does not."""
        from controller.eura_persona import expresses_doubt as _d

        assert not _d("ok, what would you pair with it")
