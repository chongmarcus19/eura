"""Integration tests for auth routes — exercises the real HTTP pipeline.

Scenarios:
- Register → receive tokens + user envelope
- Register duplicate email → 409
- Login with correct credentials → tokens
- Login with wrong password → 401
- Login with unknown email → 401
- Refresh token → new token pair
- Refresh with invalid token → 401
- Logout (authenticated) → success
- Protected endpoint without token → 401/403
- Rate limiting → 429
"""

import sys
import uuid
from datetime import datetime, timedelta, timezone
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
_EMAIL = "test@eura.style"
_NAME = "Test User"
_NOW = datetime.now(timezone.utc)

_FAKE_DB_USER = {
    "id": _USER_ID,
    "user_id": _USER_ID,
    "email": _EMAIL,
    "name": _NAME,
    "avatar": None,
    "preferences": {},
    "created_at": _NOW,
    "updated_at": _NOW,
}


def _make_user_model():
    m = MagicMock()
    m.create_user.return_value = {**_FAKE_DB_USER}
    m.get_user_by_email.return_value = {**_FAKE_DB_USER, "password_hash": "$2b$12$fakehash"}
    m.get_user_by_id.return_value = {**_FAKE_DB_USER}
    m.get_user_stats.return_value = {"closetItems": 0, "outfits": 0}
    return m


def _make_token_model():
    m = MagicMock()
    m.store_refresh_token.return_value = True
    m.validate_refresh_token.return_value = _USER_ID
    m.revoke_token.return_value = True
    m.revoke_all_user_tokens.return_value = 1
    return m


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def models():
    """Patch module-level model instances used by auth routes."""
    user_model = _make_user_model()
    token_model = _make_token_model()

    with (
        patch("api.routes.auth.user_model", user_model),
        patch("api.routes.auth.token_model", token_model),
        patch("api.routes.auth.rate_limiter") as mock_rl,
    ):
        # Default: not rate limited
        mock_rl.is_rate_limited.return_value = (False, 9, 0)
        yield {"user_model": user_model, "token_model": token_model, "rate_limiter": mock_rl}


@pytest.fixture()
def client(models):
    from api.auth import get_current_user
    from api.routes.auth import router as auth_router

    app = FastAPI()
    app.include_router(auth_router)

    # For logout (needs auth)
    app.dependency_overrides[get_current_user] = lambda: {"user_id": _USER_ID, "email": _EMAIL}

    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


class TestRegister:
    def test_register_success(self, client, models):
        """POST /auth/register → 201 with envelope containing user + tokens."""
        with (
            patch("api.routes.auth.hash_password", return_value="$2b$12$hashed"),
            patch("api.routes.auth.create_access_token", return_value="access.jwt"),
            patch(
                "api.routes.auth.create_refresh_token", return_value=("refresh.jwt", _NOW + timedelta(days=7), "hash")
            ),
        ):
            resp = client.post(
                "/auth/register",
                json={
                    "email": _EMAIL,
                    "password": "StrongPass123!",
                    "name": _NAME,
                },
            )

        assert resp.status_code == 201
        body = resp.json()
        assert body["success"] is True
        assert body["data"]["accessToken"] == "access.jwt"
        assert body["data"]["refreshToken"] == "refresh.jwt"
        assert body["data"]["user"]["email"] == _EMAIL

    def test_register_duplicate_email(self, client, models):
        """Duplicate email → 409."""
        models["user_model"].create_user.return_value = None
        with patch("api.routes.auth.hash_password", return_value="$2b$12$hashed"):
            resp = client.post(
                "/auth/register",
                json={
                    "email": _EMAIL,
                    "password": "StrongPass123!",
                    "name": _NAME,
                },
            )
        assert resp.status_code == 409

    def test_register_missing_fields_422(self, client, models):
        """Missing required fields → Pydantic 422."""
        resp = client.post("/auth/register", json={"email": _EMAIL})
        assert resp.status_code == 422

    def test_register_rate_limited(self, client, models):
        """Rate limited → 429."""
        models["rate_limiter"].is_rate_limited.return_value = (True, 0, 60)
        resp = client.post(
            "/auth/register",
            json={
                "email": _EMAIL,
                "password": "StrongPass123!",
                "name": _NAME,
            },
        )
        assert resp.status_code == 429


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------


