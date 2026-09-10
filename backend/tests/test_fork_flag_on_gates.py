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
from controller.handlers.rating_handlers import (
    RatingHandlersMixin,
    _build_fork_rating_user_msg,
    _divergence_record,
    _prod_disposition_from_score,
)
from services.reasoner.pipeline import run_ab
from services.reasoner.schema import PhaseRun, RawRef, SubjectBlock


async def _no_fit_read(image_bytes, model=None):
    """K12's focused fit call, stubbed to 'no fit data'. Flag-gated off by default, but a double that
    leaves it live reaches the API the day someone runs with EURA_K1_FOCUSED_FIT=1 and keys set."""
    return {}, PhaseRun("fit_read", "stub", "fitread-1", 0, 0, 0)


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

        def set_frame(self, b, **_):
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

    controller = SimpleNamespace(state=_State(), set_camera=lambda on: None, set_frame=lambda b, **_: None)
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
    async def fake_verdict(image_bytes, subject, perception, mechanics_knowledge_text="", model=None, **_):
        return _verdict(), PhaseRun("verdict", "m", "v", 0, 0, 0)

    async def fake_observation_room(image_bytes, subject, model=None, floor=None, **_):
        # **_ and the defaulted model deliberately: this double exists to assert the room half was
        # JUDGED, not to pin the call's arity. Every added input has broken it once (conversation at
        # (e), setting_facts at #530, the merge at #571), each time failing a test about something
        # else entirely.
        if not subject.occasion:
            return dict(_PERCEPTION), None, [], PhaseRun("perception", "gpt-4o", "obsroom-1", 0, 0, 0)
        situation_flag["called"] = True
        return (
            dict(_PERCEPTION),
            {"occasion_fit": "off", "what_clashes": "x", "bridge": ""},
            [],
            PhaseRun("perception", "gpt-4o", "obsroom-1", 0, 0, 0, merged_into="observation+room"),
        )

    monkeypatch.setattr(phases_mod, "run_verdict", fake_verdict)

    async def fake_floor(occasion, setting_facts=None, model=None):
        """STEP 1 stubbed to 'no floor'. Without this the double reaches the LIVE API: run_ab calls
        run_floor unconditionally, and a test that patches only run_observation_room still makes a
        real network call. It passed locally because a dev machine has keys, and failed on CI
        because CI does not -- which is the correct outcome and the reason CI caught it."""
        return None, None

    monkeypatch.setattr(phases_mod, "run_floor", fake_floor)
    monkeypatch.setattr(phases_mod, "run_fit_read", _no_fit_read)
    monkeypatch.setattr(phases_mod, "run_observation_room", fake_observation_room)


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

    me = SimpleNamespace(state=_St(), user_id="u", _frame_hash=lambda f=None: "HA")
    # Without this the run raised AttributeError, the voice path swallowed it, and this test still
    # asserted "UNSET" — passing green while proving nothing about F1 (board #494).
    me._compress_frame_for_vision = lambda *a, **kw: RatingHandlersMixin._compress_frame_for_vision(me, *a, **kw)
    # #530: bound REAL, not stubbed. The double has no _ensure_tier1_loaded, so the real method's
    # except-Exception path runs and returns {} — which is the resilience being asserted: a
    # memory failure must never take down a reasoner run, it just means THE ROOM asks.
    me._setting_facts_for_reasoner = lambda *a, **kw: RatingHandlersMixin._setting_facts_for_reasoner(me)

    async def fake_run_ab(image_bytes, subject, verdict_model=None, **_):
        me.state.current_frame = b"frameB"  # a NEW outfit arrived while A+B ran
        return SimpleNamespace()

    async def fake_run_c(ab, **kw):
        return SimpleNamespace(derived=SimpleNamespace(disposition="yes"), phase_runs=[])

    monkeypatch.setattr(reasoner_mod, "run_ab", fake_run_ab)
    monkeypatch.setattr(reasoner_mod, "run_c", fake_run_c)
    monkeypatch.setattr(reasoner_mod, "artifact_to_dict", lambda a: {"x": 1})
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "a night out", "how's this"))
    assert seen["verdict"] == "UNSET"  # F1: stale verdict NOT set — a newer frame superseded it


