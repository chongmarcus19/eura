"""F9 — a follow-up inherits the subject of the turn it follows.

RUN 9, WHICH IS A REGRESSION AND WAS INVISIBLE TO THE RUBRIC. "how should a blazer fit in the
shoulder" answered correctly. "and what about sleeve length" answered about SHIRT sleeves under
flannels and overshirts. The inherited subject is the blazer, and the baseline answer for this
same pack mentioned the jacket cuff — so the behaviour got worse, and the five-act rubric could
not see it because the turn classifies as `direct_question`, which carries no target at all.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import asks_about_an_aspect, inherited_subject  # noqa: E402
import types  # noqa: E402

import prompts.reasoner_advisor as _ra  # noqa: E402
from prompts.reasoner_advisor import FOLLOW_UP_RULE, compose_follow_up_rule  # noqa: E402


class _State:
    def __init__(self, subject=None):
        self.last_garment_subject = subject


class TestTheSubjectIsCarried:
    def test_run_9s_second_turn_inherits_the_blazer(self):
        assert inherited_subject("and what about sleeve length", "blazer") == "blazer"

    def test_a_named_garment_moves_the_subject(self):
        assert inherited_subject("and the shoes?", "blazer") == "shoe"

    def test_a_change_of_topic_clears_it(self):
        """A genuine topic change must be able to clear the subject, or every later turn
        inherits a garment nobody is talking about — a worse failure than the one being fixed."""
        assert inherited_subject("what should i wear to dinner", "blazer") == ""

    def test_an_aspect_with_no_previous_subject_inherits_nothing(self):
        assert inherited_subject("and what about sleeve length", "") == ""


class TestADeicticPointsAtThePreviousSubject:
    """V4 gap 1. `shop_cam_worth_it` T2, 10 of 12 on HEAD and 7 of 7 before C2:

        T1  what do you think of this shirt        (photo; she coaches the shirt)
        T2  i'm about to buy it, is it worth it    -> What's it? You left me hanging.

    The turn names no garment and no aspect, so the third case cleared the subject — and the
    `it` is an explicit pointer at what she read one turn earlier."""

    def test_the_worth_it_turn_inherits_the_shirt(self):
        assert inherited_subject("i'm about to buy it, is it worth it", "shirt") == "shirt"

    @pytest.mark.parametrize(
        "line",
        [
            "is it worth it",
            "should i buy it",
            "what do you think of it",
            "how much is it",
            "i'll keep it then",
            "this one?",
        ],
    )
    def test_the_deictic_family_carries(self, line):
        assert inherited_subject(line, "shirt") == "shirt"

    @pytest.mark.parametrize(
        "line",
        [
            "is it cold out",
            "how's it going",
            "what time is it",
            "it depends",
            "does it rain there",
        ],
    )
    def test_a_non_referential_it_does_not_carry(self, line):
        """`it` is the most overloaded word in English and most of its uses point at nothing.
        The pronoun alone is never enough — something has to be done to it or asked about it."""
        assert inherited_subject(line, "shirt") == ""

    def test_a_verb_with_no_deictic_object_is_not_a_pointer(self):
        """THE FALSE POSITIVE THIS RULE SHIPPED WITH FOR ONE ITERATION. A bare `should i buy`
        branch matched "what should I wear to a wedding" and carried the previous garment into a
        new question — the exact failure `inherited_subject` calls worse than the one being
        fixed. It was also redundant: "should I buy it" already matches on `buy it`."""
        assert inherited_subject("what should i wear to a wedding", "shirt") == ""

    def test_a_named_garment_still_wins_over_the_deictic(self):
        assert inherited_subject("should i wear the boots to a wedding", "shirt") == "boot"

    def test_a_deictic_with_no_previous_subject_inherits_nothing(self):
        assert inherited_subject("is it worth it", "") == ""


class TestTheAspectClassIsAClosedSet:
    def test_the_dimensions_of_a_garment_count(self):
        """Not a garment list — a list of the dimensions a garment HAS, which is closed and is
        why it can be written down at all. A word list of garments would be the durability
        detector's mistake for the fourth time."""
        for q in (
            "and what about sleeve length",
            "how's the shoulder",
            "what about the fabric",
            "is the rise right",
            "and the proportion",
        ):
            assert asks_about_an_aspect(q), q

    def test_an_ordinary_question_does_not(self):
        for q in ("what should i eat", "where are we going", "is that expensive"):
            assert not asks_about_an_aspect(q), q


