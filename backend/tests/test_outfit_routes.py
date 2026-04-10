"""Integration tests for outfit CRUD routes — exercises real HTTP pipeline.

Scenarios:
- GET /outfits → paginated list with envelope
- GET /outfits/{id} → single outfit with items, 404, 403
- POST /outfits → create outfit, item ownership check
- DELETE /outfits/{id} → delete, 404, 403
- PUT /outfits/{id} → update, 404, 403
- Envelope shape validation on all responses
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
_OUTFIT_ID = str(uuid.uuid4())
_ITEM_ID_1 = str(uuid.uuid4())
_ITEM_ID_2 = str(uuid.uuid4())
_NOW = datetime.now(timezone.utc)

_FAKE_USER = {"user_id": _USER_ID, "email": "test@eura.style"}


def _make_db_item(item_id, user_id=_USER_ID, category="top"):
    return {
        "item_id": item_id,
        "user_id": user_id,
        "name": f"Item {item_id[:8]}",
        "category": category,
        "subcategory": "",
        "color": "black",
        "brand": None,
        "size": None,
        "material": None,
        "season": None,
        "notes": None,
        "wear_count": 0,
        "last_worn_date": None,
        "is_favorite": False,
        "purchase_date": None,
        "purchase_price": None,
        "semantic_data": {},
        "layer_position": "base",
        "created_at": _NOW,
        "updated_at": _NOW,
    }


def _make_db_outfit(outfit_id=_OUTFIT_ID, user_id=_USER_ID):
    return {
        "outfit_id": outfit_id,
        "user_id": user_id,
        "name": "Test Outfit",
        "event": "casual",
        "season": "fall",
        "weather": None,
        "notes": None,
        "rating": None,
        "wear_count": 0,
        "last_worn_date": None,
        "is_favorite": False,
        "is_generated": False,
        "tags": [],
        "item_ids": [_ITEM_ID_1, _ITEM_ID_2],
        "context": {},
        "preview_image": None,
        "created_at": _NOW,
        "updated_at": _NOW,
    }


def _make_db():
    db = MagicMock()
    db.get_user_outfits.return_value = [_make_db_outfit()]
    db.count_user_outfits.return_value = 1
    db.get_outfit.return_value = _make_db_outfit()
    db.get_outfit_items.return_value = [_ITEM_ID_1, _ITEM_ID_2]
    db.get_item.side_effect = lambda item_id, **kwargs: _make_db_item(item_id)
    db.get_items_batch.return_value = {
        _ITEM_ID_1: _make_db_item(_ITEM_ID_1),
        _ITEM_ID_2: _make_db_item(_ITEM_ID_2, category="pants"),
    }
    db.create_outfit.return_value = _OUTFIT_ID
    db.delete_outfit.return_value = True
    # Mock get_connection for inline SQL (update outfit fields)
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor.return_value = mock_cursor
    db.get_connection.return_value = mock_conn
    return db


def _make_user_model():
    m = MagicMock()
    m.track_outfit_feedback.return_value = True
    return m


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def client():
    from api.auth import get_current_user
    from api.routes.outfits import router as outfits_router

    app = FastAPI()
    app.include_router(outfits_router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER

    mock_db = _make_db()
    mock_user_model = _make_user_model()

    with (
        patch("api.routes.outfits.db", mock_db),
        patch("api.routes.outfits.user_model", mock_user_model),
        patch("api.routes.outfits.rate_limiter") as mock_rl,
    ):
        mock_rl.is_rate_limited.return_value = (False, 9, 0)
        with TestClient(app) as c:
            yield c, mock_db

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# GET /outfits
# ---------------------------------------------------------------------------


class TestListOutfits:
    def test_list_outfits_envelope(self, client):
        c, db = client
        resp = c.get("/outfits")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert isinstance(body["data"], list)

    def test_list_outfits_items_included(self, client):
        """Each outfit in the list should have its items array populated."""
        c, db = client
        resp = c.get("/outfits")
        body = resp.json()
        outfit = body["data"][0]
        assert "items" in outfit
        assert "itemIds" in outfit
        assert len(outfit["itemIds"]) == 2

    def test_list_outfits_camelcase_keys(self, client):
        c, db = client
        resp = c.get("/outfits")
        outfit = resp.json()["data"][0]
        assert "createdAt" in outfit
        assert "userId" in outfit
        assert "wearCount" in outfit
        assert "isFavorite" in outfit

    def test_list_outfits_empty(self, client):
        c, db = client
        db.get_user_outfits.return_value = []
        db.count_user_outfits.return_value = 0
        resp = c.get("/outfits")
        body = resp.json()
        assert body["success"] is True
        assert body["data"] == []


# ---------------------------------------------------------------------------
# GET /outfits/{id}
# ---------------------------------------------------------------------------


class TestGetOutfit:
    def test_get_outfit_success(self, client):
        c, db = client
        resp = c.get(f"/outfits/{_OUTFIT_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert body["data"]["id"] == _OUTFIT_ID

    def test_get_outfit_not_found(self, client):
        c, db = client
        db.get_outfit.return_value = None
        resp = c.get(f"/outfits/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_get_outfit_wrong_user_403(self, client):
        c, db = client
        db.get_outfit.return_value = _make_db_outfit(user_id=_OTHER_USER_ID)
        resp = c.get(f"/outfits/{_OUTFIT_ID}")
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# POST /outfits
# ---------------------------------------------------------------------------


class TestCreateOutfit:
    def test_create_outfit_success(self, client):
        c, db = client
        with (
            patch("methods.outfit_preview.generate_outfit_preview", return_value=None),
            patch("services.clothing_taxonomy.derive_layer_position", return_value="base"),
            patch("services.compatibility.update_co_occurrence", return_value=0),
        ):
            resp = c.post(
                "/outfits",
                json={
                    "item_ids": [_ITEM_ID_1, _ITEM_ID_2],
                    "name": "My Outfit",
                    "occasion": "casual",
                },
            )
        assert resp.status_code == 201
        body = resp.json()
        assert body["success"] is True
        assert body["data"]["id"] == _OUTFIT_ID

    def test_create_outfit_item_not_found(self, client):
        c, db = client
        db.get_item.side_effect = lambda item_id, **kwargs: None
        resp = c.post(
            "/outfits",
            json={
                "item_ids": [str(uuid.uuid4())],
                "name": "Bad Outfit",
            },
        )
        assert resp.status_code == 404

    def test_create_outfit_item_wrong_user(self, client):
        c, db = client
        db.get_item.side_effect = lambda item_id, **kwargs: _make_db_item(item_id, user_id=_OTHER_USER_ID)
        resp = c.post(
            "/outfits",
            json={
                "item_ids": [_ITEM_ID_1],
                "name": "Stolen Outfit",
            },
        )
        assert resp.status_code == 403

    def test_create_outfit_missing_items_422(self, client):
        """Missing required item_ids field → 422."""
        c, db = client
        resp = c.post("/outfits", json={"name": "Empty"})
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# DELETE /outfits/{id}
# ---------------------------------------------------------------------------


class TestDeleteOutfit:
    def test_delete_outfit_success(self, client):
        c, db = client
        with patch("services.compatibility.update_co_occurrence", return_value=0):
            resp = c.delete(f"/outfits/{_OUTFIT_ID}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True

    def test_delete_outfit_not_found(self, client):
        c, db = client
        db.get_outfit.return_value = None
        resp = c.delete(f"/outfits/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_delete_outfit_wrong_user_403(self, client):
        c, db = client
        db.get_outfit.return_value = _make_db_outfit(user_id=_OTHER_USER_ID)
        resp = c.delete(f"/outfits/{_OUTFIT_ID}")
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# PUT /outfits/{id}
# ---------------------------------------------------------------------------


class TestUpdateOutfit:
    def test_update_outfit_name(self, client):
        c, db = client
        resp = c.put(f"/outfits/{_OUTFIT_ID}", json={"name": "Renamed Outfit"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True

    def test_update_outfit_not_found(self, client):
        c, db = client
        db.get_outfit.return_value = None
        resp = c.put(f"/outfits/{uuid.uuid4()}", json={"name": "x"})
        assert resp.status_code == 404

    def test_update_outfit_wrong_user_403(self, client):
        c, db = client
        db.get_outfit.return_value = _make_db_outfit(user_id=_OTHER_USER_ID)
        resp = c.put(f"/outfits/{_OUTFIT_ID}", json={"name": "x"})
        assert resp.status_code == 403
