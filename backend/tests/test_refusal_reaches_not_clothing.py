"""A2 — a refusal keeps its NAME all the way to the repair line.

THE DEFECT THIS EXISTS TO CLOSE, AND WHY EVERY EXISTING TEST WAS GREEN THROUGH IT.
`LookState.NOT_CLOTHING` fires on exactly one input, `refused=True` (`look_state.py:304`), which is
`isinstance(exc, ReasonerRefusal)` (`rating_handlers.py:1133`). `ReasonerRefusal` is a subclass, and
its docstring says "only the NAME moves, and the name is the finding" -- but both retry loops in
`phases.py` caught it, kept `str(_ref)`, and then constructed a fresh `ReasonerError`. The name was
thrown away at the two lines that decide everything downstream, so `refused` was ALWAYS False and
NOT_CLOTHING was structurally unreachable in production for the life of the tier.

A dog, a landscape or a notes screenshot therefore landed on INVALID_MODEL_OUTPUT --
"I got that, but I couldn't read it. One more?" -- which `look_state.py:958-960` says must never
ship for this case, because it invites a second photo of the dog. Phase E measured that at 7 of 7.

THE TESTS THAT COVERED THIS PASSED BECAUSE THEY CALL `classify_look(refused=True)` DIRECTLY.
That hands the function the boolean whose computation is the bug. This file enters through the door
production uses -- the retry loop -- and asserts the exception TYPE that comes out of it. Anything
that tests the tier by passing `refused=` itself is testing the tier and not the wiring.
"""

from __future__ import annotations

import json

import pytest

from controller.look_state import LookState, classify_look, repair_line
from controller.handlers.rating_handlers import _is_refusal
from services.reasoner import phases
from services.reasoner.phases import ReasonerError, ReasonerRefusal
from services.reasoner.schema import SubjectBlock


def _subject(occasion: str | None = None) -> SubjectBlock:
    return SubjectBlock(subject_type="worn_outfit", provenance="camera", occasion=occasion)


def _raise(exc):
    async def _fake(*a, **k):
        raise exc

    return _fake


def _returns(text: str):
    async def _fake(*a, **k):
        return text, 10, 1, 1, 0

    return _fake


@pytest.mark.asyncio
async def test_a_refused_observation_raises_the_subclass(monkeypatch):
    """The stage that actually fails: 6 of the round's 8 real schema failures were
    observation+room, every one a refusal on a garmentless frame."""
    monkeypatch.setattr(phases, "_verdict_via_openai", _raise(ReasonerRefusal("I'm sorry, I can't help with that.")))
    monkeypatch.setattr(phases, "_verdict_via_anthropic", _raise(ReasonerRefusal("I'm sorry, I can't help with that.")))
    with pytest.raises(ReasonerRefusal):
        await phases.run_observation_room(b"\xff\xd8notaframe", _subject())


@pytest.mark.asyncio
async def test_a_refusal_is_recognised_at_the_handler_boundary(monkeypatch):
    """`_is_refusal` is the function whose answer was always False. This is the assertion the
    old tests skipped by passing `refused=True` themselves."""
    monkeypatch.setattr(phases, "_verdict_via_openai", _raise(ReasonerRefusal("declined")))
    monkeypatch.setattr(phases, "_verdict_via_anthropic", _raise(ReasonerRefusal("declined")))
    with pytest.raises(ReasonerError) as caught:
        await phases.run_observation_room(b"\xff\xd8notaframe", _subject())
    assert _is_refusal(caught.value) is True


@pytest.mark.asyncio
async def test_a_refusal_reaches_the_not_clothing_repair_line(monkeypatch):
    """End to end, and the copy is Marcus's (board #116). The point of the whole commit."""
    monkeypatch.setattr(phases, "_verdict_via_openai", _raise(ReasonerRefusal("declined")))
    monkeypatch.setattr(phases, "_verdict_via_anthropic", _raise(ReasonerRefusal("declined")))
    with pytest.raises(ReasonerError) as caught:
        await phases.run_observation_room(b"\xff\xd8notaframe", _subject())

    # has_frame=True is the whole case: the frame ARRIVED and the model declined it. A
    # missing frame is a different tier and a different repair line.
    state = classify_look(artifact=None, reasoner_failed=True, refused=_is_refusal(caught.value), has_frame=True)
    assert state is LookState.NOT_CLOTHING
    assert "not seeing an outfit here" in repair_line(state).lower()


@pytest.mark.asyncio
async def test_a_schema_break_still_raises_the_BASE_class(monkeypatch):
    """THE FALSIFIER. If every failure came back as a refusal, NOT_CLOTHING would fire on genuine
    schema breaks and tell a man in a real outfit that he is not wearing one -- which is a worse
    turn than the one this commit fixes."""
    monkeypatch.setattr(phases, "_verdict_via_openai", _returns("this is not json"))
    monkeypatch.setattr(phases, "_verdict_via_anthropic", _returns("this is not json"))
    with pytest.raises(ReasonerError) as caught:
        await phases.run_observation_room(b"\xff\xd8frame", _subject())
    assert not isinstance(caught.value, ReasonerRefusal)
    assert _is_refusal(caught.value) is False


@pytest.mark.asyncio
async def test_a_refusal_then_a_schema_break_reports_the_schema_break(monkeypatch):
    """The retry runs twice and only the LAST attempt describes what happened. A refusal on
    attempt 1 followed by malformed JSON on attempt 2 is a schema break, not a refusal."""
    calls = {"n": 0}

    async def _flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ReasonerRefusal("declined")
        return "still not json", 10, 1, 1, 0

    monkeypatch.setattr(phases, "_verdict_via_openai", _flaky)
    monkeypatch.setattr(phases, "_verdict_via_anthropic", _flaky)
    with pytest.raises(ReasonerError) as caught:
        await phases.run_observation_room(b"\xff\xd8frame", _subject())
    assert calls["n"] == 2
    assert not isinstance(caught.value, ReasonerRefusal)


@pytest.mark.asyncio
async def test_a_refused_verdict_call_also_keeps_the_subclass(monkeypatch):
    """The other loop. It fails less often than observation+room but threw the name away the same
    way, and a fix to one and not the other is the shape that leaves half a defect live."""
    monkeypatch.setattr(phases, "_verdict_via_openai", _raise(ReasonerRefusal("declined")))
    monkeypatch.setattr(phases, "_verdict_via_anthropic", _raise(ReasonerRefusal("declined")))
    with pytest.raises(ReasonerRefusal):
        await phases.call_verdict_llm("sys", "user", b"\xff\xd8frame")