# --- F3: only one prewarm in flight at a time -------------------------------------------------
def test_prewarm_joins_the_run_already_in_flight(monkeypatch):
    """F3's concern (never two concurrent runs) survives; its ANSWER changed (board #497 R2).

    This used to assert that a second caller SKIPPED — which returned False, which on the text door
    is the retry line. So an impatient user mid-wait was told the read failed, and the retry he was
    asked for hit the same guard. A second caller now WAITS for the run already going: still exactly
    one pipeline run, but the answer arrives instead of a failure.
    """
    ran = {"n": 0}

    async def fake_run_ab(image_bytes, subject, verdict_model=None, **_):
        ran["n"] += 1
        await asyncio.sleep(0.05)  # long enough for the second caller to arrive mid-run
        return SimpleNamespace()

    async def fake_run_c(ab, **kw):
        return SimpleNamespace(derived=SimpleNamespace(disposition="almost"), phase_runs=[])

    monkeypatch.setattr(reasoner_mod, "run_ab", fake_run_ab)
    monkeypatch.setattr(reasoner_mod, "run_c", fake_run_c)
    monkeypatch.setattr(reasoner_mod, "artifact_to_dict", lambda a: {"derived": {"disposition": "almost"}})

    stored: dict = {"verdict": None, "hash": None}

    def _set_verdict(v, frame_hash=None):
        stored["verdict"] = v
        stored["hash"] = frame_hash

    me = SimpleNamespace(
        state=SimpleNamespace(
            current_frame=b"f",
            session_id="s",
            conversation_history=[],
            set_verdict=_set_verdict,
            get_verdict=lambda: stored["verdict"],
            get_verdict_frame_hash=lambda: stored["hash"],
        ),
        user_id="u",
        _frame_hash=lambda f=None: "H",
        _reasoner_ab_cache=None,
    )
    me._compute_and_store_verdict = lambda *a, **kw: RatingHandlersMixin._compute_and_store_verdict(me, *a, **kw)
    me._run_verdict_once = lambda *a, **kw: RatingHandlersMixin._run_verdict_once(me, *a, **kw)
    me._compress_frame_for_vision = lambda *a, **kw: RatingHandlersMixin._compress_frame_for_vision(me, *a, **kw)
    # #530: bound REAL, not stubbed. The double has no _ensure_tier1_loaded, so the real method's
    # except-Exception path runs and returns {} — which is the resilience being asserted: a
    # memory failure must never take down a reasoner run, it just means THE ROOM asks.
    me._setting_facts_for_reasoner = lambda *a, **kw: RatingHandlersMixin._setting_facts_for_reasoner(me)

    async def two_callers():
        first = asyncio.ensure_future(RatingHandlersMixin._fire_background_reasoner(me, "x", "y"))
        await asyncio.sleep(0)  # let the first claim the task handle
        second = await RatingHandlersMixin._compute_and_store_verdict(me, "x", "y", stage="text_sync")
        await first
        return second

    joined = asyncio.run(two_callers())
    assert ran["n"] == 1  # F3 holds: still ONE pipeline run, never two
    assert joined is True  # ...and the second caller got the answer, not a failure line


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


# --- F4: prod<->fork divergence MEASUREMENT (board #463 = measure first, no bounded wait) -------
def test_prod_disposition_bands():
    # prod is a yes-machine: 8 is its default 'good', so the measurement bands are generous.
    assert _prod_disposition_from_score(9) == "yes"
    assert _prod_disposition_from_score(8) == "yes"
    assert _prod_disposition_from_score(7) == "almost"
    assert _prod_disposition_from_score(6) == "almost"
    assert _prod_disposition_from_score(5) == "no"
    assert _prod_disposition_from_score(0) == "no"
    assert _prod_disposition_from_score(None) == "unknown"
    assert _prod_disposition_from_score("n/a") == "unknown"


def _div_verdict(disposition, occasion="a night out"):
    return {"derived": {"disposition": disposition}, "subject": {"occasion": occasion}}


def test_divergence_record_flags_disagreement():
    # prod 8 -> 'yes' but fork -> 'almost' == the cross-beat flip a user could actually see
    rec = _divergence_record({"score": 8}, _div_verdict("almost"))
    assert rec["diverged"] is True
    assert rec["prod_disposition"] == "yes"
    assert rec["fork_disposition"] == "almost"
    assert rec["prod_score"] == 8
    assert rec["occasion"] == "a night out"


def test_divergence_record_agreement_not_flagged():
    rec = _divergence_record({"score": 8}, _div_verdict("yes"))
    assert rec["diverged"] is False
    assert rec["prod_disposition"] == "yes"


