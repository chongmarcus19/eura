"""The inspect subject must be the subject production uses (board #700 ruling 1).

Inspect built its SubjectBlock without `utterance` while prod and scripts/coach_one both fill it, so
every stage below was reading a subject production never sees. A report that certifies a pipeline
which is not the shipping one is not a cheaper report — it is a report about something else.

Offline: run_ab is stubbed, so this asserts what the SUBJECT carries, not what a model says about it.

Run:  cd backend && pytest tests/test_inspect_subject.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from board_mcp import pipeline_inspect as pi


def _capture(monkeypatch):
    """Run _run_ab against a stubbed run_ab and hand back the SubjectBlock it built.

    Only `run_ab` is replaced, not the whole module: the REAL SubjectBlock has to build this, so a
    field that stops existing (or was never a field) fails here rather than passing against a fake."""
    import services.reasoner as reasoner

    seen = {}

    async def _fake_run_ab(image, subject, verdict_model=None):
        seen["subject"] = subject
        return "AB"

    monkeypatch.setattr(reasoner, "run_ab", _fake_run_ab)
    pi._ab_cache.clear()
    return seen


def test_the_last_line_is_the_utterance(monkeypatch):
    seen = _capture(monkeypatch)

    asyncio.run(pi._run_ab(b"photo", "a casual office day", None, ["I have a meeting", "is this ok for work"]))

    subject = seen["subject"]
    assert subject.utterance == "is this ok for work"
    # the whole conversation stays behind it — last-line is the CURRENT turn, not a replacement
    assert list(subject.situational_context) == ["I have a meeting", "is this ok for work"]


def test_a_single_line_is_both_the_utterance_and_the_context(monkeypatch):
    """Every scenario in the current bank is one line, so today last-line and the-whole-thing are
    the same string and no existing call site changes meaning."""
    seen = _capture(monkeypatch)

    asyncio.run(pi._run_ab(b"photo", None, None, ["how do I look"]))

    assert seen["subject"].utterance == "how do I look"
    assert list(seen["subject"].situational_context) == ["how do I look"]


def test_no_said_leaves_the_utterance_unset_rather_than_empty(monkeypatch):
    """None, not "" — an empty string is a turn in which he said nothing, which is a different
    claim from not having spoken."""
    seen = _capture(monkeypatch)

    asyncio.run(pi._run_ab(b"photo", "a wedding", "18C", None))

    assert seen["subject"].utterance is None
    assert list(seen["subject"].situational_context) == []


def test_the_occasion_and_weather_still_reach_the_subject(monkeypatch):
    """Guards the edit itself: the fields that were already there must survive it."""
    seen = _capture(monkeypatch)

    asyncio.run(pi._run_ab(b"photo", "a steakhouse dinner", "38F and clear", ["is this ok"]))

    s = seen["subject"]
    assert s.occasion == "a steakhouse dinner" and s.weather == "38F and clear"
    assert s.subject_type == "worn_outfit" and s.provenance == "camera"
