"""The prod brain must not leak into fork turns, and the divergence number must not lie.

Fable adversarial review → board #496 → CD rulings #497. Three findings, one theme: on a turn the
fork owns, prod's read kept surfacing — as a numeric fallback, as the answer to a follow-up, and as
a fake disagreement in the metric the Aug-7 delete-the-scorer decision rests on.

Pure, no LLM/DB.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

from controller.handlers.rating_handlers import (
    FORK_READ_FAILED_LINE,
    RatingHandlersMixin,
    _divergence_record,
    _prod_read_failed,
)
from controller.handlers.selection_handlers import SelectionHandlersMixin

_SCORED = {"score": 8, "reasoning": "Clean fit, good proportions.", "improvements": ["add a watch"]}
_ERRORED = {"score": 0, "reasoning": "Error during analysis: upstream 500", "strengths": [], "improvements": []}
_VERDICT = {"derived": {"disposition": "almost"}, "subject": {"occasion": "date night"}}


# ---------------------------------------------------------------------------------------------
# Y3 — a narration failure on a fork turn must not fall back to a numeric score
# ---------------------------------------------------------------------------------------------
def _me(*, used_fork, modality="voice"):
    return SimpleNamespace(_last_narration_used_fork=used_fork, modality=modality)


def test_fork_turn_never_falls_back_to_the_scored_template():
    """base_response is format_rating_response over the PROD score — on rate_outfit it leads with
    "X out of 10". Two settled invariants died on this one path: the spoken line carried a number
    (~3 points of run-to-run noise, #404), and on text the turn quietly became the prod read despite
    the no-fallback rule (#488)."""
    base = "You're at a solid 8 out of 10 — the jacket's working."
    voice = RatingHandlersMixin._rating_narration_fallback(_me(used_fork=True), base)
    text = RatingHandlersMixin._rating_narration_fallback(_me(used_fork=True, modality="text"), base)
    assert voice != base and text != base
    for out in (voice, text):
        assert "8" not in out and "out of 10" not in out
    assert text == FORK_READ_FAILED_LINE  # text has no later beat; it uses the path's own line


def test_every_failure_gets_an_honest_line_not_the_score_template():
    """INVERTED BY BOARD #711, deliberately. There are no prod turns left, so base_response - which
    leads with "X out of 10" over the prod scorer - is never the right answer. Every failure gets a
    line that does not invent a read of an outfit nothing actually read."""
    base = "You are at a solid 8 out of 10 - the jacket is working."
    assert RatingHandlersMixin._rating_narration_fallback(_me(used_fork=False), base) != base
    assert RatingHandlersMixin._rating_narration_fallback(SimpleNamespace(), base) != base
    voice = RatingHandlersMixin._rating_narration_fallback(SimpleNamespace(modality="voice"), base)
    text = RatingHandlersMixin._rating_narration_fallback(SimpleNamespace(modality="text"), base)
    assert "another second" in voice and "out of 10" not in voice
    # THE TEXT LINE IS FORK_READ_FAILED_LINE, whose wording changed in Phase E A4: the #505
    # version claimed a TRANSMISSION failure for an ANALYSIS failure. Asserted through the
    # constant rather than by re-typing the string, so the next ruling moves one place.
    assert FORK_READ_FAILED_LINE in text and "out of 10" not in text
    assert "come through" not in text.lower(), "the text fallback is blaming the transport again for a read that failed"


def test_voice_fallback_is_graceful_and_scoreless():
    out = RatingHandlersMixin._rating_narration_fallback(_me(used_fork=True), "8 out of 10")
    assert not any(ch.isdigit() for ch in out)
    assert len(out.split()) <= 14


def test_every_fallback_site_goes_through_the_helper():
    """THREE returns now, not two (board #711): the empty-response guard, the except, and the new
    no-verdict return that replaced the score-derived message. Fixing some and not others would leave
    the invariant broken a fraction of the time."""
    src = inspect.getsource(RatingHandlersMixin._narrate_rating_coaching)
    # THE SIGNATURE GAINED `user_input` so the fallback can tell whether he has already described
    # the outfit in words -- `fork_read_failed` T3 answered "it's navy chinos, a white oxford and
    # brown loafers" with "my read didn't come together". The PROPERTY this protects is that all
    # three sites go through the helper, not the exact argument list.
    assert src.count("_rating_narration_fallback(base_response, user_input)") == 3
    assert "return base_response" not in src


# ---------------------------------------------------------------------------------------------
# Divergence pollution — a prod FAILURE is not a disagreement
# ---------------------------------------------------------------------------------------------
def test_prod_scorer_error_is_not_logged_as_divergence():
    """score_outfit_from_photo NEVER raises — it returns score 0 with an "Error during analysis"
    reasoning. Score 0 maps to disposition "no", so every prod-side failure was inflating the
    disagreement rate that the Aug-7 decision reads."""
    assert _divergence_record(_ERRORED, _VERDICT) is None


def test_real_disagreement_is_still_recorded():
    rec = _divergence_record(_SCORED, _VERDICT)
    assert rec is not None
    assert rec["prod_disposition"] == "yes" and rec["fork_disposition"] == "almost"
    assert rec["diverged"] is True


def test_a_genuine_low_score_is_an_opinion_not_an_error():
    """Keyed on the error MARKER plus a falsy score, not on the score alone — a real 0 with a real
    reasoning line is still a read, and dropping it would bias the metric the other way."""
    genuine = {"score": 0, "reasoning": "Nothing here works together at all.", "improvements": []}
    assert _prod_read_failed(genuine) is False
    assert _divergence_record(genuine, _VERDICT) is not None
    assert _prod_read_failed(_ERRORED) is True
    assert _prod_read_failed(None) is True


# ---------------------------------------------------------------------------------------------
# Y2 — "what would you change?" must come from the brain that gave the verdict
# ---------------------------------------------------------------------------------------------
def test_improvement_handler_consults_the_fork_before_the_prod_stash():
    """The fork's answer has to be reached BEFORE last_rating is read, or the prod improvement list
    wins by arriving first."""
    src = inspect.getsource(SelectionHandlersMixin._handle_improvement_suggestions)
    assert "_fork_improvement_answer(user_input)" in src
    assert src.index("_fork_improvement_answer") < src.index("self.state.last_rating")


def test_improvement_answer_is_gated_on_the_verdict_like_every_other_reasoned_surface():
    src = inspect.getsource(SelectionHandlersMixin._fork_improvement_answer)
    assert "verdict_present(coaching_ctx)" in src
    assert "_verdict_matches_frame(" in src
    assert "return None" in src  # declines rather than inventing


def test_fork_improvement_answer_carries_the_held_read_and_the_no_invention_rule():
    """It reuses the d2 follow-up rule: a question the read does not cover gets "show me again",
    not a confident guess."""
    src = inspect.getsource(SelectionHandlersMixin._fork_improvement_answer)
    # F9 (2026-08-28) — the rule is now COMPOSED rather than passed as a bare constant, so it
    # can carry the inherited subject on a follow-up that names an aspect and no garment.
    # `compose_follow_up_rule` returns FOLLOW_UP_RULE unchanged when there is nothing to
    # inherit, so the property this test pins is intact and only the spelling moved. Updated in
    # the open rather than deleted: a test pinning behaviour we have since changed is worth
    # keeping, with its subject.
    assert "render_advisor_block" in src and "compose_follow_up_rule" in src
    narrator = inspect.getsource(SelectionHandlersMixin._narrate_selection_coaching)
    assert "held_read" in narrator  # the narrator actually renders what the caller hands over
