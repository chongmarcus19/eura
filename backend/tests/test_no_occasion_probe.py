"""P3 — "THE ROOM GAVE AN ANSWER, WHICH IS NOT SUPPOSED TO HAPPEN" (Marcus, 2026-08-12).

Photo 7 of the audit. The user showed an outfit and said "going out later, does this work?" — no
occasion. THE ROOM returned occasion_fit `on`, THE CALL derived `yes`, and both personas were
coached confidently about a room nobody had named.

THE `on` IS NOT THE BUG AND IT STAYS. run_ab skips the room half entirely when no occasion is
stated, and writes `on` STRUCTURALLY rather than asking for it — that is what makes "never wrongly
veto an unconstrained turn" hold by construction instead of by a model obeying a prompt rule.
derive_disposition is untouched by anything here.

THE BUG IS THAT `on` WAS INDISTINGUISHABLE FROM A READ THAT HAD CHECKED. Downstream there was no
way to tell "right for where he's headed" from "nobody established where he's headed", so coaching
said the first while holding the second.

The fix hands over the second fact, using a signal the stack already knows how to act on:
_venue_clarification_gate defers on needs_clarification, voices a short positive plus the question,
and routes the answer back through the re-warm. Nothing new was built — the gate was simply never
handed the case it was written for.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from prompts.reasoner_advisor import render_advisor_block
from services.reasoner.config import derive_disposition
from services.reasoner.pipeline import _no_occasion_situation


def test_the_structural_on_survives_so_an_unnamed_room_can_never_veto():
    """The safety this whole branch exists for. An occasion nobody stated must not be able to
    reject an outfit, and that must hold without depending on a model."""
    sit = _no_occasion_situation()
    assert sit.occasion_fit == "on"
    assert derive_disposition(occasion_fit=sit.occasion_fit, max_break_severity=None) == "yes"
    assert derive_disposition(occasion_fit=sit.occasion_fit, max_break_severity="major") == "almost"


def test_it_carries_a_concrete_question_rather_than_a_flag():
    """needs_clarification alone would reach the gate and be dropped there — the gate returns None
    without a clarifying_question, on purpose, so it can never ask a question it does not have.
    hinges_on names the actual unknown so the ask is about something."""
    sit = _no_occasion_situation()
    assert sit.needs_clarification is True
    assert sit.clarifying_question.strip()
    assert "where" in sit.hinges_on.lower()


def test_no_clash_and_no_bridge_are_invented():
    """There is nothing to clash WITH. A bridge here would be a fix for a problem nobody has
    established, and the narrator voices `bridge` when the room drives the verdict."""
    sit = _no_occasion_situation()
    assert sit.what_clashes == ""
    assert sit.bridge == ""


def test_the_advisor_block_says_the_room_is_unknown_rather_than_saying_nothing():
    """THE RENDERING HALF, and it is where this used to fail silently.

    The hinge line lived inside `if subject_occasion:`, so on a no-occasion turn the block carried
    no occasion section at all — and an ABSENT section is not the same message as an unknown one.
    Coaching could not tell "no room was named" from "the room section came back empty", and a model
    with a question in front of it and no material produces material."""
    verdict = {
        "subject": {"occasion": None},
        "verdict_block": {"verdict": {"judgment": "clean casual fit"}},
        "situation_block": _no_occasion_situation().__dict__,
    }
    block = render_advisor_block(verdict)
    assert "NOBODY HAS SAID" in block
    assert "do NOT tell him it works for where he is headed" in block


def test_a_stated_occasion_still_renders_the_fit_judgement():
    """The other side of the branch. When the room WAS read, its verdict is the point of the
    section and must not be replaced by the unknown-room language."""
    verdict = {
        "subject": {"occasion": "a black tie gala"},
        "verdict_block": {},
        "situation_block": {"occasion_fit": "off", "what_clashes": "no tuxedo", "needs_clarification": False},
    }
    block = render_advisor_block(verdict)
    assert "genuinely wrong for the setting" in block
    assert "NOBODY HAS SAID" not in block


def test_both_construction_sites_agree():
    """run_ab and rerun_situation_only both build this branch. If they diverged, whether Eura asks
    where he is going would depend on whether the turn happened to hit the frame cache — a
    difference nobody would think to look for."""
    import inspect

    from services.reasoner import pipeline

    for fn in (pipeline.run_ab, pipeline.rerun_situation_only):
        src = inspect.getsource(fn)
        assert "_no_occasion_situation()" in src, f"{fn.__name__} builds its own no-occasion block"
        assert 'SituationBlock(occasion_fit="on"' not in src, (
            f"{fn.__name__} hand-rolls the structural `on` instead of using the shared builder"
        )
