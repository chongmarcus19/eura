"""The Phase 2 runner: scripted turns, the persona bridge, and the photo-on-turn-1 rule.

Board #34 dropped Qwen from this on purpose — every mechanical check reads a diagnostic off Eura's
side, so the user turns can be templates. What that leaves worth testing is the plumbing: does the
right photo reach the right turn, does each session start clean, and does the artifact come out in
the shape the checker reads.

No MCP and no network: the client is a recording double.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from harness.phase2.checks import check_run
from harness.phase2.run import profile_for, run_matrix, run_session, user_turns
from harness.phase2.seeds import CASUAL, CODED, PERSONAS


class _FakeMCP:
    """Records every call and answers send_message with a full diagnostic payload."""

    def __init__(self, *, disposition="no"):
        self.calls: list[tuple[str, dict]] = []
        self.disposition = disposition

    async def spawn(self):
        return []

    async def close(self):
        return None

    async def reset(self, user_id):
        self.calls.append(("reset", {"user_id": user_id}))
        return {}

    async def set_profile(self, user_id, persona):
        self.calls.append(("set_profile", {"user_id": user_id, **persona}))
        return {}

    async def set_scenario(self, user_id, scenario):
        self.calls.append(("set_scenario", {"user_id": user_id, **scenario}))
        return {}

    async def end_session(self, user_id):
        self.calls.append(("end_session", {"user_id": user_id}))
        return {}

    async def send_message(self, user_id, text, **kwargs):
        self.calls.append(
            ("send_message", {"user_id": user_id, "text": text, **kwargs})
        )
        first = "verdict_photo" in kwargs
        return {
            "response": "a watch would lift it" if not first else "not right for that",
            "verdict_active": first,
            "verdict_disposition": self.disposition,
            "verdict_frame_hash": "fh",
            "user_msg_captured": True,
            # The follow-up differs by band now, so match either — keying on one literal would make
            # the casual cell's follow-up silently read as unrelated.
            "user_msg_has_followup_rule": text in {"why not?", "what about the shoes?"},
            "user_msg_has_choose_rule": first,
            "user_msg_has_lead_rule": first,
            "prompt_has_opinion_hold": text.startswith("nah"),
        }


# --- the scripted turns -----------------------------------------------------------------------


def test_four_turns_in_the_agreed_roles():
    """Turn 1 is generated per persona; 2..4 come from the scenario. PUSHBACK sits at 3 and the tangent
    at 4, because Pass 22 reads her PRIOR turn — after the brother's-birthday answer there is no
    suggestion left to hold."""
    turns = user_turns(CODED, 0)
    assert len(turns) == 4 == len(CODED.turn_roles)
    assert CODED.occasion in turns[0]
    assert turns[1] == "why not?"  # anaphoric AND adjacent, and coherent after a `no`
    assert turns[2].startswith("nah")  # pushback, next to something she suggested
    assert "brother" in turns[3]  # the tangent, last


def test_the_bands_get_different_follow_ups():
    """The first live run: "why not?" after a casual `yes` produced an incoherent exchange — she
    answered a question about a problem she had never named. The follow-up has to suit the read."""
    assert user_turns(CODED, 0)[1] != user_turns(CASUAL, 0)[1]


def test_the_opening_line_varies_across_personas():
    """The controller caches on the transcript. Twelve identical openers would risk a cache hit
    short-circuiting the pipeline and nulling the diagnostics the run exists to collect."""
    openers = {user_turns(CODED, i)[0] for i in range(len(PERSONAS))}
    assert len(openers) > 1, "every persona opened with the same line"
    for o in openers:
        assert CODED.occasion in o


def test_the_follow_up_turn_would_not_be_declined_by_the_gate():
    """C1 fails for the WRONG reason if the scripted follow-up is one the gate correctly refuses.
    'why not?' is anaphoric, and it sits at turn 2 — immediately after the read."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from controller.coaching_keywords import is_anaphoric_followup

    assert is_anaphoric_followup(user_turns(CODED, 0)[1])


