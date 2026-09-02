"""The fourth amputation of the ask, and the reason the first three keep coming back.

`protect_the_ask`'s own docstring lists three, across three rounds:

    run 5   "Can't rate what I can't see. Show me. [LOOK]"              -> the ask gone
    CD      "Show me how they're sitting if you want a proper call."    -> the clause gone
    board 8 "Can't see it yet - show me again. [LOOK]"                  -> "Can't see it yet."

This wave produced a fourth. `photo_junk` T2:

    emitted   "Flip the camera on and show me — way faster than describing it."
    spoke     "Way faster than describing it."

A stranded fragment: the clause it depends on was removed. CD's ruling is that a cut leaving a
dependent clause stranded should drop the whole sentence or not fire.

WHAT THE TRACE ESTABLISHED, AND WHERE IT STOPPED. Every stage in the controller's chain is wrapped
in `protect_the_ask`; `cut_camera_invite` does not cut this string; all four early stages leave the
ask matchable by `_THE_ASK_RE`; and the guard reverts this exact before/after pair when called
directly. The amputation could not be reproduced offline, so the guilty stage is UNIDENTIFIED.

THE REASON IT COULD NOT BE IDENTIFIED IS ITSELF THE FINDING. `note_stage` has recorded which stage
changed a line since D4, it reaches `run.json`, and the harness transcript never rendered it -- so
a defect whose whole diagnosis is "which stage did this" was undiagnosable from the artifact a
human reads. That render now ships (`coach_loop`), which means the NEXT occurrence names its own
culprit instead of costing another trace.

This file pins the invariant meanwhile: whatever the chain does, the ask survives it.
"""

from __future__ import annotations

import pytest

from controller.response_rewriter import _THE_ASK_RE, protect_the_ask

#: The four known amputations, as (emitted, what shipped). Each is a real turn.
_AMPUTATIONS = [
    ("Can't rate what I can't see. Show me. [LOOK]", "Can't rate what I can't see."),
    ("Show me how they're sitting if you want a proper call.", "If you want a proper call."),
    ("Can't see it yet - show me again. [LOOK]", "Can't see it yet."),
    # Phase H W1 wave, photo_junk T2.
    ("Flip the camera on and show me — way faster than describing it.", "Way faster than describing it."),
]


@pytest.mark.parametrize("before,amputated", _AMPUTATIONS)
def test_the_guard_reverts_every_known_amputation(before, amputated):
    assert protect_the_ask(before, amputated, "any_stage") == before


@pytest.mark.parametrize("before,amputated", _AMPUTATIONS)
def test_each_amputation_really_did_lose_the_ask(before, amputated):
    """The guard is only as good as the regex. If a shape stops matching, the guard goes quiet on
    it and the class reopens silently -- which is what a fourth instance suggests already happened
    once."""
    assert _THE_ASK_RE.search(before), f"the ask is not matchable in: {before!r}"
    assert not _THE_ASK_RE.search(amputated), f"the amputation still contains an ask: {amputated!r}"


def test_the_guard_does_not_block_an_edit_that_keeps_the_ask():
    """THE FALSIFIER. A guard that reverts every edit protects nothing and breaks the chain."""
    before = "Flip the camera on and show me — way faster than describing it."
    ok = "Flip the camera on and show me. Way faster than describing it."
    assert protect_the_ask(before, ok, "reduce_em_dash_density") == ok


def test_the_guard_is_silent_when_there_was_no_ask_to_lose():
    before = "The trousers are what's making it."
    after = "The trousers are making it."
    assert protect_the_ask(before, after, "any_stage") == after


def test_the_transcript_now_renders_which_stage_changed_the_line():
    """The real fix. `note_stage` has recorded this since D4 and no reader ever saw it, which is
    why four instances of one class cost four separate traces."""
    from pathlib import Path

    loop = Path(__file__).resolve().parents[2] / "harness" / "coach_loop.py"
    src = loop.read_text()
    assert 'rw.get("stages")' in src
    assert "[STAGE]" in src
