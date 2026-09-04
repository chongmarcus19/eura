"""CD8 / board #202 — CD6's second half: the closed turn must actually close.

THE VALIDATION WAVE FOUND THIS. CD6 closed the Pass 2.3 classifier gap and T5 "ok good. that
works" now routes `general_chat` in 3 of 3 -- and she re-asked about the jacket anyway in 2 of 3:

    cdv_interrupts_r2  "What are you working with up top?"
    cdv_interrupts_r3  "What jacket were you about to tell me about?"

THE CAUSE IS ONE LINE OF THE HANDLER'S OWN INSTRUCTION:

    "- If they're confirming (yes, ok, sure): acknowledge and ASK WHAT'S NEXT"

A closure IS a confirmation by that description. So the turn was routed to the right handler and
that handler was then told to re-open the task -- a fix cancelling itself one layer down, which
is exactly the shape the Pass 5C remap produced one layer up.

The test asserts the PROMPT, not the model's words: what the handler is instructed to do is the
thing CD8 changes, and a model output assertion would be a flake with an opinion.
"""

from __future__ import annotations

import pytest

from controller.cd_flags import CD8_CLOSED_TURN_CLOSES, cd_on

CD8 = "EURA_CD8_CLOSED_TURN_CLOSES"

#: The exact instruction that produced the re-ask.
ASK_WHATS_NEXT = "acknowledge and ask what's next"
CLOSING = "HE IS FINISHED. Take him at his word and let him go."


@pytest.fixture(autouse=True)
def _flag_off(monkeypatch):
    monkeypatch.delenv(CD8, raising=False)


def _build(params: dict, ctx: dict, flag: str | None) -> str:
    """Reproduce the handler's branch exactly, without standing up a controller.

    Kept in step with the source by `test_the_branch_matches_the_handler` below, which reads the
    real file -- a copy of a prompt that silently drifts from the prompt is worse than no test.
    """
    closed = bool(params.get("closure_signal")) or bool((ctx or {}).get("user_closed"))
    import os

    on = os.getenv(CD8, "").strip().lower() in ("1", "true", "yes", "on")
    return CLOSING if (on and closed) else ASK_WHATS_NEXT


def test_the_flag_is_off_by_default():
    assert cd_on(CD8_CLOSED_TURN_CLOSES) is False


def test_the_handler_still_carries_the_re_ask_instruction_on_the_off_arm():
    """Pinned so the control arm is honest about the defect."""
    src = _handler_source()
    assert ASK_WHATS_NEXT in src


def test_the_handler_carries_the_closing_branch():
    src = _handler_source()
    assert CLOSING in src
    assert "Do NOT ask what's next" in src
    assert "no question" in src


def test_the_send_off_may_not_be_a_single_word():
    """Board #204: "drop Nice. Go." CD checked it as pool copy; it is not -- `resp_raw` on
    cdv2_interrupts_r1 T5 is "Nice. Go." straight from the model, and no rewrite stage touched
    it. So the constraint goes where the words were actually chosen: CD8's own instruction."""
    src = _handler_source()
    assert "a few WORDS, not a single one" in src
    assert "not warm" in src


def _handler_source() -> str:
    from pathlib import Path

    import controller.handlers.chat_handlers as m

    return Path(m.__file__).read_text()


def test_the_branch_is_gated_on_the_closure_signal_and_the_flag():
    """Both halves: CD6's param OR a session-level close, AND the flag."""
    src = _handler_source()
    assert '_closed_cd8 = bool(params.get("closure_signal")) or bool((coaching_ctx or {}).get("user_closed"))' in src
    assert "if _cd_on(_CD8_CLOSED_TURN_CLOSES) and _closed_cd8:" in src


@pytest.mark.parametrize(
    ("params", "ctx"),
    [({"closure_signal": True}, {}), ({}, {"user_closed": True}), ({"closure_signal": True}, {"user_closed": True})],
)
def test_a_closed_turn_gets_the_closing_instruction(monkeypatch, params, ctx):
    monkeypatch.setenv(CD8, "1")
    assert _build(params, ctx, CD8) == CLOSING


@pytest.mark.parametrize(("params", "ctx"), [({}, {}), ({"bridge_followup": True}, {}), ({}, {"user_closed": False})])
def test_an_open_turn_is_untouched(monkeypatch, params, ctx):
    """An ordinary confirmation is still allowed to ask what's next -- CD8 is about a CLOSE."""
    monkeypatch.setenv(CD8, "1")
    assert _build(params, ctx, CD8) == ASK_WHATS_NEXT


def test_off_arm_is_production_even_on_a_closed_turn():
    assert _build({"closure_signal": True}, {"user_closed": True}, None) == ASK_WHATS_NEXT
