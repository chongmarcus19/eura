"""A5 — the chain may not change what the turn means.

Three shipped Phase E turns are the fixtures. `protect_the_ask` is this invariant with one field;
these are the others it did not have.
"""

from __future__ import annotations

import pytest

from controller.response_rewriter import (
    begin_rewrite_capture,
    preserve_meaning,
    rewrite_capture,
)


@pytest.fixture(autouse=True)
def _capture():
    begin_rewrite_capture("")
    yield


class TestTheThreeShippedTurns:
    def test_photo_long_session_negation_inversion(self):
        """RAW "a good dinner look WITHOUT trying to dress it up" shipped as "TO dress it up",
        on a turn where he had just asked to stay casual. The chain shipped the opposite of what
        the model produced, on the one axis the user had specified."""
        before = "That's a good dinner look without trying to dress it up."
        after = "That's a good dinner look to dress it up."
        assert preserve_meaning(before, after, "scrub_phrase_tics") == before

    def test_shop_cam_cheaper_lost_brand_price_and_the_offer(self):
        """RAW "Good — HOMAGE at $76, want me to pull the link?" shipped as "Good." He had just
        accepted a recommendation."""
        before = "Good — HOMAGE at $76, want me to pull the link?"
        after = "Good."
        assert preserve_meaning(before, after, "suppress_repeat_question") == before

    def test_photo_after_context_lost_the_closing_question(self):
        before = "Nice. Which one are you leaning toward for tonight?"
        after = "Nice."
        assert preserve_meaning(before, after, "suppress_extra_questions") == before

    def test_it_names_the_stage_that_did_it(self):
        """The diagnosis I could not get by reading. Two hypotheses about which stage cuts these
        were falsified before this was built; the invariant reports it instead of guessing."""
        preserve_meaning("HOMAGE at $76, want me to pull the link?", "Good.", "a_named_stage")
        rows = rewrite_capture().get("meaning_preserved") or []
        assert rows and rows[0]["stage"] == "a_named_stage"
        assert rows[0]["field"] in {"price", "brand", "purchase_intent"}


class TestItRefusesLossesAndNotEdits:
    def test_an_ordinary_rewrite_passes(self):
        """The chain legitimately alters 94% of lines. An invariant that fired on ordinary
        edits would be switched off inside a round."""
        before = "That works — the navy blazer is doing the heavy lifting."
        after = "That works. The navy blazer is doing the heavy lifting."
        assert preserve_meaning(before, after, "reduce_em_dash_density") == after

    def test_additions_are_never_refused(self):
        """A stage that ADDS a question or a brand is doing something else. Refusing additions
        would make this fire on half the chain."""
        before = "That works."
        after = "That works. Want me to pull the link?"
        assert preserve_meaning(before, after, "x") == after

    def test_a_negation_that_moves_is_not_a_loss(self):
        """Compared as (negator, governed word) pairs, so a clause that relocates survives and
        only a negation that VANISHES is reported."""
        before = "Don't tuck the shirt. Keep the boots."
        after = "Keep the boots. Don't tuck the shirt."
        assert preserve_meaning(before, after, "x") == after

    def test_an_empty_or_identical_edit_is_untouched(self):
        assert preserve_meaning("", "x", "s") == "x"
        assert preserve_meaning("x", "", "s") == ""
        assert preserve_meaning("same", "same", "s") == "same"

    def test_it_never_raises(self):
        assert preserve_meaning(None, None, "s") is None  # type: ignore[arg-type]


class TestItSitsBesideProtectTheAsk:
    def test_every_chain_stage_carries_both(self):
        """Nine stages run. `protect_the_ask` was added at chain level rather than inside one
        stage because a per-stage patch fixes one and leaves the class; the same argument applies
        here, and this asserts the two stayed in step."""
        from pathlib import Path

        src = Path(__file__).resolve().parents[1] / "controller" / "mira_controller.py"
        body = src.read_text()
        # D2's sentence trim is guarded by `protect_the_ask` and DELIBERATELY NOT by
        # `preserve_meaning`. It removes meaning on purpose -- he asked for one sentence -- so
        # pairing it with the meaning guard would revert it every time and leave a stage that
        # cannot do anything. Named here rather than exempted by a looser count, so a site
        # appearing somewhere nobody reasoned about still fails this test.
        _ASK_ONLY = ('_rw.protect_the_ask(final_response, _trimmed, "sentence_budget")',)
        ask_only = sum(body.count(site) for site in _ASK_ONLY)
        assert ask_only == len(_ASK_ONLY), ask_only
        assert body.count("_rw.protect_the_ask(") - ask_only == body.count("_rw.preserve_meaning(")
        assert body.count("_rw.preserve_meaning(") >= 9
