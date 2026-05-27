"""Tests for the production WebSocket session-end path (api/routes/hume.py).

Covers _finalize_session_end — the background task that distills the session and
evicts the per-user controller on sidecar disconnect. No DB / no real controller:
a fake controller stands in for MiraController so we test the teardown logic
(distill, guard, evict, failure/timeout) in isolation.
"""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import hume


class _FakeController:
    """Stand-in for MiraController: records on_session_end_async() calls."""

    def __init__(self, *, fail=False, slow=False):
        self.state = SimpleNamespace(session_id="ctrl-session-uuid")
        self.calls = 0
        self._fail = fail
        self._slow = slow

    async def on_session_end_async(self):
        self.calls += 1
        if self._slow:
            await asyncio.sleep(1.0)  # longer than the patched timeout
        if self._fail:
            raise RuntimeError("distill boom")


@pytest.fixture
def clean_hume_state():
    """Snapshot + clear the module-global controller cache and session manager
    so each test is isolated, then restore (the globals are shared process-wide)."""
    ctrl_snap = dict(hume._controllers)
    sess_snap = dict(hume.sessions._sessions)
    hume._controllers.clear()
    hume.sessions._sessions.clear()
    try:
        yield hume
    finally:
        hume._controllers.clear()
        hume._controllers.update(ctrl_snap)
        hume.sessions._sessions.clear()
        hume.sessions._sessions.update(sess_snap)


async def test_finalize_distills_and_evicts_when_last_session(clean_hume_state):
    uid = "user-1"
    ctrl = _FakeController()
    hume._controllers[uid] = ctrl

    await hume._finalize_session_end(uid, "sidecar-chatid-xyz")

    assert ctrl.calls == 1, "distillation should run for the last live session"
    assert uid not in hume._controllers, "controller should be evicted after distillation"


async def test_finalize_skips_when_another_live_session_exists(clean_hume_state):
    uid = "user-1"
    ctrl = _FakeController()
    hume._controllers[uid] = ctrl
    # A different, still-connected sidecar for the SAME user (reconnect overlap /
    # second device). is_connected is True because websocket is non-None.
    other = hume.Session(session_id="other-chatid", user_id=uid)
    other.websocket = object()
    hume.sessions._sessions["other-chatid"] = other

    await hume._finalize_session_end(uid, "this-chatid")

    assert ctrl.calls == 0, "must not distill while another session is live"
    assert uid in hume._controllers, "must not evict a controller the live session is using"


async def test_finalize_no_controller_is_noop(clean_hume_state):
    # No controller cached for this user — must not raise.
    await hume._finalize_session_end("ghost-user", "chatid")
    assert "ghost-user" not in hume._controllers


async def test_finalize_evicts_even_when_distillation_raises(clean_hume_state):
    uid = "user-1"
    ctrl = _FakeController(fail=True)
    hume._controllers[uid] = ctrl

    await hume._finalize_session_end(uid, "chatid")  # internal error is caught

    assert ctrl.calls == 1
    assert uid not in hume._controllers, "controller must still be evicted on failure"


async def test_finalize_times_out_and_still_evicts(clean_hume_state, monkeypatch):
    uid = "user-1"
    ctrl = _FakeController(slow=True)
    hume._controllers[uid] = ctrl
    monkeypatch.setattr(hume, "_SESSION_END_TIMEOUT_SEC", 0.05)

    await hume._finalize_session_end(uid, "chatid")  # wait_for times out, caught

    assert uid not in hume._controllers, "controller must be evicted even on distillation timeout"