def test_divergence_record_none_without_a_readable_verdict():
    assert _divergence_record({"score": 8}, None) is None  # no verdict
    assert _divergence_record({"score": 8}, {}) is None  # no derived.disposition
    assert _divergence_record({"score": 8}, {"derived": {}}) is None  # disposition absent
    # missing prod score still records (prod_disposition 'unknown'), so it's never silently dropped
    rec = _divergence_record({}, _div_verdict("almost"))
    assert rec is not None and rec["prod_disposition"] == "unknown" and rec["diverged"] is True


# --- F6: score-keyed proactive hint suppressed on a fork turn ----------------------------------
def test_narration_sets_fork_flag_reset_then_set_on_engage():
    import inspect

    src = inspect.getsource(RatingHandlersMixin._narrate_rating_coaching)
    assert "self._last_narration_used_fork = False" in src  # reset every call
    assert "self._last_narration_used_fork = True" in src  # set only when the fork verdict is voiced


def test_both_proactive_hint_sites_are_fork_guarded():
    import inspect

    src = inspect.getsource(RatingHandlersMixin)
    # every _add_proactive_hint call on the rating path is guarded by the fork-voiced flag, so a fork
    # line is never followed by a contradicting score-keyed hint.
    hint_lines = [ln for ln in src.splitlines() if "_add_proactive_hint(response_text" in ln]
    assert hint_lines, "expected proactive-hint call sites to inspect"
    guarded = src.count('not getattr(self, "_last_narration_used_fork"')
    assert guarded >= len(hint_lines), f"{len(hint_lines)} hint sites but only {guarded} fork guards"


# --- F4 re-fire: the deep-read cache-hit path re-warms the reasoner ----------------------------
def test_deep_read_cache_hit_rewarms_reasoner():
    """A failed first prewarm must still let the considered read engage on a later beat. The flag
    half of this assertion went with the flag (board #711); the re-warm is now unconditional."""
    import inspect

    src = inspect.getsource(RatingHandlersMixin._rate_or_analyze_outfit)
    hit = src.split("Deep-read cache hit")[1].split("_narrate_from_stashed_rating")[0]
    assert "_fire_background_reasoner" in hit
    assert "coaching_fork_enabled" not in hit, "the flag is deleted; this branch must not gate on it"


# --- F6 behavioral: the real stashed-rating call site honours the fork-voiced flag -------------
def _stashed_self(*, fork_voiced: bool, hint_calls: dict):
    """A minimal `self` for RatingHandlersMixin._narrate_from_stashed_rating — stubs the heavy
    narration + hint collaborators but runs the REAL method body (the F6 gate we are testing)."""

    class _State:
        def __init__(self):
            self.last_rating = {"score": 8}  # prod 'yes' — the hint would say "this is working!"
            self.context = {}

        def set_flow(self, _flow):
            pass

    async def _fake_narrate(**kw):
        me._last_narration_used_fork = fork_voiced  # what the fork engage would set this turn
        return "almost — swap the sneakers"  # a fork-style read that a 'yes' hint would contradict

    def _fake_hint(resp, ctx, data):
        hint_calls["n"] += 1
        return resp + " [HINT]"

    me = SimpleNamespace(
        state=_State(),
        fsm=None,
        modality="text",  # non-voice -> the hint path is live (this is the MMS-shaped door)
        _narrate_rating_coaching=_fake_narrate,
        _add_proactive_hint=_fake_hint,
    )
    return me


def test_stashed_rating_suppresses_hint_when_fork_voiced():
    calls = {"n": 0}
    me = _stashed_self(fork_voiced=True, hint_calls=calls)
    out = asyncio.run(
        RatingHandlersMixin._narrate_from_stashed_rating(me, "how's this", False, {"occasion": "a night out"})
    )
    assert calls["n"] == 0  # F6: fork voiced -> no contradicting score-keyed hint appended
    assert "[HINT]" not in out["response"]


def test_stashed_rating_keeps_hint_when_prod_voiced():
    calls = {"n": 0}
    me = _stashed_self(fork_voiced=False, hint_calls=calls)
    out = asyncio.run(
        RatingHandlersMixin._narrate_from_stashed_rating(me, "how's this", False, {"occasion": "a night out"})
    )
    assert calls["n"] == 1  # prod voiced -> the hint is untouched (byte-identical prod behaviour)
    assert "[HINT]" in out["response"]
