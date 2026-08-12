"""The sixth stage: the spoken line, read off the same run as the other five (board #700).

Offline. `_run_full` and the controller are both stubbed, so what is under test is the three
properties the report depends on — the line is cached per (run, utterance, analysis_mode), used_fork
comes back on every row, and a narration that fell through to the fallback says so — rather than
whether a model writes a good sentence.

Run:  cd backend && pytest tests/test_inspect_coaching.py -q
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from board_mcp import pipeline_inspect as pi

FALLBACK = "Give me another second on that one — my read didn't come together."


class _FakeState:
    def __init__(self):
        self.verdict = None

    def set_verdict(self, verdict, frame_hash=None):
        self.verdict = verdict


class _FakeController:
    """Stands in for MiraController. `lines` is a queue so a second call can return DIFFERENT words
    for the identical question — which is the exact behaviour the cache exists to pin."""

    lines: list[str] = []
    used_fork = True
    calls: list[dict] = []

    def __init__(self, user_id, modality="voice"):
        self.user_id = user_id
        self.modality = modality
        self.state = _FakeState()
        self._last_narration_used_fork = False
        self.persona_llm = type("C", (), {"model": "claude-sonnet-4-6"})()

    async def _narrate_rating_coaching(self, base_response, score_result, user_input, analysis_mode, occasion, **kw):
        type(self).calls.append(
            {"user_id": self.user_id, "user_input": user_input, "analysis_mode": analysis_mode, "occasion": occasion}
        )
        self._last_narration_used_fork = type(self).used_fork
        return type(self).lines.pop(0) if type(self).lines else "that jacket is doing the work here"

    def _rating_narration_fallback(self, base_response):
        return FALLBACK


@pytest.fixture
def stub(monkeypatch):
    """Stub the pipeline and the controller; keep the real resolve_user_id and the real cache."""

    async def _fake_run_full(image, user_id, occasion, weather, said, verdict_model=None, fit_model=None):
        return f"artifact::{user_id}"

    # The reasoned-coaching flag defaults OFF, and with it off the tool refuses by design (below).
    # Every test in this file is about what happens when it is ON.
    monkeypatch.setenv("EURA_REASONED_COACHING", "1")

    controller_mod = type(sys)("controller.mira_controller")
    controller_mod.MiraController = _FakeController
    reasoner_mod = type(sys)("services.reasoner")
    reasoner_mod.artifact_to_dict = lambda art: {"artifact": art}

    monkeypatch.setattr(pi, "_run_full", _fake_run_full)
    monkeypatch.setitem(sys.modules, "controller.mira_controller", controller_mod)
    monkeypatch.setitem(sys.modules, "services.reasoner", reasoner_mod)
    pi._coach_cache.clear()
    _FakeController.calls = []
    _FakeController.lines = []
    _FakeController.used_fork = True
    return _FakeController


def _coach(**kw):
    args = {
        "image": b"photo",
        "user_id": "test_audit_jordan",
        "occasion": "a casual office day",
        "weather": None,
        "said": ["is this ok for work"],
    }
    args.update(kw)
    return asyncio.run(
        pi._run_coaching(
            args["image"],
            args["user_id"],
            args["occasion"],
            args["weather"],
            args["said"],
            args.get("analysis_mode", False),
        )
    )


def test_the_same_question_in_the_same_run_returns_the_same_words(stub):
    """The v1 requirement. Coaching is a second LLM call, so without this a regenerated report shows
    the line move while every layer above it stays put."""
    stub.lines = ["the navy blazer is carrying this", "SECOND, DIFFERENT LINE"]

    first = _coach()
    second = _coach()

    assert first["spoken"] == second["spoken"] == "the navy blazer is carrying this"
    assert first["cache"] == "fresh" and second["cache"] == "hit"
    assert len(stub.calls) == 1, "the second call must not reach the narrator at all"


def test_a_changed_utterance_is_a_new_question_and_gets_a_fresh_answer(stub):
    """The cache pins the ANSWER to an identical question, never the ability to answer a new one —
    the framing that settled Marcus's 'does this stop her changing her mind' question."""
    stub.lines = ["first answer", "second answer"]

    a = _coach(said=["is this ok for work"])
    b = _coach(said=["what about for a date"])

    assert a["spoken"] == "first answer" and b["spoken"] == "second answer"
    assert b["cache"] == "fresh" and len(stub.calls) == 2


def test_analysis_mode_is_part_of_the_key_and_defaults_to_false(stub):
    stub.lines = ["voice line", "score line"]

    voice = _coach()
    scored = _coach(analysis_mode=True)

    assert voice["analysis_mode"] is False, "the audit grades the voice path, not the score-led one"
    assert scored["spoken"] == "score line" and scored["cache"] == "fresh"
    assert [c["analysis_mode"] for c in stub.calls] == [False, True]


def test_two_personas_are_two_cache_entries(stub):
    """The acceptance test CD cares about lives here structurally: if both personas shared one entry,
    the report's persona-differentiation column would be comparing a line against itself."""
    stub.lines = ["jordan's line", "miles's line"]

    jordan = _coach(user_id="test_audit_jordan")
    miles = _coach(user_id="test_audit_miles")

    assert jordan["spoken"] != miles["spoken"]
    # the slug is resolved before the controller is built, so the controller is per-person
    assert stub.calls[0]["user_id"] == "e0fda843-8085-5a4c-8062-0eccab7ebd45"
    assert stub.calls[0]["user_id"] != stub.calls[1]["user_id"]


def test_the_narrator_falling_back_is_not_reported_as_coaching(stub):
    """The ONLY honesty bit left after board #711 deleted the flag and used_fork with it. A failed
    model call returns the narrator fallback line, which reads like a real (bad) coaching line and
    would be graded as one."""
    stub.lines = [FALLBACK]

    out = _coach()

    assert out["narration_failed"] is True
    assert "used_fork" not in out, "one coaching path means no branch left to have taken wrongly"


def test_a_real_line_is_not_flagged_as_a_fallback(stub):
    stub.lines = ["the proportions are doing the work here"]
    assert _coach()["narration_failed"] is False


def test_the_row_carries_its_own_caveats(stub):
    out = _coach()
    assert out["one_sample"] is True
    assert out["model"] == "claude-sonnet-4-6"
    assert out["occasion_known"] is True


def test_no_occasion_is_reported_as_unknown(stub):
    assert _coach(occasion=None)["occasion_known"] is False


def test_the_utterance_handed_to_the_narrator_is_the_last_line(stub):
    _coach(said=["I have a meeting", "is this ok for work"])
    assert stub.calls[0]["user_input"] == "is this ok for work"


def test_the_tool_is_registered_and_returns_errors_as_data():
    from board_mcp import server as s

    assert "inspect_coaching" in {t.name for t in asyncio.run(s.mcp.list_tools())}
    out = asyncio.run(s.inspect_coaching(image="no_such_photo_anywhere", user_id="test_audit_jordan"))
    assert "error" in out
