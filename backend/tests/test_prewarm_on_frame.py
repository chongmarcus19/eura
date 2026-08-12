"""Fire-at-frame-arrival (board #470): the reasoner prewarm starts when the PHOTO lands
(camera_transport.receive_invocation_frame -> controller.prewarm_reasoner_from_frame), not on the
first rating beat — a pure scheduling head-start. Fork-gated + fire-and-forget; fires with the
best-known occasion (fsm.occasion) and is a strict no-op when the fork is off or there is no loop.

Pure, no network/DB (the reasoner call itself is stubbed).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from controller.camera_transport import receive_invocation_frame
from controller.handlers.rating_handlers import RatingHandlersMixin


def _me(*, frame=b"frame", occasion="a wedding", fire=None):
    return SimpleNamespace(
        state=SimpleNamespace(current_frame=frame),
        fsm=SimpleNamespace(occasion=occasion),
        _fire_background_reasoner=fire,
        _pending_bg_tasks=[],
    )


def test_prewarm_fires_with_fsm_occasion(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    seen = {}

    async def fake_fire(occasion, utterance, weather):
        seen.update(occasion=occasion, utterance=utterance, weather=weather)

    me = _me(occasion="a wedding", fire=fake_fire)

    async def run():
        RatingHandlersMixin.prewarm_reasoner_from_frame(me)  # sync, schedules the task
        await asyncio.gather(*me._pending_bg_tasks)  # let it run

    asyncio.run(run())
    assert seen == {"occasion": "a wedding", "utterance": "", "weather": None}  # best-known occasion passed
    assert len(me._pending_bg_tasks) == 1


def test_prewarm_passes_none_when_occasion_unstated(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    seen = {}

    async def fake_fire(occasion, utterance, weather):
        seen["occasion"] = occasion

    me = _me(occasion=None, fire=fake_fire)

    async def run():
        RatingHandlersMixin.prewarm_reasoner_from_frame(me)
        await asyncio.gather(*me._pending_bg_tasks)

    asyncio.run(run())
    assert seen["occasion"] is None  # unstated -> None; the rating turn re-warms if an occasion arrives


def test_prewarm_skips_without_a_frame():
    """The flag half of this gate went with the flag (board #711). The frame half is the one that was
    always load-bearing: there is nothing to pre-read without a photo."""
    called = {"n": 0}

    async def fake_fire(*a):
        called["n"] += 1

    me = _me(frame=None, fire=fake_fire)

    async def run():
        RatingHandlersMixin.prewarm_reasoner_from_frame(me)
        await asyncio.sleep(0)

    asyncio.run(run())
    assert called["n"] == 0 and me._pending_bg_tasks == []


def test_prewarm_noop_without_running_loop(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    called = {"n": 0}

    async def fake_fire(*a):
        called["n"] += 1

    me = _me(fire=fake_fire)
    # called SYNCHRONOUSLY with no running loop -> get_running_loop raises -> clean no-op
    RatingHandlersMixin.prewarm_reasoner_from_frame(me)
    assert called["n"] == 0 and me._pending_bg_tasks == []


def test_prewarm_skips_when_no_frame(monkeypatch):
    monkeypatch.setenv("EURA_COACHING_FORK_ENABLED", "1")
    called = {"n": 0}

    async def fake_fire(*a):
        called["n"] += 1

    me = _me(frame=None, fire=fake_fire)

    async def run():
        RatingHandlersMixin.prewarm_reasoner_from_frame(me)
        await asyncio.sleep(0)

    asyncio.run(run())
    assert called["n"] == 0


def test_receive_invocation_frame_calls_prewarm():
    calls = {"prewarm": 0}

    class _State:
        def record_camera_event(self, kind):
            pass

        def set_verdict(self, v):
            pass

    controller = SimpleNamespace(
        state=_State(),
        set_camera=lambda on: None,
        set_frame=lambda b, **_: None,
        prewarm_reasoner_from_frame=lambda: calls.__setitem__("prewarm", calls["prewarm"] + 1),
    )
    assert receive_invocation_frame(controller, b"frame") is True  # photo still lands
    assert calls["prewarm"] == 1  # ...and the reasoner was kicked off at frame-arrival
