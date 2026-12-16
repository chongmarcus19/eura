"""Tests for the production WebSocket session-end path (api/routes/hume.py).

Covers _finalize_session_end — the background task that distills the session and
evicts the per-user controller on sidecar disconnect. No DB / no real controller:
a fake controller stands in for EuraController so we test the teardown logic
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
    """Stand-in for EuraController: records on_session_end_async() calls."""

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
def clean_hume_state(monkeypatch):
    """Snapshot + clear the module-global controller cache and session manager
    so each test is isolated, then restore (the globals are shared process-wide).

    Also zeroes the reconnect grace window so tests that are not ABOUT the window
    don't sit through it. The reconnect tests set their own value.
    """
    monkeypatch.setattr(hume, "_SESSION_END_GRACE_SEC", 0.0)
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


# --- board #113 BUG 2: a reconnect blip must not kill the in-flight shop search ------
#
# A REAL EuraController with a REAL in-flight background shop search, torn down by the
# REAL _finalize_session_end. Only the FSM/distillation scaffolding is stubbed: the
# fake's on_session_end_async calls the controller's own _drop_pending_shop, which is
# verbatim what eura_controller.on_session_end_async does first (":487").


def _shop_controller(monkeypatch, products, *, search_sec):
    """A bare EuraController (no DB/FSM) carrying a live background shop search."""
    import types

    import services.mart.recommend as rec_mod
    from controller.eura_controller import EuraController

    async def reco(query, **kw):
        await asyncio.sleep(search_sec)
        return list(products)

    monkeypatch.setattr(rec_mod, "recommend_products", reco)
    c = EuraController.__new__(EuraController)
    c._pending_shop = None
    c.user_id = "u"
    c.modality = "voice"
    c.state = types.SimpleNamespace(shop_search_empty=False, conversation_history=[], session_id="ctrl-session-uuid")

    async def _end():
        # What the real on_session_end_async does to a pending search, and only that.
        c._drop_pending_shop()

    c.on_session_end_async = _end
    c._fire_shop_search("navy field jacket", None, "")
    return c


_PICKS = [{"brand": "Taylor Stitch", "title": "Long Haul Jacket"}]


async def test_reconnect_blip_keeps_the_in_flight_shop_search(clean_hume_state, monkeypatch):
    """The bug: sidecar drops mid-search, Hume reconnects a moment later, and the
    products the user was just promised never arrive because the drop was read as a
    hangup. Reconnect lands INSIDE the grace window, so the session must survive."""
    monkeypatch.setattr(hume, "_SESSION_END_GRACE_SEC", 0.30)
    uid = "user-1"
    ctrl = _shop_controller(monkeypatch, _PICKS, search_sec=0.60)
    hume._controllers[uid] = ctrl

    # The websocket endpoint's `finally` on a blip: schedule the finalize, socket gone.
    finalize = asyncio.create_task(hume._finalize_session_end(uid, "chatid-a"))
    # Hume reconnects with a fresh chatId — same user, same conversation.
    await asyncio.sleep(0.05)
    reconnected = hume.Session(session_id="chatid-b", user_id=uid)
    reconnected.websocket = object()
    hume.sessions._sessions["chatid-b"] = reconnected
    await finalize

    assert uid in hume._controllers, "a reconnect blip must not evict the controller mid-conversation"
    products = await ctrl.await_pending_shop(timeout=2)
    assert products and products[0]["brand"] == "Taylor Stitch", (
        "the background shop search must survive a reconnect blip — cancelling it is what "
        "made her say 'one sec' and then go silent (board #113 BUG 2)"
    )


async def test_real_hangup_still_ends_the_session_and_reclaims_the_search(clean_hume_state, monkeypatch):
    """The other half: the grace window must not turn into 'never tear down'. No
    reconnect arrives, so the session really does end — search cancelled, controller
    evicted, exactly as before."""
    monkeypatch.setattr(hume, "_SESSION_END_GRACE_SEC", 0.10)
    uid = "user-1"
    ctrl = _shop_controller(monkeypatch, _PICKS, search_sec=5.0)
    hume._controllers[uid] = ctrl
    task = ctrl._pending_shop["task"]

    await hume._finalize_session_end(uid, "chatid-a")  # nobody reconnects

    assert uid not in hume._controllers, "a real hangup must still evict the controller"
    with pytest.raises(asyncio.CancelledError):
        await task  # a real hangup must still reclaim the in-flight search
