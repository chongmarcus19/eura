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

    def set_frame(self, frame_bytes):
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
    monkeypatch.setattr(hume_mod, "_get_mira_controller_class", lambda: _FakeController)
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
