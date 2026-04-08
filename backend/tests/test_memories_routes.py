"""
Tests for memories CRUD routes (backend/api/routes/memories.py).

Tests cover:
- GET /memories — happy path, filter by type, invalid type
- POST /memories — happy path, invalid type (Pydantic 422)
- PUT /memories/{id} — happy path, empty body (400), not found (404)
- DELETE /memories/{id} — happy path, not found (404)
- DELETE /memories?memory_type=... — happy path, invalid type (400)
"""

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from api.schemas import AddMemoryRequest, UpdateMemoryRequest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FAKE_USER = {"user_id": "test-user-123"}


def _run(coro):
    """Run an async coroutine synchronously."""
    return asyncio.get_event_loop().run_until_complete(coro)


def _import_routes():
    """Import route functions with memory_model already patched."""
    from api.routes.memories import (
        add_memory,
        delete_memories_by_type,
        delete_memory,
        get_memories,
        update_memory,
    )

    return get_memories, add_memory, update_memory, delete_memory, delete_memories_by_type


# ---------------------------------------------------------------------------
# GET /memories
# ---------------------------------------------------------------------------


class TestGetMemories:
    """GET /memories endpoint."""

    @patch("api.routes.memories.memory_model")
    def test_happy_path(self, mock_model):
        """Returns list of memories."""
        from api.routes.memories import get_memories

        fake_memories = [
            {"id": "m1", "memory_type": "preference", "content": "likes blue"},
            {"id": "m2", "memory_type": "fact", "content": "size M"},
        ]
        mock_model.get_memories.return_value = fake_memories

        result = _run(get_memories(memory_type=None, limit=50, current_user=FAKE_USER))

        assert result["success"] is True
        assert result["data"]["memories"] == fake_memories
        assert result["data"]["count"] == 2
        mock_model.get_memories.assert_called_once_with(
            user_id="test-user-123",
            memory_type=None,
            limit=50,
        )

    @patch("api.routes.memories.memory_model")
    def test_filter_by_type(self, mock_model):
        """Filters memories by type when provided."""
        from api.routes.memories import get_memories

        mock_model.get_memories.return_value = [
            {"id": "m1", "memory_type": "preference", "content": "likes blue"},
        ]

        result = _run(get_memories(memory_type="preference", limit=50, current_user=FAKE_USER))

        assert result["success"] is True
        assert result["data"]["count"] == 1
        mock_model.get_memories.assert_called_once_with(
            user_id="test-user-123",
            memory_type="preference",
            limit=50,
        )

    @patch("api.routes.memories.memory_model")
    def test_invalid_type_returns_400(self, mock_model):
        """Invalid memory_type raises 400."""
        from api.routes.memories import get_memories

        with pytest.raises(HTTPException) as exc_info:
            _run(get_memories(memory_type="invalid_type", limit=50, current_user=FAKE_USER))

        assert exc_info.value.status_code == 400
        assert "Invalid memory_type" in exc_info.value.detail


# ---------------------------------------------------------------------------
# POST /memories
# ---------------------------------------------------------------------------


class TestAddMemory:
    """POST /memories endpoint."""

    @patch("api.routes.memories.memory_model")
    def test_happy_path(self, mock_model):
        """Successfully adds a memory."""
        from api.routes.memories import add_memory

        request = AddMemoryRequest(
            memory_type="preference",
            content="I prefer earth tones",
            source="explicit",
            confidence=0.9,
        )
        fake_result = {
            "id": "m-new",
            "memory_type": "preference",
            "content": "I prefer earth tones",
        }
        mock_model.add_memory.return_value = fake_result

        result = _run(add_memory(request=request, current_user=FAKE_USER))

        assert result["success"] is True
        assert result["data"] == fake_result
        mock_model.add_memory.assert_called_once_with(
            user_id="test-user-123",
            memory_type="preference",
            content="I prefer earth tones",
            source="explicit",
            confidence=0.9,
            metadata=None,
        )

    def test_invalid_type_returns_422(self):
        """Pydantic rejects invalid memory_type at schema level."""
        with pytest.raises(Exception):
            AddMemoryRequest(
                memory_type="bogus",
                content="something",
                source="explicit",
            )

    def test_invalid_source_returns_422(self):
        """Pydantic rejects invalid source at schema level."""
        with pytest.raises(Exception):
            AddMemoryRequest(
                memory_type="preference",
                content="something",
                source="unknown_source",
            )