class TestTheComposerAdvancesAndReadsInOnePlace:
    def test_the_continuity_line_names_the_inherited_subject(self):
        state = _State()
        compose_follow_up_rule("how should a blazer fit in the shoulder", state)
        assert state.last_garment_subject == "blazer"
        rule = compose_follow_up_rule("and what about sleeve length", state)
        assert "THE SUBJECT OF THIS QUESTION IS THE blazer" in rule
        assert FOLLOW_UP_RULE in rule

    def test_no_line_when_he_named_the_garment_himself(self):
        """The model can already see it, and repeating it spends prompt on a fact not in doubt.
        At a 30-word cap the prompt budget is the scarce thing."""
        state = _State("blazer")
        rule = compose_follow_up_rule("and the shoes?", state)
        assert rule == FOLLOW_UP_RULE

    def test_no_state_means_the_plain_rule(self):
        assert compose_follow_up_rule("anything", None) == FOLLOW_UP_RULE

    def test_it_never_raises(self):
        class Hostile:
            @property
            def last_garment_subject(self):
                raise RuntimeError("boom")

        assert compose_follow_up_rule("and what about sleeve length", Hostile()) == FOLLOW_UP_RULE


class TestBothCallSitesUseTheComposer:
    def test_no_bare_follow_up_rule_survives_in_selection_handlers(self):
        """One composer, two call sites. Appending the continuity line at each of them is how
        two spellings of one answer drift apart — the reason `focal_surface` was pulled out of
        `_scope_repair` in the first place."""
        src = (Path(__file__).parent.parent / "controller" / "handlers" / "selection_handlers.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert '"rule": FOLLOW_UP_RULE' not in code
        assert code.count('"rule": compose_follow_up_rule(') == 2


class TestTheSubjectAdvancesOnEveryRoute:
    """A6 — why F9 did not move for two rounds.

    `last_garment_subject` had exactly ONE writer, inside `compose_follow_up_rule`, whose only
    callers are the two follow-up injections in `selection_handlers`. So the subject was never
    advanced on any turn that routed elsewhere -- every rate_outfit, analyze_outfit,
    fashion_question and shop_for_item turn.

    `photo_then_topic_change` T2 asks how a BLAZER should fit and classifies as a
    fashion_question, so it never reached the writer. T3 asks "and what about sleeve length",
    inherits an empty string, and she answers about SHIRT sleeves -- the failure carried
    verbatim across two rounds.

    A prompt fix could not have closed this. The rule was never injected because there was
    nothing to inject.
    """

    def _state(self, subject=None):
        return types.SimpleNamespace(last_garment_subject=subject)

    def test_naming_a_garment_moves_the_subject(self):
        st = self._state()
        assert _ra.advance_target_subject("how should a blazer fit in the shoulder", st)
        assert st.last_garment_subject

    def test_an_aspect_question_inherits_rather_than_clearing(self):
        """T3 of the fixture. Without the T2 advance above, `previous` is empty here and there
        is nothing to inherit -- which is exactly what shipped."""
        st = self._state("blazer")
        assert _ra.advance_target_subject("and what about sleeve length", st) == "blazer"
        assert st.last_garment_subject == "blazer"

    def test_a_real_topic_change_clears_it(self):
        """Otherwise she answers about a garment nobody has mentioned for five turns."""
        st = self._state("blazer")
        _ra.advance_target_subject("what should i get my brother for his birthday", st)
        assert st.last_garment_subject is None

    def test_it_is_idempotent_so_calling_it_twice_in_a_turn_is_safe(self):
        """The controller advances once per turn and the composer advances again on the two
        selection routes. Both call the SAME function, so this is the property that makes one
        writer in two places safe rather than a second writer."""
        st = self._state()
        first = _ra.advance_target_subject("how should a blazer fit", st)
        second = _ra.advance_target_subject("how should a blazer fit", st)
        assert first == second == st.last_garment_subject

        st2 = self._state("blazer")
        a = _ra.advance_target_subject("and what about sleeve length", st2)
        b = _ra.advance_target_subject("and what about sleeve length", st2)
        assert a == b == "blazer"

    def test_a_missing_state_costs_the_continuity_and_not_the_turn(self):
        assert _ra.advance_target_subject("how should a blazer fit", None) == ""

    def test_the_controller_advances_it_before_routing(self):
        """Source-level: the POSITION is the fix. Advancing after routing is what created the
        hole, because only two routes ever reached the writer."""
        src = (Path(__file__).parent.parent / "controller" / "eura_controller.py").read_text()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "advance_target_subject(user_input, self.state)" in code, (
            "the per-turn advance is gone, so the subject only moves on the two selection routes again and F9 returns"
        )
        assert code.index("advance_target_subject(user_input, self.state)") < code.index("classify_intents("), (
            "the subject must advance before routing, not inside one branch of it"
        )
