"""Integration tests for conversation routes — exercises real HTTP pipeline.

Scenarios:
- POST /conversation/start → create conversation with greeting
- GET /conversation/history → paginated list
- GET /conversation/{id} → full conversation, 404, 403
- POST /conversation/{id}/message → send message, get AI response
- DELETE /conversation/{id} → delete, 404, 403
- Rate limiting on messages
"""

import sys
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock
from datetime import datetime, timezone
import uuid

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_USER_ID = str(uuid.uuid4())
_OTHER_USER_ID = str(uuid.uuid4())
_CONV_ID = str(uuid.uuid4())
_NOW = datetime.now(timezone.utc)

_FAKE_USER = {"user_id": _USER_ID, "email": "test@eura.style"}


def _make_conversation(conv_id=_CONV_ID, user_id=_USER_ID):
    return {
        "id": conv_id,
        "userId": user_id,
        "context": {},
        "messages": [],
        "created_at": _NOW.isoformat(),
        "updated_at": _NOW.isoformat(),
    }


def _make_message(role="assistant", content="Hello!"):
    return {
        "id": str(uuid.uuid4()),
        "role": role,
        "content": content,
        "timestamp": _NOW.isoformat(),
        "attachments": None,
        "suggestions": None,
    }


def _make_conv_model():
    m = MagicMock()
    m.create_conversation.return_value = _make_conversation()
    m.get_user_conversations.return_value = [_make_conversation()]
    m.get_conversation.return_value = _make_conversation()
    m.add_message.return_value = _make_message()
    m.delete_conversation.return_value = True
    m.get_messages.return_value = []
    return m


def _make_controller():
    """Build a mock MiraController whose process_user_request is async."""
    ctrl = MagicMock()
    ctrl.process_user_request = AsyncMock(return_value={
        "response": "Here's a great outfit idea!",
        "data": None,
    })
    ctrl.state = MagicMock()
    ctrl.state.touch = MagicMock()
    ctrl.set_frame = MagicMock()
    return ctrl


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def client():
    from api.auth import get_current_user
    from api.routes.conversation import router as conv_router

    app = FastAPI()
    app.include_router(conv_router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER

    mock_conv_model = _make_conv_model()
    mock_controller = _make_controller()

    with patch("api.routes.conversation.conversation_model", mock_conv_model), \
         patch("api.routes.conversation.get_or_create_controller", return_value=mock_controller), \
         patch("api.routes.conversation.rate_limiter") as mock_rl, \
         patch("api.routes.conversation._controllers", {}):
        mock_rl.is_rate_limited.return_value = (False, 99, 0)
        with TestClient(app) as c:
            yield c, mock_conv_model, mock_controller, mock_rl

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# POST /conversation/start
# ---------------------------------------------------------------------------

class TestStartConversation:
    def test_start_conversation_success(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.post("/conversation/start")
        assert resp.status_code == 201
        body = resp.json()
        assert body["success"] is True
        assert "conversation" in body["data"]
        assert "greeting" in body["data"]

    def test_start_conversation_with_context(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.post("/conversation/start", json={
            "context": {"occasion": "job interview"},
        })
        assert resp.status_code == 201
        body = resp.json()
        assert "interview" in body["data"]["greeting"].lower()

    def test_start_conversation_with_initial_message(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.post("/conversation/start", json={
            "initial_message": "What should I wear today?",
        })
        assert resp.status_code == 201
        # Controller should have been called
        ctrl.process_user_request.assert_called_once()


# ---------------------------------------------------------------------------
# GET /conversation/history
# ---------------------------------------------------------------------------

class TestConversationHistory:
    def test_get_history_success(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.get("/conversation/history")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert isinstance(body["data"], list)

    def test_get_history_pagination_params(self, client):
        c, conv_model, ctrl, rl = client
        c.get("/conversation/history", params={"page": 2, "limit": 5})
        conv_model.get_user_conversations.assert_called_once_with(
            user_id=_USER_ID, page=2, limit=5
        )


# ---------------------------------------------------------------------------
# GET /conversation/{id}
# ---------------------------------------------------------------------------

class TestGetConversation:
    def test_get_conversation_success(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.get(f"/conversation/{_CONV_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True

    def test_get_conversation_not_found(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = None
        resp = c.get(f"/conversation/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_get_conversation_wrong_user_403(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = _make_conversation(user_id=_OTHER_USER_ID)
        resp = c.get(f"/conversation/{_CONV_ID}")
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# POST /conversation/{id}/message
# ---------------------------------------------------------------------------

class TestSendMessage:
    def test_send_message_success(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={
            "content": "What should I wear to brunch?",
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert "userMessage" in body["data"]
        assert "assistantMessage" in body["data"]

    def test_send_message_conversation_not_found(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = None
        resp = c.post(f"/conversation/{uuid.uuid4()}/message", json={
            "content": "Hello",
        })
        assert resp.status_code == 404

    def test_send_message_wrong_user_403(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = _make_conversation(user_id=_OTHER_USER_ID)
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={
            "content": "Hello",
        })
        assert resp.status_code == 403

    def test_send_message_rate_limited(self, client):
        c, conv_model, ctrl, rl = client
        rl.is_rate_limited.return_value = (True, 0, 60)
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={
            "content": "Spam",
        })
        assert resp.status_code == 429

    def test_send_message_ai_failure_502(self, client):
        c, conv_model, ctrl, rl = client
        ctrl.process_user_request = AsyncMock(side_effect=Exception("LLM timeout"))
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={
            "content": "What should I wear?",
        })
        assert resp.status_code == 502

    def test_send_message_empty_content_422(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.post(f"/conversation/{_CONV_ID}/message", json={})
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# DELETE /conversation/{id}
# ---------------------------------------------------------------------------

class TestDeleteConversation:
    def test_delete_conversation_success(self, client):
        c, conv_model, ctrl, rl = client
        resp = c.delete(f"/conversation/{_CONV_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        conv_model.delete_conversation.assert_called_once_with(_CONV_ID)

    def test_delete_conversation_not_found(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = None
        resp = c.delete(f"/conversation/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_delete_conversation_wrong_user_403(self, client):
        c, conv_model, ctrl, rl = client
        conv_model.get_conversation.return_value = _make_conversation(user_id=_OTHER_USER_ID)
        resp = c.delete(f"/conversation/{_CONV_ID}")
        assert resp.status_code == 403
