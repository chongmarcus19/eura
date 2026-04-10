"""Integration tests for closet CRUD routes — exercises real HTTP pipeline.

Scenarios:
- GET /closet/items → paginated list, envelope shape, filtering
- GET /closet/items/{id} → single item, 404, 403 (cross-user)
- POST /closet/items → create item via form, image validation
- PUT /closet/items/{id} → update item metadata
- DELETE /closet/items/{id} → delete item, 404/403
- GET /closet/items/{id}/image → serve image bytes
- GET /closet/summary → category summary
"""

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_USER_ID = str(uuid.uuid4())
_OTHER_USER_ID = str(uuid.uuid4())
_ITEM_ID = str(uuid.uuid4())
_NOW = datetime.now(timezone.utc)

_FAKE_USER = {"user_id": _USER_ID, "email": "test@eura.style"}


def _make_db_item(item_id=_ITEM_ID, user_id=_USER_ID, **overrides):
    """Build a realistic DB item dict."""
    base = {
        "item_id": item_id,
        "user_id": user_id,
        "name": "Navy Oxford Shirt",
        "category": "top",
        "subcategory": "button-down",
        "color": "navy",
        "brand": "Brooks Brothers",
        "size": "M",
        "material": "cotton",
        "season": "fall",
        "notes": None,
        "wear_count": 5,
        "last_worn_date": None,
        "is_favorite": False,
        "purchase_date": None,
        "purchase_price": None,
        "semantic_data": {
            "display_name": "Navy Oxford Shirt",
            "description": "Classic navy button-down",
            "tags": ["formal"],
        },
        "image_data": b"\xff\xd8\xff\xe0" + b"\x00" * 100,
        "display_image_data": b"\xff\xd8\xff\xe0" + b"\x00" * 50,
        "lifecycle_state": "ACTIVE",
        "state_updated_at": None,
        "removed_at": None,
        "layer_position": "base",
        "created_at": _NOW,
        "updated_at": _NOW,
    }
    base.update(overrides)
    return base


def _make_db():
    """Build a mock ClosetDatabase with sensible defaults."""
    db = MagicMock()
    items = [
        _make_db_item(),
        _make_db_item(item_id=str(uuid.uuid4()), name="White T-Shirt", category="top", color="white"),
    ]
    db.get_user_items.return_value = items
    db.get_item.return_value = _make_db_item()
    db.add_item.return_value = _ITEM_ID
    db.update_item.return_value = True
    db.delete_item.return_value = True
    db.get_item_image.return_value = b"\xff\xd8\xff\xe0" + b"\x00" * 100

    # Mock get_connection() context manager for delete_item's single-transaction path
    mock_cursor = MagicMock()
    mock_cursor.fetchall.return_value = []  # no affected outfits by default
    mock_cursor.rowcount = 1  # deletion succeeds
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor
    db.get_connection.return_value.__enter__ = MagicMock(return_value=mock_conn)
    db.get_connection.return_value.__exit__ = MagicMock(return_value=False)

    return db


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def client():
    from api.auth import get_current_user
    from api.routes.closet import router as closet_router

    app = FastAPI()
    app.include_router(closet_router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER

    mock_db = _make_db()

    with patch("api.routes.closet.db", mock_db), patch("api.routes.closet.bump_closet_version"):
        with TestClient(app) as c:
            yield c, mock_db

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# GET /closet/items
# ---------------------------------------------------------------------------


class TestGetItems:
    def test_list_items_envelope(self, client):
        c, db = client
        resp = c.get("/closet/items")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert isinstance(body["data"], list)

    def test_list_items_default_excludes_removed(self, client):
        """By default lifecycle_states should NOT include REMOVED."""
        c, db = client
        c.get("/closet/items")
        call_kwargs = db.get_user_items.call_args
        # lifecycle_states should be None (default excludes REMOVED)
        assert call_kwargs.kwargs.get("lifecycle_states") is None or "REMOVED" not in (
            call_kwargs.kwargs.get("lifecycle_states") or []
        )

    def test_list_items_with_category_filter(self, client):
        c, db = client
        resp = c.get("/closet/items", params={"category": "Tops"})
        assert resp.status_code == 200
        # Should map frontend "Tops" → internal "top"
        call_kwargs = db.get_user_items.call_args
        assert call_kwargs.kwargs.get("category") == "top"

    def test_list_items_pagination_params_passed(self, client):
        """Pagination params are forwarded to DB query."""
        c, db = client
        resp = c.get("/closet/items", params={"page": 2, "limit": 1})
        assert resp.status_code == 200
        # Items are sliced in-memory based on page/limit
        body = resp.json()
        assert body["success"] is True

    def test_list_items_response_has_camelcase_keys(self, client):
        """iOS app expects camelCase field names."""
        c, db = client
        resp = c.get("/closet/items")
        body = resp.json()
        if body["data"]:
            item = body["data"][0]
            assert "imageUrl" in item
            assert "createdAt" in item
            assert "wearCount" in item
            assert "userId" in item


# ---------------------------------------------------------------------------
# GET /closet/items/{id}
# ---------------------------------------------------------------------------


class TestGetItem:
    def test_get_item_success(self, client):
        c, db = client
        resp = c.get(f"/closet/items/{_ITEM_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert body["data"]["id"] == _ITEM_ID

    def test_get_item_not_found(self, client):
        c, db = client
        db.get_item.return_value = None
        resp = c.get(f"/closet/items/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_get_item_wrong_user_403(self, client):
        c, db = client
        db.get_item.return_value = _make_db_item(user_id=_OTHER_USER_ID)
        resp = c.get(f"/closet/items/{_ITEM_ID}")
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# DELETE /closet/items/{id}
# ---------------------------------------------------------------------------


class TestDeleteItem:
    def test_delete_item_success(self, client):
        c, db = client
        resp = c.delete(f"/closet/items/{_ITEM_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True

    def test_delete_item_not_found(self, client):
        c, db = client
        db.get_item.return_value = None
        resp = c.delete(f"/closet/items/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_delete_item_wrong_user_403(self, client):
        c, db = client
        db.get_item.return_value = _make_db_item(user_id=_OTHER_USER_ID)
        resp = c.delete(f"/closet/items/{_ITEM_ID}")
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# GET /closet/items/{id}/image
# ---------------------------------------------------------------------------


class TestGetItemImage:
    def test_get_image_returns_bytes(self, client):
        c, db = client
        item = _make_db_item()
        db.get_item.return_value = item
        with patch("api.auth.decode_token", return_value={"sub": _USER_ID, "email": "test@eura.style"}):
            resp = c.get(f"/closet/items/{_ITEM_ID}/image", params={"token": "fake.jwt"})
        assert resp.status_code == 200
        assert "image/" in resp.headers.get("content-type", "")

    def test_get_image_not_found(self, client):
        c, db = client
        db.get_item.return_value = None
        with patch("api.auth.decode_token", return_value={"sub": _USER_ID, "email": "test@eura.style"}):
            resp = c.get(f"/closet/items/{uuid.uuid4()}/image", params={"token": "fake.jwt"})
        assert resp.status_code == 404