class TestLogin:
    def test_login_success(self, client, models):
        """POST /auth/login → 200 with envelope containing user + tokens."""
        with (
            patch("api.routes.auth.verify_password", return_value=True),
            patch("api.routes.auth.create_access_token", return_value="access.jwt"),
            patch(
                "api.routes.auth.create_refresh_token", return_value=("refresh.jwt", _NOW + timedelta(days=7), "hash")
            ),
        ):
            resp = client.post(
                "/auth/login",
                json={
                    "email": _EMAIL,
                    "password": "StrongPass123!",
                },
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert "accessToken" in body["data"]
        assert "refreshToken" in body["data"]
        # password_hash must NOT leak in response
        assert "password_hash" not in body["data"]["user"]

    def test_login_wrong_password(self, client, models):
        """Wrong password → 401."""
        with patch("api.routes.auth.verify_password", return_value=False):
            resp = client.post(
                "/auth/login",
                json={
                    "email": _EMAIL,
                    "password": "WrongPass!",
                },
            )
        assert resp.status_code == 401

    def test_login_unknown_email(self, client, models):
        """Unknown email → 401 (same message to prevent enumeration)."""
        models["user_model"].get_user_by_email.return_value = None
        resp = client.post(
            "/auth/login",
            json={
                "email": "nobody@eura.style",
                "password": "Whatever123!",
            },
        )
        assert resp.status_code == 401

    def test_login_rate_limited(self, client, models):
        models["rate_limiter"].is_rate_limited.return_value = (True, 0, 60)
        resp = client.post(
            "/auth/login",
            json={
                "email": _EMAIL,
                "password": "x",
            },
        )
        assert resp.status_code == 429


# ---------------------------------------------------------------------------
# Refresh
# ---------------------------------------------------------------------------


class TestRefresh:
    def test_refresh_success(self, client, models):
        """POST /auth/refresh → new token pair."""
        with (
            patch("api.routes.auth.decode_token", return_value={"type": "refresh", "sub": _USER_ID}),
            patch("api.routes.auth.get_token_hash", return_value="hash"),
            patch("api.routes.auth.create_access_token", return_value="new_access.jwt"),
            patch(
                "api.routes.auth.create_refresh_token",
                return_value=("new_refresh.jwt", _NOW + timedelta(days=7), "new_hash"),
            ),
        ):
            resp = client.post(
                "/auth/refresh",
                json={
                    "refresh_token": "old_refresh.jwt",
                },
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert body["data"]["accessToken"] == "new_access.jwt"
        assert body["data"]["refreshToken"] == "new_refresh.jwt"

    def test_refresh_invalid_token(self, client, models):
        """Invalid refresh token → 401."""
        from fastapi import HTTPException

        with patch("api.routes.auth.decode_token", side_effect=HTTPException(status_code=401)):
            resp = client.post(
                "/auth/refresh",
                json={
                    "refresh_token": "bad_token",
                },
            )
        assert resp.status_code == 401

    def test_refresh_revoked_token(self, client, models):
        """Revoked refresh token → 401."""
        models["token_model"].validate_refresh_token.return_value = None
        with (
            patch("api.routes.auth.decode_token", return_value={"type": "refresh", "sub": _USER_ID}),
            patch("api.routes.auth.get_token_hash", return_value="hash"),
        ):
            resp = client.post(
                "/auth/refresh",
                json={
                    "refresh_token": "revoked.jwt",
                },
            )
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------


class TestLogout:
    def test_logout_success(self, client, models):
        """POST /auth/logout → 200, revokes tokens."""
        resp = client.post("/auth/logout")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        models["token_model"].revoke_all_user_tokens.assert_called_once_with(_USER_ID)


# ---------------------------------------------------------------------------
# Envelope shape validation
# ---------------------------------------------------------------------------


class TestEnvelopeContract:
    """Every response must have the {success, data/error} shape the iOS app expects."""

    def test_success_envelope_has_required_keys(self, client, models):
        with (
            patch("api.routes.auth.verify_password", return_value=True),
            patch("api.routes.auth.create_access_token", return_value="a"),
            patch("api.routes.auth.create_refresh_token", return_value=("r", _NOW, "h")),
        ):
            resp = client.post(
                "/auth/login",
                json={
                    "email": _EMAIL,
                    "password": "x",
                },
            )
        body = resp.json()
        assert "success" in body
        assert "data" in body

    def test_error_envelope_shape(self, client, models):
        """Error responses should have detail field (FastAPI convention)."""
        models["user_model"].get_user_by_email.return_value = None
        resp = client.post(
            "/auth/login",
            json={
                "email": "x@x.com",
                "password": "x",
            },
        )
        body = resp.json()
        assert "detail" in body
