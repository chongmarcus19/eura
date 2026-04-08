"""Integration tests for profile routes — exercises real HTTP pipeline.

Scenarios:
- GET /profile/style-dials → retrieve dials, 404
- PUT /profile/style-dials → update dials, validation, rate limit
- GET /profile/color-palette → retrieve palette, null case
- PUT /profile/color-palette → update palette
- GET /profile/colors-i-like → retrieve favorites
- PUT /profile/colors-i-like → update favorites, rate limit
- GET /profile/complete → aggregate endpoint
- Envelope shape on all responses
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
_FAKE_USER = {"user_id": _USER_ID, "email": "test@eura.style"}

_DIALS = {
    "style_dials": {
        "structured_relaxed": 5.0,
        "minimal_maximal": 3.0,
        "quiet_loud": 2.0,
        "classic_experimental": 6.0,
        "contrast": 4.0,
    },
    "dials_source": "manual",
    "dials_initialized_at": datetime.now(timezone.utc).isoformat(),
    "outfit_feedback_count": 12,
}

_PALETTE = {
    "season": "autumn",
    "best_colors": ["burgundy", "olive", "rust"],
    "avoid_colors": ["neon pink"],
    "undertone": "warm",
    "analyzed_at": datetime.now(timezone.utc).isoformat(),
}


def _make_user_model():
    m = MagicMock()
    m.get_style_dials.return_value = _DIALS
    m.update_style_dials.return_value = True
    m.get_color_palette.return_value = _PALETTE
    m.update_color_palette.return_value = True
    m.set_color_palette_completed.return_value = True
    m.get_colors_i_like.return_value = ["navy", "forest green", "cream"]
    m.update_colors_i_like.return_value = True
    return m


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def client():
    from api.auth import get_current_user
    from api.routes.profile import router as profile_router

    app = FastAPI()
    app.include_router(profile_router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER

    mock_user_model = _make_user_model()

    with patch("api.routes.profile.user_model", mock_user_model), patch("api.routes.profile.rate_limiter") as mock_rl:
        mock_rl.is_rate_limited.return_value = (False, 29, 0)
        with TestClient(app) as c:
            yield c, mock_user_model, mock_rl

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# GET /profile/style-dials
# ---------------------------------------------------------------------------


class TestGetStyleDials:
    def test_get_dials_success(self, client):
        c, user_model, rl = client
        resp = c.get("/profile/style-dials")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert "style_dials" in body["data"]

    def test_get_dials_user_not_found(self, client):
        c, user_model, rl = client
        user_model.get_style_dials.return_value = None
        resp = c.get("/profile/style-dials")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# PUT /profile/style-dials
# ---------------------------------------------------------------------------


class TestUpdateStyleDials:
    def test_update_dials_success(self, client):
        c, user_model, rl = client
        resp = c.put(
            "/profile/style-dials",
            json={
                "structured_relaxed": 7.0,
                "minimal_maximal": 4.0,
                "quiet_loud": 3.0,
                "classic_experimental": 8.0,
                "contrast": 5.0,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        # Should call with source='manual'
        user_model.update_style_dials.assert_called_once()
        call_kwargs = user_model.update_style_dials.call_args
        assert call_kwargs.kwargs["source"] == "manual"

    def test_update_dials_out_of_range_422(self, client):
        c, user_model, rl = client
        resp = c.put(
            "/profile/style-dials",
            json={
                "structured_relaxed": 15.0,  # > 10
                "minimal_maximal": 4.0,
                "quiet_loud": 3.0,
                "classic_experimental": 8.0,
                "contrast": 5.0,
            },
        )
        assert resp.status_code == 422

    def test_update_dials_missing_field_422(self, client):
        c, user_model, rl = client
        resp = c.put(
            "/profile/style-dials",
            json={
                "structured_relaxed": 5.0,
                # Missing other required fields
            },
        )
        assert resp.status_code == 422

    def test_update_dials_rate_limited(self, client):
        c, user_model, rl = client
        rl.is_rate_limited.return_value = (True, 0, 60)
        resp = c.put(
            "/profile/style-dials",
            json={
                "structured_relaxed": 5.0,
                "minimal_maximal": 5.0,
                "quiet_loud": 5.0,
                "classic_experimental": 5.0,
                "contrast": 5.0,
            },
        )
        assert resp.status_code == 429


# ---------------------------------------------------------------------------
# GET /profile/color-palette
# ---------------------------------------------------------------------------


class TestGetColorPalette:
    def test_get_palette_success(self, client):
        c, user_model, rl = client
        resp = c.get("/profile/color-palette")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert body["data"]["season"] == "autumn"

    def test_get_palette_not_set(self, client):
        c, user_model, rl = client
        user_model.get_color_palette.return_value = None
        resp = c.get("/profile/color-palette")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert body["data"] is None  # null palette is valid


# ---------------------------------------------------------------------------
# PUT /profile/color-palette
# ---------------------------------------------------------------------------


class TestUpdateColorPalette:
    def test_update_palette_success(self, client):
        c, user_model, rl = client
        resp = c.put(
            "/profile/color-palette",
            json={
                "season": "winter",
                "best_colors": ["black", "white", "red"],
                "avoid_colors": ["orange"],
                "undertone": "cool",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        user_model.set_color_palette_completed.assert_called_once()

    def test_update_palette_rate_limited(self, client):
        c, user_model, rl = client
        rl.is_rate_limited.return_value = (True, 0, 60)
        resp = c.put(
            "/profile/color-palette",
            json={
                "season": "spring",
                "best_colors": [],
                "avoid_colors": [],
            },
        )
        assert resp.status_code == 429


# ---------------------------------------------------------------------------
# GET /profile/colors-i-like
# ---------------------------------------------------------------------------


class TestGetColorsILike:
    def test_get_colors_success(self, client):
        c, user_model, rl = client
        resp = c.get("/profile/colors-i-like")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert "navy" in body["data"]["colors"]

    def test_get_colors_empty(self, client):
        c, user_model, rl = client
        user_model.get_colors_i_like.return_value = None
        resp = c.get("/profile/colors-i-like")
        assert resp.status_code == 200
        body = resp.json()
        assert body["data"]["colors"] == []


# ---------------------------------------------------------------------------
# PUT /profile/colors-i-like
# ---------------------------------------------------------------------------


class TestUpdateColorsILike:
    def test_update_colors_success(self, client):
        c, user_model, rl = client
        resp = c.put(
            "/profile/colors-i-like",
            json={
                "colors": ["burgundy", "sage", "cream"],
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert body["data"]["colors"] == ["burgundy", "sage", "cream"]

    def test_update_colors_user_not_found(self, client):
        c, user_model, rl = client
        user_model.update_colors_i_like.return_value = False
        resp = c.put(
            "/profile/colors-i-like",
            json={
                "colors": ["red"],
            },
        )
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /profile/complete
# ---------------------------------------------------------------------------


class TestCompleteProfile:
    def test_complete_profile_success(self, client):
        c, user_model, rl = client
        resp = c.get("/profile/complete")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        data = body["data"]
        assert "style_dials" in data
        assert "color_palette" in data
        assert "colors_i_like" in data
        assert data["user_id"] == _USER_ID
