"""Defer-and-ask for a CONDITIONAL occasion read (c1, board #467c).

When the reasoner's held verdict carries situation.needs_clarification (the outfit is right for one
reading of the stated occasion and wrong for another — green_linen for "a night out": fine at a
beach bar, underdressed at a cocktail lounge), coaching does NOT commit a verdict: it voices the
situation's clarifying_question and defers via pending_clarification='rating_venue'. The answer
refines the occasion, which the existing re-warm gate re-runs the reasoner for.

Pure, no network/DB — the persona LLM + coaching-context builders are stubbed on the fake self.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import controller.eura_persona as persona_mod
from controller.clarification import ClarificationMixin
from controller.handlers.rating_handlers import RatingHandlersMixin


def _verdict(*, occasion="a night out", needs_clarification=True, clarifying_q="casual bar or a dress-code spot?"):
    return {
        "derived": {"disposition": "almost"},
        "subject": {"occasion": occasion},
        "situation_block": {
            "occasion_fit": "conditional",
            "needs_clarification": needs_clarification,
            "hinges_on": "venue formality",
            "clarifying_question": clarifying_q,
            "bridge": "great for a beach bar; dress it up for upscale",
        },
        "verdict_block": {"verdict": {"judgment": "clean"}, "whats_carrying_it": "the linen shirt", "breaks": []},
        "fit_block": {"fixes": []},
    }


def _gate_self(*, verdict, frame_hash="F1", asked_frame=None):
    async def _fake_ctx(_ui):
        return {"verdict": verdict}

    async def _fake_llm(**kw):
        return {"response": "Love the linen — casual bar or somewhere with a dress code?"}

    return SimpleNamespace(
        state=SimpleNamespace(
            get_verdict=lambda: verdict,
            pending_clarification=None,
            original_request=None,
            clarification_context=None,
            set_flow=lambda f: None,
        ),
        fsm=SimpleNamespace(in_session_state={"venue_asked_frame": asked_frame} if asked_frame else {}),
        modality="voice",
        persona_llm=SimpleNamespace(analyze_with_text_async=_fake_llm),
        _frame_hash=lambda: frame_hash,
        _build_coaching_context=_fake_ctx,
        _get_taste_context_block=lambda: "",
    )


def _run_gate(me, occasion="a night out", occasion_known=True):
    return asyncio.run(RatingHandlersMixin._venue_clarification_gate(me, "how's this", occasion, occasion_known, False))


# --- guard exits: defer-and-ask must NOT fire -------------------------------------------------
def test_gate_skips_without_a_verdict():
    """The flag half of this gate went with the flag (board #711); no-verdict is the condition that
    was always doing the work - there is no conditional read to defer on."""
    assert _run_gate(_gate_self(verdict=None)) is None


def test_gate_skips_when_no_verdict(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    me = _gate_self(verdict=None)
    me.state.get_verdict = lambda: None
    assert _run_gate(me) is None


def test_gate_skips_when_not_conditional(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert _run_gate(_gate_self(verdict=_verdict(needs_clarification=False))) is None


def test_gate_skips_on_occasion_mismatch(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    # verdict computed for 'a wedding', but this turn's occasion is 'a night out'
    assert _run_gate(_gate_self(verdict=_verdict(occasion="a wedding"))) is None


def test_gate_skips_when_no_clarifying_question(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert _run_gate(_gate_self(verdict=_verdict(clarifying_q=""))) is None


def test_gate_skips_when_already_asked_this_frame(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    assert _run_gate(_gate_self(verdict=_verdict(), frame_hash="F1", asked_frame="F1")) is None


# --- positive: conditional read -> ask the venue question, defer ------------------------------
def test_gate_asks_and_defers_on_conditional(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    monkeypatch.setattr(persona_mod, "get_system_prompt", lambda *a, **k: "SYS")
    me = _gate_self(verdict=_verdict(), frame_hash="F1")
    out = _run_gate(me)
    assert out is not None
    assert out["data"]["awaiting"] == "rating_venue"  # routes the answer back
    assert "dress code" in out["response"]  # voices the situation's clarifying question
    assert me.state.pending_clarification == "rating_venue"
    ctx = me.state.clarification_context
    assert ctx["occasion"] == "a night out" and ctx["resume_handler"] == "rating"
    assert me.fsm.in_session_state["venue_asked_frame"] == "F1"  # guard set -> won't ask twice


# --- the answer refines the occasion + routes back to rating ----------------------------------
def test_venue_answer_refines_occasion_and_resumes_rating():
    captured = {}

    async def _fake_rate(existing_params, enhanced_request, analysis_mode):
        captured["occasion"] = existing_params.get("occasion")
        captured["analysis_mode"] = analysis_mode
        return {"response": "tailored read", "data": {}}

    me = SimpleNamespace(
        state=SimpleNamespace(
            pending_clarification="rating_venue",
            original_request="how's this",
            clarification_context={
                "occasion": "a night out",
                "resume_handler": "rating",
                "resume_analysis_mode": False,
            },
        ),
        fsm=SimpleNamespace(occasion=None),
        _rate_or_analyze_outfit=_fake_rate,
    )
    asyncio.run(ClarificationMixin._handle_clarification_response(me, "a cocktail bar", {}))
    assert captured["occasion"] == "a night out — a cocktail bar"  # refined -> re-warm gate re-runs for it
    assert captured["analysis_mode"] is False  # resume flag preserved
    assert me.state.pending_clarification is None  # cleared
    assert me.fsm.occasion == "a night out — a cocktail bar"  # persisted so later beats skip the gate
