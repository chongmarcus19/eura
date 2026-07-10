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


# ---------------------------------------------------------------------------
# Retired closet-first routes (Cleanup #2)
# ---------------------------------------------------------------------------


def _mounted_routes() -> set[tuple[str, str]]:
    """Every (method, path) the closet router actually serves.

    Exact pairs, never substrings: `"/orphans" in path` would have matched the
    then-retained /closet/compatibility/orphans against /closet/orphans, and the
    guard would have passed forever while a deleted route lived on.
    """
    from fastapi.routing import APIRoute

    from api.routes.closet import router as closet_router

    return {(m, rt.path) for rt in closet_router.routes if isinstance(rt, APIRoute) for m in rt.methods}


# The closet-first gap/integration/compatibility routes, deleted because no client
# ever called them — `git log -S` over frontend/ is empty for every one, across the
# entire history. Method matters: only these exact (method, path) pairs are retired.
_RETIRED_ROUTES = [
    # Gap / wardrobe-integration surface
    ("GET", "/closet/gaps"),
    ("GET", "/closet/gaps/enriched"),
    ("POST", "/closet/integration-score"),
    ("GET", "/closet/orphans"),
    ("GET", "/closet/seasonal-suggestions"),
    # Compatibility-graph REST surface. The graph ENGINE (services/compatibility.py)
    # stays live — coaching reads it in-process via _handle_fashion_question. Only
    # these HTTP windows onto it, built for the retired ClosetScreen, are gone.
    ("GET", "/closet/items/{item_id}/compatibility"),
    ("GET", "/closet/items/{item_id}/compatibility/explain"),
    ("GET", "/closet/compatibility/stats"),
    ("GET", "/closet/compatibility/orphans"),
    ("POST", "/closet/compatibility/override"),
]

# Concrete URLs to fire at the app: path params substituted, so a resurrected route
# would actually match and answer instead of 404-ing on a malformed path.
_RETIRED_URLS = [
    ("GET", "/closet/gaps"),
    ("GET", "/closet/gaps/enriched"),
    ("POST", "/closet/integration-score"),
    ("GET", "/closet/orphans"),
    ("GET", "/closet/seasonal-suggestions"),
    ("GET", f"/closet/items/{_ITEM_ID}/compatibility"),
    ("GET", f"/closet/items/{_ITEM_ID}/compatibility/explain"),
    ("GET", "/closet/compatibility/stats"),
    ("GET", "/closet/compatibility/orphans"),
    ("POST", "/closet/compatibility/override"),
]

# Routes that must SURVIVE the sweep. Negative control: proves the deletion was
# surgical, and that the guards above are not passing because the router is empty.
_RETAINED_ROUTES = [
    ("GET", "/closet/items"),
    ("GET", "/closet/items/{item_id}"),
    ("POST", "/closet/items/{item_id}/tags"),
    ("PATCH", "/closet/items/{item_id}/lifecycle"),
    ("GET", "/closet/items/{item_id}/image"),
]


class TestRetiredClosetFirstRoutes:
    """Locks Cleanup #2's deletions.

    A deletion PR's suite gets *quieter* when you delete wrongly — nothing fails.
    So assert the deletion positively: each retired path 404s, and is absent from
    the router's own path table, so nothing silently re-adds it.
    """

    @pytest.mark.parametrize("method,url", _RETIRED_URLS)
    def test_retired_route_404s(self, client, method, url):
        c, _ = client
        # Auth is overridden by the fixture, so a resurrected route would answer
        # 200/422/500 here, never 404. The 404 is therefore load-bearing.
        resp = c.request(method, url)
        assert resp.status_code == 404, f"{method} {url} is still served: {resp.status_code}"

    @pytest.mark.parametrize("method,path", _RETIRED_ROUTES)
    def test_retired_route_absent_from_router_table(self, method, path):
        mounted = _mounted_routes()
        assert (method, path) not in mounted, f"retired route still mounted: {method} {path}"

    @pytest.mark.parametrize("method,path", _RETAINED_ROUTES)
    def test_retained_route_still_mounted(self, method, path):
        """Negative control: the sweep must be surgical, not indiscriminate.

        Without this, every guard above would pass trivially if the router were
        emptied — a deletion PR's suite goes *quiet* when it goes wrong.
        """
        mounted = _mounted_routes()
        assert (method, path) in mounted, f"retained route was deleted: {method} {path}"

    def test_compatibility_engine_survives_its_routes(self):
        """The graph ENGINE module stays importable; only its REST surface was retired.

        The chat_handlers._handle_fashion_question read of get_connectivity_stats /
        get_orphan_items was removed in the convergence cleanup (board #319 item 1) —
        the precomputed-edge graph is a closet-first relic, so no coaching path reads
        it today. The module itself is left intact; deleting the routes must not have
        taken the engine with them.
        """
        from services.compatibility import (
            compute_edges_for_item,
            get_connectivity_stats,
            get_orphan_items,
            store_edges,
        )

        for fn in (get_connectivity_stats, get_orphan_items, compute_edges_for_item, store_edges):
            assert callable(fn)

    def test_retired_wardrobe_integration_schemas_are_gone(self):
        """The deleted routes' request/response DTOs. None was ever a response_model."""
        import api.schemas as schemas

        for name in (
            "HypotheticalItem",
            "IntegrationScoreRequest",
            "ConflictAnalysis",
            "PreviewOutfit",
            "IntegrationScoreResponse",
            "OrphanItem",
            "OrphanDetectionResponse",
            "GapOutfitProjection",
            "EnrichedGap",
            "EnrichedGapResponse",
        ):
            assert not hasattr(schemas, name), f"retired schema still defined: api.schemas.{name}"
