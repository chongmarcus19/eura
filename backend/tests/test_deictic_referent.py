"""V4 gap 2 — the continuity line reaches the turn the reasoner fork does not.

THE DEFECT, measured 10 of 12 on `shop_cam_worth_it` on HEAD and 7 of 7 before C2:

    T1  what do you think of this shirt        (photo; she coaches the shirt)
    T2  i'm about to buy it, is it worth it -> What's "it"? You left me hanging.

She is not missing the read. One failing run says so out loud — "I can see the shirt we were just
looking at, but I want to make sure I'm answering about the right thing" — and asks anyway.

WHY NOTHING CAUGHT IT. `TARGET_CONTINUITY_RULE` had exactly one injector,
`compose_follow_up_rule`, and its only callers are the two follow-up injections in
`selection_handlers`, both behind the reasoner fork. The run artifacts settle it: T2 is
`verdict_active: false` in BOTH the failing and the answering run, while the verdict is still HELD
(same frame hash, disposition `yes`). The only thing that could carry the referent never ran on
the only turn that needed it. T3 is `verdict_active: true` and answers about the shirt fluently,
which is the control.

That is failure family 21 in a new place: the repair sitting upstream of the turn it serves.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.eura_controller import EuraController  # noqa: E402
from prompts.eura_coaching_system import build_coaching_prompt  # noqa: E402

_MARKER = "HE POINTED AT SOMETHING INSTEAD OF NAMING IT"


def _ctrl(subject="shirt", verdict=None):
    """A bare stand-in for the controller: `_deictic_subject` reads only `self.state`."""
    c = types.SimpleNamespace()
    c.state = types.SimpleNamespace(
        last_garment_subject=subject,
        get_verdict=lambda: verdict,
    )
    c._deictic_subject = types.MethodType(EuraController._deictic_subject, c)
    return c


class TestBothHalvesAreRequired:
    """Narrow on purpose. Each half is refusing a different failure."""

    def test_a_deictic_with_a_held_verdict_resolves(self):
        assert _ctrl(verdict={"any": "read"})._deictic_subject("i'm about to buy it, is it worth it") == "shirt"

    def test_no_verdict_means_no_referent(self):
        """She should only assert what "it" is when she has a read to assert it from."""
        assert _ctrl(verdict=None)._deictic_subject("i'm about to buy it, is it worth it") is None

    def test_no_deictic_means_no_referent(self):
        """Carrying a garment into a turn that merely contains the word "it" is the failure
        `inherited_subject` calls worse than the one being fixed."""
        assert _ctrl(verdict={"any": "read"})._deictic_subject("is it cold out") is None

    def test_no_subject_means_no_referent(self):
        assert _ctrl(subject=None, verdict={"any": "read"})._deictic_subject("is it worth it") is None

    @pytest.mark.parametrize("bad", [None, "", 7, [], {}])
    def test_it_never_raises(self, bad):
        """A continuity hint must never cost the turn."""
        assert _ctrl(verdict={"any": "read"})._deictic_subject(bad) is None


class TestTheSectionRendersAndSubstitutes:
    def test_the_gate_opens_only_on_a_resolved_referent(self):
        assert _MARKER in build_coaching_prompt({"deictic_subject": "shirt"})
        assert _MARKER not in build_coaching_prompt({})

    def test_the_token_is_substituted_and_never_ships_raw(self):
        """The `taste_identity` failure mode: a section included with its token unreplaced ships
        a literal brace to the model."""
        prompt = build_coaching_prompt({"deictic_subject": "shirt"})
        assert "{deictic_subject}" not in prompt
        assert "THE SUBJECT OF THIS QUESTION IS THE shirt" in prompt

    def test_the_token_does_not_leak_when_the_section_is_absent(self):
        assert "{deictic_subject}" not in build_coaching_prompt({})

    def test_it_stands_down_where_the_fork_already_carries_the_referent(self):
        """On a READ-DELIVERY turn `compose_follow_up_rule` injects TARGET_CONTINUITY_RULE, which
        says the same thing in different words. This section exists BECAUSE the fork does not
        reach the measured turn — the run artifacts have T2 as `fashion_question` with
        `verdict_active: false` and T3 as `suggest_improvements` with it true — so firing on both
        would spend prompt on the path that already works and put two spellings of one answer in
        one context."""
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS

        t3 = {  # suggest_improvements, frame in hand: the fork owns this turn
            "deictic_subject": "shirt",
            "verdict": {"any": "read"},
            "verdict_frame_hash": "abc",
            "current_frame_hash": "abc",
            "_primary_intent": "suggest_improvements",
        }
        t2 = {  # the measured turn: no frame this turn, not a read-delivery intent
            "deictic_subject": "shirt",
            "verdict": {"any": "read"},
            "verdict_frame_hash": "abc",
            "current_frame_hash": None,
            "_primary_intent": "fashion_question",
        }
        assert _CONDITIONAL_SECTIONS["deictic_referent"](t3) is False
        assert _CONDITIONAL_SECTIONS["deictic_referent"](t2) is True

    def test_it_is_conditional_not_core(self):
        """`_CORE_SECTIONS` stays frozen so the cached prefix is untouched — the same reason
        `claim_register` is conditional despite being always-on."""
        from prompts.eura_coaching_system import _CONDITIONAL_SECTIONS, _CORE_SECTIONS

        assert "deictic_referent" not in _CORE_SECTIONS
        assert "deictic_referent" in _CONDITIONAL_SECTIONS

    def test_the_copy_forbids_the_measured_line(self):
        """The defect is asking what "it" is, so the section has to say not to."""
        prompt = build_coaching_prompt({"deictic_subject": "shirt"})
        assert 'Do not ask him what "it" is' in prompt

    def test_it_still_allows_the_honest_refusal(self):
        """A rule that forbade asking outright would push her to answer about a garment nobody
        assessed, which is the defect FOLLOW_UP_RULE already refuses. Not covering the question
        and not knowing what the question is about are different things."""
        prompt = build_coaching_prompt({"deictic_subject": "shirt"})
        assert "IF THE READ GENUINELY DOES NOT COVER WHAT HE ASKED" in prompt
