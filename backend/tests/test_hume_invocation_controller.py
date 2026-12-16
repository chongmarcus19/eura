"""The camera door into a session (api/routes/hume.py).

Regression cover for the silent photo drop: the per-user controller is only born on a SPOKEN turn
(the CLM path), but a user can show Eura a photo before they've said a word. `handle_binary` used to
call `_controllers.get()`, get None, and drop the invocation frame on the floor — Eura would then
answer about a photo she never received, which looks identical to "she saw it and had nothing to
say". Both doors must get-or-CREATE.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import api.routes.hume as hume_mod
from api.routes.hume import BINARY_ADD_TO_CONTEXT, _get_or_create_controller, handle_binary


class _FakeController:
    def __init__(self, user_id, session_id, modality="voice"):
        self.user_id = user_id
        self.session_id = session_id
        self.modality = modality
        self.frames = []
        self.fsm_inited = False

    def init_fsm(self):
        self.fsm_inited = True

    def set_frame(self, frame_bytes, **_):
        self.frames.append(frame_bytes)


class _RecordingSession:
    def __init__(self, user_id="u1"):
        self.session_id = "sess-1"
        self.user_id = user_id
        self.sent = []

    async def send(self, message):
        self.sent.append(message)
        return True


@pytest.fixture(autouse=True)
def _isolate_controllers(monkeypatch):
    monkeypatch.setattr(hume_mod, "_controllers", {})
    monkeypatch.setattr(hume_mod, "_get_eura_controller_class", lambda: _FakeController)
    # Keep the CV/ingest half out of it — this is about the controller, not the vision read.
    monkeypatch.delenv("CLOSET_INGEST_ENABLED", raising=False)


def test_get_or_create_builds_a_controller_on_first_use():
    controller = _get_or_create_controller("u1")
    assert isinstance(controller, _FakeController)
    assert controller.fsm_inited, "a fresh controller must have its FSM initialized"
    assert hume_mod._controllers["u1"] is controller


def test_get_or_create_reuses_the_cached_controller():
    # Keyed by user_id precisely so Hume's per-reconnect chatId doesn't spawn a new one.
    first = _get_or_create_controller("u1", "session-a")
    second = _get_or_create_controller("u1", "session-b")
    assert second is first
    assert second.session_id == "session-a", "a reconnect must not re-mint the session"


def test_invocation_frame_reaches_rate_me_when_the_user_has_not_spoken_yet():
    # THE REGRESSION: no controller exists (they opened the camera before saying anything).
    # The photo must still land, not vanish.
    session = _RecordingSession(user_id="u1")
    assert hume_mod._controllers == {}

    asyncio.run(handle_binary(session, bytes([BINARY_ADD_TO_CONTEXT]) + b"jpegbytes"))

    controller = hume_mod._controllers["u1"]
    assert controller.frames == [b"jpegbytes"], "the invocation photo must reach the rate-me slot"


def test_invocation_frame_uses_the_controller_the_spoken_turn_will_find():
    # The frame arrives first, the turn that makes her speak arrives second — they must share one
    # controller, or she'd be handed a photo the coaching turn can't see.
    session = _RecordingSession(user_id="u1")
    asyncio.run(handle_binary(session, bytes([BINARY_ADD_TO_CONTEXT]) + b"jpegbytes"))

    spoken_turn_controller = _get_or_create_controller("u1")
    assert spoken_turn_controller.frames == [b"jpegbytes"]


def test_invocation_frame_without_a_user_id_creates_nothing():
    session = _RecordingSession(user_id=None)
    asyncio.run(handle_binary(session, bytes([BINARY_ADD_TO_CONTEXT]) + b"jpegbytes"))
    assert hume_mod._controllers == {}, "no user to attribute the frame to — don't invent one"


# ---------------------------------------------------------------------------
# camera_feedback — the two things the PHONE knows and Eura can't: whether the camera can be
# opened at all, and whether the user turned down a look (including the silent no: opening the
# camera and closing it without showing her).
# ---------------------------------------------------------------------------
from api.routes.hume import handle_inbound  # noqa: E402


class _CamController:
    """Uses the REAL SessionState. A hand-rolled stub drifts the moment production grows a field or
    a method (it did: record_camera_event), and then the tests pass against a fiction."""

    def __init__(self):
        from controller.session_state import SessionState

        self.state = SessionState(user_id="u1", session_id="s1")

    def init_fsm(self):
        pass


def test_camera_feedback_marks_the_camera_unavailable(monkeypatch):
    ctrl = _CamController()
    monkeypatch.setattr(hume_mod, "_controllers", {"u1": ctrl})
    session = _RecordingSession(user_id="u1")

    asyncio.run(handle_inbound(session, {"type": "camera_feedback", "available": False}))

    assert ctrl.state.camera_available is False, "she must stop offering a look that can't happen"


def test_camera_feedback_reverses_when_permission_is_granted_later():
    # A user who changes their mind in Settings shouldn't be permanently silenced.
    ctrl = _CamController()
    ctrl.state.camera_available = False
    hume_mod._controllers["u2"] = ctrl
    try:
        session = _RecordingSession(user_id="u2")
        asyncio.run(handle_inbound(session, {"type": "camera_feedback", "available": True}))
        assert ctrl.state.camera_available is True
    finally:
        hume_mod._controllers.pop("u2", None)


def test_camera_feedback_records_the_silent_no(monkeypatch):
    # They opened the camera and closed it without showing her. That's a decline, and without this
    # she'd never know — she'd cheerfully ask again two turns later.
    ctrl = _CamController()
    monkeypatch.setattr(hume_mod, "_controllers", {"u1": ctrl})
    session = _RecordingSession(user_id="u1")

    asyncio.run(handle_inbound(session, {"type": "camera_feedback", "declined": True}))

    assert ctrl.state.camera_declined is True


def test_camera_feedback_without_a_user_is_a_noop(monkeypatch):
    monkeypatch.setattr(hume_mod, "_controllers", {})
    session = _RecordingSession(user_id=None)
    asyncio.run(handle_inbound(session, {"type": "camera_feedback", "declined": True}))
    assert hume_mod._controllers == {}


def test_library_photo_settles_visual_mode_without_fabricating_camera_events(monkeypatch):
    ctrl = _CamController()
    ctrl.state.record_camera_event("shown")
    events_before = list(ctrl.state.camera_events)
    calls = []
    ctrl.set_camera = lambda active: calls.append(active)
    monkeypatch.setattr(hume_mod, "_controllers", {"u1": ctrl})

    asyncio.run(handle_inbound(_RecordingSession(user_id="u1"), {"type": "photo_context_settled"}))

    assert calls == [False]
    assert ctrl.state.camera_events == events_before


# ---------------------------------------------------------------------------
# THE ROUTING TRAP. There are TWO Session objects per user and only ONE can talk to the phone:
#   - the SIDECAR's, keyed by Hume's chatId -> has the websocket
#   - the CLM's, keyed by the controller's server-minted UUID -> has NO websocket
# camera_invoke shipped sent on the CLM's own session, so Session.send logged "No WebSocket
# connected" and dropped it. Eura said "let me see" and the camera never opened. Route by USER.
# ---------------------------------------------------------------------------
from api.routes.hume import Session, SessionManager  # noqa: E402


def test_live_for_user_finds_the_session_holding_the_phone():
    mgr = SessionManager()

    clm = mgr.get_or_create("controller-uuid")  # the CLM's session — no socket, ever
    clm.user_id = "u1"

    sidecar = mgr.get_or_create("hume-chat-id")  # the one the phone actually connected to
    sidecar.user_id = "u1"
    sidecar.websocket = object()  # truthy stand-in

    found = mgr.live_for_user("u1")
    assert found is sidecar, "must return the session with the socket, not the CLM's socketless one"
    assert found is not clm


def test_live_for_user_ignores_other_users_and_dead_sockets():
    mgr = SessionManager()

    other = mgr.get_or_create("someone-else")
    other.user_id = "u2"
    other.websocket = object()

    disconnected = mgr.get_or_create("mine-but-dead")
    disconnected.user_id = "u1"
    disconnected.websocket = None

    assert mgr.live_for_user("u1") is None, "never push to another user's phone"
    assert mgr.live_for_user("") is None
    assert mgr.live_for_user(None) is None


def test_a_socketless_session_drops_the_message_which_is_why_routing_matters():
    # The failure mode this bug had: no exception, no crash — just a warning and silence.
    clm_session = Session(session_id="controller-uuid", user_id="u1")
    assert clm_session.is_connected is False
    assert asyncio.run(clm_session.send({"type": "camera_invoke"})) is False


def test_camera_feedback_records_that_the_camera_is_open(monkeypatch):
    ctrl = _CamController()
    ctrl.state.camera_open = False
    monkeypatch.setattr(hume_mod, "_controllers", {"u1": ctrl})
    session = _RecordingSession(user_id="u1")

    asyncio.run(handle_inbound(session, {"type": "camera_feedback", "open": True}))
    assert ctrl.state.camera_open is True

    asyncio.run(handle_inbound(session, {"type": "camera_feedback", "open": False}))
    assert ctrl.state.camera_open is False, "closing the sheet must clear it, or she never asks again"
