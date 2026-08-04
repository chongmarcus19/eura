"""Partial re-run (c2, board #467c): when the FRAME is unchanged but the occasion was refined
(defer-and-ask resolved 'a night out' -> 'a night out — a cocktail bar'), reuse the cached A+B
(perception + taste-blind verdict, occasion-INDEPENDENT, the ~35s) and re-run ONLY situation + C —
~12s instead of a fresh ~42s pipeline. Controlled by frame identity: same frame hash -> partial;
a new outfit (hash miss) -> full re-run + re-cache.

Pure, no network — run_ab / run_c / rerun_situation_only / run_situation are stubbed.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import services.reasoner as reasoner_mod
from controller.handlers.rating_handlers import RatingHandlersMixin


# --- the pipeline primitive: reuse verdict, re-run situation ----------------------------------
def test_rerun_situation_only_reuses_ab_reruns_situation(monkeypatch):
    from services.reasoner import pipeline as P
    from services.reasoner.schema import PhaseRun, RawRef, SubjectBlock

    async def fake_situation(perception_d, occasion, weather, conversation=None, setting_facts=None, **_):
        assert occasion == "a night out — a cocktail bar"  # re-run for the REFINED occasion
        return (
            {
                "occasion_fit": "off",
                "what_clashes": "shorts",
                "bridge": "swap to trousers",
                "needs_clarification": False,
            },
            PhaseRun("situation", "m", "s", 100, 0, 0),
        )

    monkeypatch.setattr(P.phases, "run_situation", fake_situation)
    cached_ab = SimpleNamespace(
        perception_d={"p": 1},
        perception="PERC",
        verdict_d={"v": 1},
        verdict="VERD",
        perception_run="PR",
        verdict_run="VR",
        situation_run="SR_old",
    )
    subj = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        garments=[],
        occasion="a night out — a cocktail bar",
        raw_ref=RawRef(),
    )
    new_ab = asyncio.run(P.rerun_situation_only(cached_ab, subj))
    assert new_ab.verdict == "VERD"  # B reused (NOT recomputed — the ~30s call is skipped)
    assert new_ab.perception == "PERC"  # A reused
    assert new_ab.situation.occasion_fit == "off"  # situation re-run for the refined occasion
    assert new_ab.situation.bridge == "swap to trousers"


def test_rerun_situation_only_no_occasion_skips_call_uses_structural_on(monkeypatch):
    """Parity with run_ab's no-occasion branch: if the refined subject somehow carries NO occasion,
    rerun_situation_only must NOT call the situation model (nothing to be wrong for) and must emit the
    STRUCTURAL occasion_fit='on' + a zero PhaseRun — so phase_runs shape stays stable and the safety
    'never veto an unconstrained turn' holds without depending on the model. Mirrors run_ab:435-437."""
    from services.reasoner import pipeline as P
    from services.reasoner.schema import RawRef, SubjectBlock

    called = {"situation": False}

    async def fake_situation(perception_d, occasion, weather, conversation=None, setting_facts=None, **_):
        called["situation"] = True
        return ({}, None)

    monkeypatch.setattr(P.phases, "run_situation", fake_situation)
    cached_ab = SimpleNamespace(
        perception_d={"p": 1},
        perception="PERC",
        verdict_d={"v": 1},
        verdict="VERD",
        perception_run="PR",
        verdict_run="VR",
        situation_run="SR_old",
    )
    subj = SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        garments=[],
        occasion="",  # no occasion stated
        raw_ref=RawRef(),
    )
    new_ab = asyncio.run(P.rerun_situation_only(cached_ab, subj))
    assert called["situation"] is False  # the ~3s situation call is SKIPPED, not run on an empty occasion
    assert new_ab.situation.occasion_fit == "on"  # structural 'on', not model-derived
    assert new_ab.situation.what_clashes == "" and new_ab.situation.bridge == ""
    assert new_ab.situation_run.latency_ms == 0  # zero PhaseRun keeps phase_runs shape stable
    assert new_ab.verdict == "VERD" and new_ab.perception == "PERC"  # A+B still reused


def _stub_reasoner(monkeypatch, calls):
    async def fake_run_ab(image_bytes, subject, verdict_model=None, **_):
        calls["run_ab"] += 1
        return SimpleNamespace(tag="AB")

    async def fake_rerun(cached_ab, subject):
        calls["rerun"] += 1
        return SimpleNamespace(tag="PARTIAL", reused=cached_ab)

    async def fake_run_c(ab, **kw):
        calls["ab_into_c"] = ab.tag
        return SimpleNamespace(derived=SimpleNamespace(disposition="almost"), phase_runs=[])

    monkeypatch.setattr(reasoner_mod, "run_ab", fake_run_ab)
    monkeypatch.setattr(reasoner_mod, "rerun_situation_only", fake_rerun)
    monkeypatch.setattr(reasoner_mod, "run_c", fake_run_c)
    monkeypatch.setattr(reasoner_mod, "artifact_to_dict", lambda a: {"d": a.derived.disposition})


async def _no_setting_facts():
    """The routing fixtures carry no memory; THE ROOM simply gets nothing and asks."""
    return {}


def _me(frame_hash="H1"):
    me = SimpleNamespace(
        state=SimpleNamespace(
            current_frame=b"F",
            session_id="s",
            set_verdict=lambda v, frame_hash=None: None,
            get_verdict=lambda: None,
            get_verdict_frame_hash=lambda: None,
        ),
        user_id="u",
        _frame_hash=lambda f=None: frame_hash,
        # Compression is a passthrough here (board #513): these tests are about PIPELINE ROUTING —
        # partial vs full re-run, verdict stashing — not about image bytes. A passthrough keeps the
        # frame identity they assert on intact while satisfying the call.
        _compress_frame_for_vision=lambda f=None: f,
        # #530: stubbed rather than bound, for the same reason compression is a passthrough here —
        # these tests are about PIPELINE ROUTING (partial vs full re-run), not memory. An empty dict
        # is the honest value: no tier-1 memory exists in this fixture.
        _setting_facts_for_reasoner=_no_setting_facts,
    )
    # R2 (board #497): the entry points are thin coordinators over _run_verdict_once now. Bind BOTH
    # so these doubles exercise the real delegation — a wrapper that stopped calling through would
    # otherwise still look green here.
    me._compute_and_store_verdict = lambda *a, **kw: RatingHandlersMixin._compute_and_store_verdict(me, *a, **kw)
    me._run_verdict_once = lambda *a, **kw: RatingHandlersMixin._run_verdict_once(me, *a, **kw)
    return me


# --- _fire_background_reasoner picks partial vs full by frame identity -------------------------
def test_first_run_is_full_and_caches_ab(monkeypatch):
    calls = {"run_ab": 0, "rerun": 0}
    _stub_reasoner(monkeypatch, calls)
    me = _me("H1")
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "a night out", "hi"))
    assert calls["run_ab"] == 1 and calls["rerun"] == 0  # no cache -> full A+B
    assert me._reasoner_ab_cache[0] == "H1"  # cached for this frame
    assert calls["ab_into_c"] == "AB"  # the full A+B flows into C


def test_same_frame_occasion_change_is_partial(monkeypatch):
    calls = {"run_ab": 0, "rerun": 0}
    _stub_reasoner(monkeypatch, calls)
    me = _me("H1")
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "a night out", "hi"))  # full, caches (H1, AB)
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "a night out — a cocktail bar", "hi"))  # partial
    assert calls["run_ab"] == 1  # A+B NOT recomputed on the refined-occasion re-warm
    assert calls["rerun"] == 1  # situation-only re-run instead
    assert calls["ab_into_c"] == "PARTIAL"  # the partial A+B flows into C


def test_new_frame_forces_full_rerun(monkeypatch):
    calls = {"run_ab": 0, "rerun": 0}
    _stub_reasoner(monkeypatch, calls)
    me = _me("H2")  # current frame hashes to H2
    me._reasoner_ab_cache = ("H1", SimpleNamespace(tag="OLD"))  # cache is for a DIFFERENT (old) frame
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "a night out", "hi"))
    assert calls["run_ab"] == 1 and calls["rerun"] == 0  # hash mismatch -> full re-run, not partial
    assert me._reasoner_ab_cache[0] == "H2"  # re-cached for the new frame
