"""Fork flag-ON correctness gates (fable review of #470). Two fixes that must hold before the fork
flag is ever set to 1:

  A. a NEW camera invocation frame supersedes any stale reasoner verdict, so the fork never voices the
     PREVIOUS outfit's read for a new look.
  B. run_ab SKIPS the situation call when no occasion is stated — occasion_fit is 'on' STRUCTURALLY,
     so the "never wrongly veto an unconstrained turn" safety does not rest on the model obeying a prompt.

Pure, no network/DB (real fire_knowledge over the corpus is CPU-only; the phase LLM calls are stubbed).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import services.reasoner as reasoner_mod
import services.reasoner.phases as phases_mod
from controller.camera_transport import receive_invocation_frame
from controller.handlers.rating_handlers import RatingHandlersMixin, _build_fork_rating_user_msg
from services.reasoner.pipeline import run_ab
from services.reasoner.schema import PhaseRun, RawRef, SubjectBlock


# --- FIX A: new frame supersedes a stale verdict -----------------------------------------------
def test_new_invocation_frame_supersedes_stale_verdict():
    seen = {"verdict_set_to": "UNSET", "frame": None}

    class _State:
        def record_camera_event(self, kind):
            pass

        def set_verdict(self, v):
            seen["verdict_set_to"] = v

    class _Controller:
        def __init__(self):
            self.state = _State()

        def set_camera(self, on):
            pass

        def set_frame(self, b):
            seen["frame"] = b

    ok = receive_invocation_frame(_Controller(), b"newframe")
    assert ok is True
    assert seen["frame"] == b"newframe"  # the photo landed
    assert seen["verdict_set_to"] is None  # ...and the previous outfit's verdict was cleared


def test_supersede_failure_never_costs_the_frame():
    # set_verdict blowing up must not fail the invocation (a broken supersede can't drop the photo).
    class _State:
        def record_camera_event(self, kind):
            pass

        def set_verdict(self, v):
            raise RuntimeError("boom")

    controller = SimpleNamespace(state=_State(), set_camera=lambda on: None, set_frame=lambda b: None)
    assert receive_invocation_frame(controller, b"frame") is True


# --- FIX B: skip the situation call when no occasion -------------------------------------------
_PERCEPTION = {
    "garments": [{"role": "top", "description": "white tee", "colors": ["white"], "fit_descriptors": ["relaxed"]}],
    "palette": ["white"],
    "framing": {"read_confidence": "high", "occluded": [], "full_body_visible": True},
}


def _verdict():
    return {
        "direction_read": "casual",
        "aesthetic": ["classic"],
        "aesthetic_note": None,
        "intent": "casual",
        "whats_carrying_it": "the tee",
        "mechanics": {
            m: {"assessment": "ok", "status": "working", "evidence": "e"}
            for m in ("proportion", "color", "fit", "layering")
        },
        "occasion_read": "casual",
        "occasion_floor": {"resolved": None, "for_occasion": None, "conditional": {"casual": "pass"}},
        "breaks": [],
        "verdict": {"judgment": "solid"},
    }


def _install(monkeypatch, situation_flag):
    async def fake_perception(image_bytes, subject):
        return dict(_PERCEPTION), PhaseRun("perception", "gpt-4o", "p", 0, 0, 0)

    async def fake_verdict(image_bytes, subject, perception, mechanics_knowledge_text=""):
        return _verdict(), PhaseRun("verdict", "m", "v", 0, 0, 0)

    async def fake_situation(perception, occasion, weather=None):
        situation_flag["called"] = True
        return {"occasion_fit": "off", "what_clashes": "x", "bridge": ""}, PhaseRun("situation", "m", "s", 0, 0, 0)

    monkeypatch.setattr(phases_mod, "run_perception", fake_perception)
    monkeypatch.setattr(phases_mod, "run_verdict", fake_verdict)
    monkeypatch.setattr(phases_mod, "run_situation", fake_situation)


def _subject(occasion):
    return SubjectBlock(subject_type="worn_outfit", provenance="camera", occasion=occasion, raw_ref=RawRef())


def test_run_ab_skips_situation_when_no_occasion(monkeypatch):
    flag = {"called": False}
    _install(monkeypatch, flag)
    ab = asyncio.run(run_ab(b"jpg", _subject(None)))
    assert flag["called"] is False  # situation call SKIPPED — nothing to be wrong for
    assert ab.situation.occasion_fit == "on"  # structural default; can never veto
    assert [r.phase for r in (ab.perception_run, ab.verdict_run, ab.situation_run)] == [
        "perception",
        "verdict",
        "situation",
    ]  # phase-run shape stays stable (synthetic situation run)


def test_run_ab_runs_situation_when_occasion_present(monkeypatch):
    flag = {"called": False}
    _install(monkeypatch, flag)
    ab = asyncio.run(run_ab(b"jpg", _subject("a wedding")))
    assert flag["called"] is True  # occasion stated -> the situation layer runs
    assert ab.situation.occasion_fit == "off"


# --- F1: a late prewarm must NOT resurrect a superseded verdict --------------------------------
def test_prewarm_discards_when_frame_superseded(monkeypatch):
    seen = {"verdict": "UNSET"}

    class _St:
        def __init__(self):
            self.current_frame = b"frameA"

        def set_verdict(self, v):
            seen["verdict"] = v

    me = SimpleNamespace(state=_St(), user_id="u")

    async def fake_run(**kw):
        me.state.current_frame = b"frameB"  # a NEW outfit arrived while the reasoner ran
        return SimpleNamespace(derived=SimpleNamespace(disposition="yes"))

    monkeypatch.setattr(reasoner_mod, "run_outfit_photo", fake_run)
    monkeypatch.setattr(reasoner_mod, "artifact_to_dict", lambda a: {"x": 1})
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "a night out", "how's this"))
    assert seen["verdict"] == "UNSET"  # F1: stale verdict NOT set — a newer frame superseded it


# --- F3: only one prewarm in flight at a time -------------------------------------------------
def test_prewarm_skips_when_already_inflight(monkeypatch):
    ran = {"n": 0}

    async def fake_run(**kw):
        ran["n"] += 1
        return SimpleNamespace(derived=SimpleNamespace(disposition="yes"))

    monkeypatch.setattr(reasoner_mod, "run_outfit_photo", fake_run)
    me = SimpleNamespace(
        state=SimpleNamespace(current_frame=b"f", set_verdict=lambda v: None),
        user_id="u",
        _reasoner_prewarm_inflight=True,  # one is already running
    )
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "x", "y"))
    assert ran["n"] == 0  # F3: skipped — a prewarm is already in flight


# --- F2 + F5: the narrator guards --------------------------------------------------------------
def _narr_verdict(disposition, occasion, *, fixes=None, situation=None):
    return {
        "derived": {"disposition": disposition},
        "subject": {"occasion": occasion},
        "situation_block": situation or {},
        "verdict_block": {"verdict": {"judgment": "j"}, "whats_carrying_it": "the tee", "breaks": []},
        "fit_block": {"fixes": fixes or []},
    }


def test_narrator_falls_back_on_occasion_mismatch():
    # verdict computed for 'casual', voiced on a 'a wedding' turn -> prod fallback (F2)
    v = _narr_verdict("almost", "casual", fixes=[{"fix": "swap the shoes"}])
    assert _build_fork_rating_user_msg(v, "x", "a wedding", False, True) is None
    # matching occasion -> engages
    assert _build_fork_rating_user_msg(v, "x", "casual", False, True) is not None


def test_narrator_falls_back_on_empty_occasion_content():
    # occasion-driven 'no' with blank bridge AND blank what_clashes -> nothing to voice -> fallback (F5)
    v = _narr_verdict("no", "a wedding", situation={"occasion_fit": "off", "bridge": "", "what_clashes": ""})
    assert _build_fork_rating_user_msg(v, "x", "a wedding", False, True) is None
