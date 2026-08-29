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

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import asks_about_an_aspect, inherited_subject  # noqa: E402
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
