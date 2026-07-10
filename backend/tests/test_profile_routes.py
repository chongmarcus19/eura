"""Integration tests for profile routes — exercises real HTTP pipeline.

Scenarios:
- GET /profile/color-palette → retrieve palette, null case
- PUT /profile/color-palette → update palette, rate limit
- Envelope shape on all responses

(The manual style-dial / colors-i-like pickers, the /complete aggregate, and
the duplicate /color-palette/analyze route were removed in the convergence
cleanup — board #313 item 3.)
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

_PALETTE = {
    "season": "autumn",
    "best_colors": ["burgundy", "olive", "rust"],
    "avoid_colors": ["neon pink"],
    "undertone": "warm",
    "analyzed_at": datetime.now(timezone.utc).isoformat(),
}


def _make_user_model():
    m = MagicMock()
    m.get_color_palette.return_value = _PALETTE
    m.update_color_palette.return_value = True
    m.set_color_palette_completed.return_value = True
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
