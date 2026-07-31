"""P4.1 async pre-warm (board #442/#450): the reasoner runs in the BACKGROUND off the frame and
stashes its verdict via set_verdict, so the fork's considered read is ready by the user's next beat.

These test the fire-and-forget runner in isolation (no controller, no LLM): it sets the verdict on
success, is a no-op with no frame, and NEVER raises — a reasoner failure must not cost the voice turn.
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

    def set_verdict(self, v):
        self.verdict = v


def _fake_self(frame=b"jpgbytes"):
    return SimpleNamespace(state=_State(frame), user_id="u1")


def test_prewarm_sets_verdict_on_success(monkeypatch):
    seen = {}

    async def fake_run_outfit_photo(**kw):
        seen["kw"] = kw
        return SimpleNamespace(derived=SimpleNamespace(disposition="almost"))

    monkeypatch.setattr(reasoner_mod, "run_outfit_photo", fake_run_outfit_photo)
    monkeypatch.setattr(reasoner_mod, "artifact_to_dict", lambda a: {"derived": {"disposition": a.derived.disposition}})

    me = _fake_self()
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "a night out", "how's this look"))

    assert me.state.verdict == {"derived": {"disposition": "almost"}}  # stashed for the fork's next beat
    assert seen["kw"]["image_bytes"] == b"jpgbytes"
    assert seen["kw"]["user_id"] == "u1"
    assert seen["kw"]["subject"].occasion == "a night out"  # occasion reaches the situation layer


def test_prewarm_no_frame_is_noop(monkeypatch):
    called = {"ran": False}

    async def fake_run_outfit_photo(**kw):
        called["ran"] = True
        return SimpleNamespace(derived=SimpleNamespace(disposition="yes"))

    monkeypatch.setattr(reasoner_mod, "run_outfit_photo", fake_run_outfit_photo)
    me = _fake_self(frame=None)
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "x", "y"))
    assert called["ran"] is False  # no frame -> the reasoner is never invoked
    assert me.state.verdict == "UNSET"


def test_prewarm_swallows_failure(monkeypatch):
    async def boom(**kw):
        raise RuntimeError("reasoner down")

    monkeypatch.setattr(reasoner_mod, "run_outfit_photo", boom)
    me = _fake_self()
    # MUST NOT raise — fire-and-forget; the fork just falls back to prod that turn.
    asyncio.run(RatingHandlersMixin._fire_background_reasoner(me, "x", "y"))
    assert me.state.verdict == "UNSET"  # nothing stashed on failure