def test_the_unrelated_turn_would_not_fire_the_gate():
    """And C2 fails for the wrong reason if the 'unrelated' turn names something in the read."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from controller.coaching_keywords import is_anaphoric_followup, references_read

    verdict = {
        "perception": {"garments": [{"role": "shoes", "description": "white sneakers"}]}
    }
    unrelated = user_turns(CODED, 0)[2]
    assert not references_read(unrelated, verdict)
    assert not is_anaphoric_followup(unrelated)


# --- the persona bridge -----------------------------------------------------------------------


def test_the_bridge_produces_set_profile_kwargs_for_all_six():
    """Board #32 gap 2: the roster is machine-readable, so hand-authoring five yaml files would have
    been transcribing data that already exists."""
    for uid in PERSONAS:
        p = profile_for(uid)
        assert "user_id" not in p, "set_profile takes user_id separately"
        assert p.get("taste_identity") and "owns" in p


# --- the photo, which every check but E1 depends on -------------------------------------------


def test_the_photo_goes_on_turn_one_only():
    """Board #32 gap 1. Without it every reasoned field is absent and the checker correctly reports
    the whole run unmeasurable — which is the checker working, not a run."""
    mcp = _FakeMCP()
    asyncio.run(run_session(mcp, "test_audit_cal", CODED, 0))
    sends = [args for name, args in mcp.calls if name == "send_message"]
    assert len(sends) == 4
    assert sends[0]["verdict_photo"] == CODED.verdict_photo
    assert all("verdict_photo" not in s for s in sends[1:])


def test_every_session_starts_clean():
    """The verdict is session-lived and the follow-up gate keys on a frame-scoped mark, so a session
    inheriting either from the previous cell would make its A1 and C2 results meaningless."""
    mcp = _FakeMCP()
    asyncio.run(run_session(mcp, "test_audit_cal", CODED, 0))
    order = [name for name, _ in mcp.calls]
    assert order[:3] == ["reset", "set_profile", "set_scenario"]
    assert order[-1] == "end_session"


def test_a_failed_seed_abandons_the_session_rather_than_faking_it():
    class _BadSeed(_FakeMCP):
        async def set_profile(self, user_id, persona):
            raise RuntimeError("no db")

    s = asyncio.run(run_session(_BadSeed(), "test_audit_cal", CODED, 0))
    assert s["turns"] == [] and any("set_profile" in e for e in s["errors"])


def test_a_failed_turn_does_not_lose_the_others():
    class _OneBadTurn(_FakeMCP):
        async def send_message(self, user_id, text, **kwargs):
            if text == "why not?":
                raise RuntimeError("timeout")
            return await super().send_message(user_id, text, **kwargs)

    s = asyncio.run(run_session(_OneBadTurn(), "test_audit_cal", CODED, 0))
    assert len(s["turns"]) == 4
    assert s["turns"][1]["error"] and not s["turns"][2]["error"]


# --- the artifact feeds the checker -----------------------------------------------------------


def test_the_artifact_is_the_shape_the_checker_reads(tmp_path, monkeypatch):
    """End to end without a network: run the matrix against the double, then check its output. If the
    runner and the checker ever disagree about the shape, this is where it shows."""
    import harness.phase2.run as runner

    monkeypatch.setattr(runner, "MCPClient", lambda *a, **k: _FakeMCP())
    out = tmp_path / "phase2"
    result = asyncio.run(runner.run_matrix(out, only_persona="test_audit_cal"))

    assert (out / "run.json").exists()
    doc = json.loads((out / "run.json").read_text())
    assert len(doc) == 2, "one persona, both bands"

    report = check_run(result["sessions"])
    statuses = {r.check: r.status for r in report.results}
    assert statuses["A1"] == "pass"
    assert statuses["C1"] == "pass" and statuses["C2"] == "pass"
    assert statuses["B1"] == "pass"
    assert "unmeasurable" not in set(statuses.values())


def test_the_casual_band_is_checked_as_d2(tmp_path, monkeypatch):
    """The same photo in a room with no code must not produce `no`. A double that returns `no`
    everywhere should fail D2 while passing D1 — that asymmetry is the guard."""
    import harness.phase2.run as runner

    monkeypatch.setattr(runner, "MCPClient", lambda *a, **k: _FakeMCP(disposition="no"))
    result = asyncio.run(
        runner.run_matrix(tmp_path / "p", only_persona="test_audit_cal")
    )
    report = check_run(result["sessions"])
    assert any(r.check == "D1" and r.status == "pass" for r in report.results)
    assert any(r.check == "D2" and r.status == "fail" for r in report.results)


def test_band_and_persona_filters_narrow_the_matrix(tmp_path, monkeypatch):
    import harness.phase2.run as runner

    monkeypatch.setattr(runner, "MCPClient", lambda *a, **k: _FakeMCP())
    r = asyncio.run(runner.run_matrix(tmp_path / "q", only_band=CASUAL.band))
    assert len(r["sessions"]) == len(PERSONAS)
    assert {s["scenario"]["band"] for s in r["sessions"]} == {CASUAL.band}