# ---------------------------------------------------------------------------
# PUT /memories/{id}
# ---------------------------------------------------------------------------


class TestUpdateMemory:
    """PUT /memories/{id} endpoint."""

    @patch("api.routes.memories.memory_model")
    def test_happy_path(self, mock_model):
        """Successfully updates a memory."""
        from api.routes.memories import update_memory

        request = UpdateMemoryRequest(content="Updated content", confidence=0.8)
        fake_updated = {
            "id": "m1",
            "memory_type": "preference",
            "content": "Updated content",
            "confidence": 0.8,
        }
        mock_model.update_memory.return_value = fake_updated

        result = _run(update_memory(memory_id="m1", request=request, current_user=FAKE_USER))

        assert result["success"] is True
        assert result["data"] == fake_updated
        mock_model.update_memory.assert_called_once_with(
            memory_id="m1",
            user_id="test-user-123",
            content="Updated content",
            confidence=0.8,
            metadata=None,
        )

    @patch("api.routes.memories.memory_model")
    def test_empty_body_returns_400(self, mock_model):
        """All mutable fields None raises 400."""
        from api.routes.memories import update_memory

        request = UpdateMemoryRequest(content=None, confidence=None, metadata=None)

        with pytest.raises(HTTPException) as exc_info:
            _run(update_memory(memory_id="m1", request=request, current_user=FAKE_USER))

        assert exc_info.value.status_code == 400
        assert "At least one" in exc_info.value.detail

    @patch("api.routes.memories.memory_model")
    def test_not_found_returns_404(self, mock_model):
        """Non-existent memory returns 404."""
        from api.routes.memories import update_memory

        request = UpdateMemoryRequest(content="new content")
        mock_model.update_memory.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            _run(update_memory(memory_id="nonexistent", request=request, current_user=FAKE_USER))

        assert exc_info.value.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /memories/{id}
# ---------------------------------------------------------------------------


class TestDeleteMemory:
    """DELETE /memories/{id} endpoint."""

    @patch("api.routes.memories.memory_model")
    def test_happy_path(self, mock_model):
        """Successfully deletes a memory."""
        from api.routes.memories import delete_memory

        mock_model.delete_memory.return_value = True

        result = _run(delete_memory(memory_id="m1", current_user=FAKE_USER))

        assert result["success"] is True
        assert result["data"]["message"] == "Memory deleted"
        assert result["error"] is None
        mock_model.delete_memory.assert_called_once_with("m1", "test-user-123")

    @patch("api.routes.memories.memory_model")
    def test_not_found_returns_404(self, mock_model):
        """Non-existent memory returns 404."""
        from api.routes.memories import delete_memory

        mock_model.delete_memory.return_value = False

        with pytest.raises(HTTPException) as exc_info:
            _run(delete_memory(memory_id="nonexistent", current_user=FAKE_USER))

        assert exc_info.value.status_code == 404
        assert "Memory not found" in exc_info.value.detail


# ---------------------------------------------------------------------------
# DELETE /memories?memory_type=...
# ---------------------------------------------------------------------------


class TestDeleteMemoriesByType:
    """DELETE /memories?memory_type=... endpoint."""

    @patch("api.routes.memories.memory_model")
    def test_happy_path(self, mock_model):
        """Successfully deletes memories by type."""
        from api.routes.memories import delete_memories_by_type

        mock_model.delete_memories_by_type.return_value = 5

        result = _run(delete_memories_by_type(memory_type="feedback", current_user=FAKE_USER))

        assert result["success"] is True
        assert result["data"]["deleted_count"] == 5
        mock_model.delete_memories_by_type.assert_called_once_with("test-user-123", "feedback")

    @patch("api.routes.memories.memory_model")
    def test_invalid_type_returns_400(self, mock_model):
        """Invalid memory_type raises 400."""
        from api.routes.memories import delete_memories_by_type

        with pytest.raises(HTTPException) as exc_info:
            _run(delete_memories_by_type(memory_type="invalid", current_user=FAKE_USER))

        assert exc_info.value.status_code == 400
        assert "Invalid memory_type" in exc_info.value.detail
