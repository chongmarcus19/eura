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


# ---------------------------------------------------------------------------
# 1c — THE OTHER HALF, and the half 1a cannot reach.
#
# Five archived runs of `nonfashion_text_screenshot`, same frame, same persona, same pack:
#   2  gpt-4o DECLINED          -> a refusal. 1a routes these to NOT_CLOTHING.
#   1  empty response, non-JSON -> a genuine schema break. INVALID_MODEL_OUTPUT is correct.
#   2  gpt-4o COMPLIED          -> three garments at read_confidence "high", disposition "yes",
#                                  closet-matched to the seeded wardrobe at 0.6.
#
# So the not-clothing detector was gpt-4o's own refusal REFLEX, which is why identical inputs gave
# opposite answers. The contract had no way to say "there is nothing worn here": rule 4 licenses
# "genuinely none" for ACCESSORIES and says so out loud, rule 6 presupposes clothes exist, and
# `_OBSERVATION_FIELDS` showed one populated `garments` example and documented no empty case. A
# compliant model's only documented exit was to fill the array.
# ---------------------------------------------------------------------------


def _artifact(garments, confidence, judgment=None):
    art = {"perception": {"garments": list(garments), "framing": {"read_confidence": confidence}}}
    if judgment is not None:
        art["verdict_block"] = {"verdict": {"judgment": judgment}}
    return art


def test_a_clear_read_with_no_garments_is_not_clothing():
    """The answer rule 7 now permits. Before it, this combination could not be emitted at all."""
    state = classify_look(artifact=_artifact([], "high"), has_frame=True)
    assert state is LookState.NOT_CLOTHING
    assert "not seeing an outfit here" in repair_line(state).lower()


def test_a_low_confidence_silence_is_still_a_bad_read_not_a_dog():
    """THE FALSIFIER, and the audit is unambiguous: across 43 graded cells `low` occurs on
    EXACTLY the three that returned zero garments. A low-confidence silence is not evidence of
    absence, and calling it one tells a man in a dark room he is not dressed."""
    state = classify_look(artifact=_artifact([], "low"), has_frame=True)
    assert state is LookState.LOW_QUALITY_IMAGE


def test_a_missing_confidence_field_is_not_a_confident_report_of_absence():
    """Two archived artifacts carry no `read_confidence` at all. `high|medium` is required
    explicitly rather than 'not low', or a partial artifact reclassifies as a dog."""
    art = {"perception": {"garments": [], "framing": {}}}
    assert classify_look(artifact=art, has_frame=True) is not LookState.NOT_CLOTHING


def test_a_low_confidence_silence_still_loses_to_the_read():
    """`PS 10.53.08` -- a marketplace grid of twelve second-hand hoodies. OBSERVATION could not
    say "many garments, none of them worn"; THE READ described the collection and was right.

    THE AUDIT'S SIGNAL IS `low`, WHICH IS THE POINT. Both of its disagreeing cells carry low
    confidence, and a low-confidence silence is not evidence of absence -- so this still falls
    through to a disagreement for a human to resolve."""
    art = _artifact([], "low", judgment="a range of casual graphic hoodies")
    assert classify_look(artifact=art, has_frame=True) is LookState.STAGE_DISAGREEMENT


def test_a_confident_absence_now_outranks_the_read():
    """OVERTURNED BY THE CANARY, and recorded rather than quietly swapped.

    My first cut deferred to THE READ whenever it spoke. Fired on the box, the notes screenshot
    came back with OBSERVATION at HIGH confidence and zero garments -- the deliberate rule-7
    answer -- and THE READ describing the screenshot anyway. That landed on STAGE_DISAGREEMENT
    and she said "I'm not reading that cleanly. Give me one more look", which invites him to
    re-send the notes app: the exact failure `look_state.py:958-960` warns about, reached by a
    different door.

    `high` + empty is not a silence. It is a positive assertion that she looked and there are no
    worn clothes, which is the field board #8 said would settle the precedence question once
    there was evidence to write a rule from."""
    art = _artifact([], "high", judgment="a range of casual graphic hoodies")
    assert classify_look(artifact=art, has_frame=True) is LookState.NOT_CLOTHING


def test_a_populated_read_is_untouched():
    """573 archived artifacts, 569 of them garment-bearing. None may move."""
    art = _artifact([{"role": "top", "description": "white t-shirt"}], "high", judgment="clean")
    assert classify_look(artifact=art, has_frame=True) is LookState.SUCCESSFUL_OBSERVATION


def test_rule_7_gives_the_model_a_documented_empty_answer():
    """The prompt half. Without it the routing half is unreachable: a model that has no way to
    emit `garments: []` will keep inventing three."""
    from services.reasoner.prompts import PERCEPTION_RULES, build_perception_prompt

    assert "IF THERE IS NO CLOTHING IN THIS FRAME AT ALL" in PERCEPTION_RULES
    system, user = build_perception_prompt(_subject())
    # The rules ride the system half and the emit contract rides the user half, so assert the
    # pair rather than either one -- a rule the model is told and a field it cannot fill is the
    # half-shipped shape this whole commit is about.
    assert "IF THERE IS NO CLOTHING IN THIS FRAME AT ALL" in system
    assert "EMPTY IS A REAL ANSWER" in user


def test_rule_7_is_about_presence_not_about_being_worn():
    """THE REGRESSION THE WAVE CAUGHT. The first wording said "if nobody is WEARING clothes",
    and listed "a product page, a shopfront, a grid of items for sale" as not-clothing. Fired on
    the box, `shop_cam_worth_it` showed IMG_3819 -- a grey tee HELD UP BY HAND -- and the model
    correctly applied that rule, returned zero garments at high confidence, and she told a man
    asking about a shirt "I'm not seeing an outfit here."

    A held, flat, hung or photographed garment is clothing. He is usually asking about a piece he
    is holding or about to buy, and that is the commonest camera turn there is."""
    from services.reasoner.prompts import PERCEPTION_RULES

    assert "THE TEST IS WHETHER CLOTHING IS PRESENT, NOT WHETHER SOMEONE IS WEARING IT" in PERCEPTION_RULES
    assert "held up to the camera, laid flat, on a hanger" in PERCEPTION_RULES
    # The examples that caused it are gone: those frames DO contain garments.
    assert "a shopfront" not in PERCEPTION_RULES
    assert "grid of items for sale IS clothing" in PERCEPTION_RULES
