"""P4.1 async pre-warm (board #442/#450): the reasoner runs in the BACKGROUND off the frame and
stashes its verdict via set_verdict, so the fork's considered read is ready by the user's next beat.

These test the fire-and-forget runner in isolation (no controller, no LLM): it sets the verdict on
success, is a no-op with no frame, and NEVER raises — a reasoner failure must not cost the voice turn.

Since c2 (board #467c) the runner composes run_ab + run_c directly (so it can partial-re-run via the
A/B cache); these stub those two calls rather than run_outfit_photo.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import services.reasoner as reasoner_mod
from controller.handlers.rating_handlers import RatingHandlersMixin


class _State:
    def __init__(self, frame):
        self.current_frame = frame
        self.session_id = "s1"
        self.verdict = "UNSET"

    def set_verdict(self, v, frame_hash=None):
        # frame_hash added at board #484 Q1 — the prewarm stamps the photo's fingerprint alongside
        # the verdict so the narrator can refuse it for a different photo.
        self.verdict = v
        self.verdict_frame_hash = frame_hash


async def _no_setting_facts():
    """No tier-1 memory in these fixtures — THE ROOM gets nothing and asks, which is the
    pre-#530 behaviour these routing tests were written against."""
    return {}


def _fake_self(frame=b"jpgbytes"):
    me = SimpleNamespace(state=_State(frame), user_id="u1", _frame_hash=lambda f=None: "H")
    # Compression is a passthrough here (board #513): these tests are about PIPELINE ROUTING —
    # partial vs full re-run, verdict stashing — not about image bytes. A passthrough keeps the
    # frame identity they assert on intact while satisfying the call.
    me._compress_frame_for_vision = lambda f=None: f
    # #530: no tier-1 memory in this fixture, so THE ROOM simply gets nothing and asks.
    me._setting_facts_for_reasoner = _no_setting_facts
    # _fire_background_reasoner is now a thin failure-swallowing wrapper around the shared core
    # (board #488: text takes the same core but does NOT swallow). Bind the core onto the double so
    # the delegation itself is exercised — a wrapper that silently stopped calling it would otherwise
    # look green here.
    me._compute_and_store_verdict = lambda *a, **kw: RatingHandlersMixin._compute_and_store_verdict(me, *a, **kw)
    me._run_verdict_once = lambda *a, **kw: RatingHandlersMixin._run_verdict_once(me, *a, **kw)
    return me


def _art(disposition="almost"):
    return SimpleNamespace(derived=SimpleNamespace(disposition=disposition), phase_runs=[])


def test_prewarm_sets_verdict_on_success(monkeypatch):
    seen = {}

    async def fake_run_ab(image_bytes, subject, verdict_model=None, **_):
        seen["image_bytes"] = image_bytes
        seen["subject"] = subject
        return SimpleNamespace(tag="ab")

    async def fake_run_c(ab, *, session_id, turn_index, base_subject, user_id, **kw):
        seen["ab"] = ab
        seen["user_id"] = user_id
        return _art("almost")

    monkeypatch.setattr(reasoner_mod, "run_ab", fake_run_ab)
    monkeypatch.setattr(reasoner_mod, "run_c", fake_run_c)
    monkeypatch.setattr(reasoner_mod, "artifact_to_dict", lambda a: {"derived": {"disposition": a.derived.disposition}})

    me = _fake_self()
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "a night out", "how's this look"))

    assert me.state.verdict == {"derived": {"disposition": "almost"}}  # stashed for the fork's next beat
    assert seen["image_bytes"] == b"jpgbytes"
    assert seen["user_id"] == "u1"
    assert seen["subject"].occasion == "a night out"  # occasion reaches the situation layer
    assert seen["ab"].tag == "ab"  # the A+B result flows into C


def test_prewarm_no_frame_is_noop(monkeypatch):
    called = {"ran": False}

    async def fake_run_ab(image_bytes, subject, verdict_model=None, **_):
        called["ran"] = True
        return SimpleNamespace()

    monkeypatch.setattr(reasoner_mod, "run_ab", fake_run_ab)
    me = _fake_self(frame=None)
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "x", "y"))
    assert called["ran"] is False  # no frame -> the reasoner is never invoked
    assert me.state.verdict == "UNSET"


def test_prewarm_swallows_failure(monkeypatch):
    async def boom(image_bytes, subject):
        raise RuntimeError("reasoner down")

    monkeypatch.setattr(reasoner_mod, "run_ab", boom)
    me = _fake_self()
    # MUST NOT raise — fire-and-forget; the fork just falls back to prod that turn.
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "x", "y"))
    assert me.state.verdict == "UNSET"  # nothing stashed on failure
