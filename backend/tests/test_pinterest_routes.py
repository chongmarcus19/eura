"""Integration tests for Pinterest OAuth routes.

Covers:
- Token-expiry timezone-aware vs naive comparison
- Callback state handling (no force-insert into _pending_states)
- Disconnect already-disconnected returns envelope
- Status endpoint with/without connection
"""

import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_USER_ID = str(uuid.uuid4())
_FAKE_USER = {"user_id": _USER_ID, "email": "test@eura.style"}


def _make_connection(**overrides):
    base = {
        "user_id": _USER_ID,
        "access_token": "valid_token",
        "refresh_token": "refresh_tok",
        "token_expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        "pinterest_user_id": "pin123",
        "pinterest_username": "tester",
        "onboarding_status": "complete",
        "onboarding_completed": True,
        "pins_scanned_count": 42,
        "mira_board_id": "board123",
        "last_synced_at": datetime.now(timezone.utc).isoformat(),
        "last_sync_error": None,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def client():
    from api.auth import get_current_user
    from api.routes.pinterest import router as pinterest_router

    app = FastAPI()
    app.include_router(pinterest_router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER

    with TestClient(app) as c:
        yield c

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Token expiry timezone handling
# ---------------------------------------------------------------------------


class TestTokenExpiryTimezone:
    """Verify _get_valid_access_token handles naive and aware datetimes."""

    def test_aware_datetime_no_crash(self, client):
        """Token with timezone-aware expiry should not crash."""
        import asyncio

        from api.routes.pinterest import _get_valid_access_token

        # Aware datetime (UTC) — far future, should NOT trigger refresh
        conn = _make_connection(token_expires_at=(datetime.now(timezone.utc) + timedelta(hours=2)).isoformat())
        mock_conn_model = MagicMock()
        mock_conn_model.get_connection.return_value = conn

        with (
            patch("api.routes.pinterest.PinterestConnectionModel", return_value=mock_conn_model),
            patch("services.storage.closet_db.ClosetDatabase", return_value=MagicMock()),
        ):
            token = asyncio.run(_get_valid_access_token(_USER_ID))
        assert token == "valid_token"

    def test_naive_datetime_no_crash(self, client):
        """Token with naive (no timezone) expiry should not crash."""
        import asyncio

        from api.routes.pinterest import _get_valid_access_token

        # Naive datetime (no tzinfo) — far future.
        # Built from UTC, then stripped of tzinfo. It used to be built from datetime.now() (LOCAL),
        # and _get_valid_access_token reads a naive stamp AS UTC — so in any behind-UTC timezone
        # "two hours from local now" is already in the past as UTC, the token read as expired, and
        # the test made a real network call to Pinterest's refresh endpoint. Green in CI (UTC),
        # red on any US-timezone laptop.
        naive_future = (
            (datetime.now(timezone.utc) + timedelta(hours=2)).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
        )
        conn = _make_connection(token_expires_at=naive_future)
        mock_conn_model = MagicMock()
        mock_conn_model.get_connection.return_value = conn

        with (
            patch("api.routes.pinterest.PinterestConnectionModel", return_value=mock_conn_model),
            patch("services.storage.closet_db.ClosetDatabase", return_value=MagicMock()),
        ):
            token = asyncio.run(_get_valid_access_token(_USER_ID))
        assert token == "valid_token"

    def test_expired_token_triggers_refresh(self, client):
        """Expired token should trigger refresh flow."""
        import asyncio

        from api.routes.pinterest import _get_valid_access_token

        # Expired 1 hour ago
        expired = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        conn = _make_connection(token_expires_at=expired, refresh_token="refresh_tok")
        mock_conn_model = MagicMock()
        mock_conn_model.get_connection.return_value = conn

        mock_oauth = MagicMock()
        mock_oauth.refresh_access_token = AsyncMock(
            return_value={
                "access_token": "new_token",
                "refresh_token": "new_refresh",
                "expires_at": datetime.now(timezone.utc) + timedelta(hours=1),
            }
        )

        with (
            patch("api.routes.pinterest.PinterestConnectionModel", return_value=mock_conn_model),
            patch("services.storage.closet_db.ClosetDatabase", return_value=MagicMock()),
            patch("api.routes.pinterest.get_pinterest_oauth", return_value=mock_oauth),
        ):
            token = asyncio.run(_get_valid_access_token(_USER_ID))
        assert token == "new_token"
        mock_conn_model.update_token.assert_called_once()

    def test_malformed_expires_at_forces_refresh(self, client):
        """Malformed token_expires_at should force refresh, not 500."""
        import asyncio

        from api.routes.pinterest import _get_valid_access_token

        conn = _make_connection(token_expires_at="not-a-date", refresh_token="refresh_tok")
        mock_conn_model = MagicMock()
        mock_conn_model.get_connection.return_value = conn

        mock_oauth = MagicMock()
        mock_oauth.refresh_access_token = AsyncMock(
            return_value={
                "access_token": "refreshed_token",
                "refresh_token": "new_refresh",
                "expires_at": datetime.now(timezone.utc) + timedelta(hours=1),
            }
        )

        with (
            patch("api.routes.pinterest.PinterestConnectionModel", return_value=mock_conn_model),
            patch("services.storage.closet_db.ClosetDatabase", return_value=MagicMock()),
            patch("api.routes.pinterest.get_pinterest_oauth", return_value=mock_oauth),
        ):
            token = asyncio.run(_get_valid_access_token(_USER_ID))
        assert token == "refreshed_token"
        mock_conn_model.update_token.assert_called_once()

    def test_no_connection_raises_404(self, client):
        """No Pinterest connection → 404."""
        import asyncio

        from fastapi import HTTPException

        from api.routes.pinterest import _get_valid_access_token

        mock_conn_model = MagicMock()
        mock_conn_model.get_connection.return_value = None

        with (
            patch("api.routes.pinterest.PinterestConnectionModel", return_value=mock_conn_model),
            patch("services.storage.closet_db.ClosetDatabase", return_value=MagicMock()),
        ):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(_get_valid_access_token(_USER_ID))
            assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# Callback state handling
# ---------------------------------------------------------------------------


class TestCallbackState:
    """Verify callback validates HMAC-signed state and exchanges code."""

    def test_callback_valid_signed_state(self, client):
        """Callback with valid HMAC-signed state should exchange code."""
        from api.routes.pinterest import _sign_oauth_state

        state = _sign_oauth_state(_USER_ID)

        mock_oauth = MagicMock()
        mock_oauth.exchange_code_direct = AsyncMock(
            return_value={
                "access_token": "tok",
                "refresh_token": "ref",
                "expires_at": datetime.now(timezone.utc) + timedelta(hours=1),
            }
        )

        mock_client = MagicMock()
        mock_client.get_user_account = AsyncMock(return_value={"id": "pin1", "username": "test"})

        mock_conn_model = MagicMock()

        with (
            patch("api.routes.pinterest.get_pinterest_oauth", return_value=mock_oauth),
            patch("api.routes.pinterest.PinterestClient", return_value=mock_client),
            patch("api.routes.pinterest.PinterestConnectionModel", return_value=mock_conn_model),
            patch("services.storage.closet_db.ClosetDatabase", return_value=MagicMock()) as mock_db_cls,
        ):
            mock_db = MagicMock()
            mock_conn = MagicMock()
            mock_conn.__enter__ = MagicMock(return_value=mock_conn)
            mock_conn.__exit__ = MagicMock(return_value=False)
            mock_conn.cursor.return_value = MagicMock()
            mock_db.get_connection.return_value = mock_conn
            mock_db_cls.return_value = mock_db

            resp = client.get(
                "/pinterest/callback",
                params={
                    "code": "auth_code_123",
                    "state": state,
                },
            )

        mock_oauth.exchange_code_direct.assert_called_once_with("auth_code_123")
        assert resp.status_code == 200
        assert "Pinterest Connected" in resp.text

    def test_callback_forged_state_rejected(self, client):
        """State with tampered signature should be rejected."""
        import base64 as b64

        user_encoded = b64.urlsafe_b64encode(_USER_ID.encode()).decode()
        # Forge a state with a fake signature
        forged_state = f"{user_encoded}:fakenonce:9999999999:deadbeef"
        resp = client.get(
            "/pinterest/callback",
            params={
                "code": "auth_code_123",
                "state": forged_state,
            },
        )
        assert resp.status_code == 200
        assert "Invalid" in resp.text or "expired" in resp.text

    def test_callback_bad_state_returns_error(self, client):
        """State with wrong format should return error HTML."""
        resp = client.get(
            "/pinterest/callback",
            params={
                "code": "auth_code_123",
                "state": "not-valid-base64!!!:nonce",
            },
        )
        assert resp.status_code == 200
        assert "Invalid" in resp.text or "expired" in resp.text


# ---------------------------------------------------------------------------
# Connect
# ---------------------------------------------------------------------------


class TestConnect:
    def test_connect_missing_signing_key_returns_503(self, client):
        """Empty JWT_SECRET_KEY should return 503, not unhandled 500."""
        mock_oauth = MagicMock()
        mock_oauth.get_authorization_url.return_value = ("https://auth.example.com", "state123")
        with (
            patch("api.routes.pinterest.get_pinterest_oauth", return_value=mock_oauth),
            patch("api.routes.pinterest._sign_oauth_state", side_effect=RuntimeError("JWT_SECRET_KEY is not set")),
            patch("api.routes.pinterest.is_pinterest_configured", return_value=True),
        ):
            resp = client.post("/pinterest/connect")
        assert resp.status_code == 503
        assert "misconfigured" in resp.json()["detail"].lower()


# ---------------------------------------------------------------------------
# Disconnect
# ---------------------------------------------------------------------------


class TestDisconnect:
    def test_disconnect_no_connection(self, client):
        """Disconnect with no connection returns envelope."""
        mock_conn_model = MagicMock()
        mock_conn_model.get_connection.return_value = None

        with (
            patch("api.routes.pinterest.PinterestConnectionModel", return_value=mock_conn_model),
            patch("api.routes.pinterest.PinterestBoardScanModel"),
            patch("api.routes.pinterest.StyleSignalModel"),
            patch("services.storage.closet_db.ClosetDatabase", return_value=MagicMock()),
        ):
            resp = client.delete("/pinterest/disconnect")

        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert "No Pinterest connection" in body["data"]["message"]


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------


class TestStatus:
    def test_status_no_connection(self, client):
        mock_conn_model = MagicMock()
        mock_conn_model.get_connection.return_value = None

        with (
            patch("api.routes.pinterest.PinterestConnectionModel", return_value=mock_conn_model),
            patch("services.storage.closet_db.ClosetDatabase", return_value=MagicMock()),
        ):
            resp = client.get("/pinterest/status")

        assert resp.status_code == 200
        body = resp.json()
        assert body["has_pinterest_data"] is False

    def test_status_with_connection(self, client):
        mock_conn_model = MagicMock()
        mock_conn_model.get_connection.return_value = _make_connection()

        with (
            patch("api.routes.pinterest.PinterestConnectionModel", return_value=mock_conn_model),
            patch("services.storage.closet_db.ClosetDatabase", return_value=MagicMock()),
        ):
            resp = client.get("/pinterest/status")

        assert resp.status_code == 200
        body = resp.json()
        assert body["has_pinterest_data"] is True
        assert body["onboarding_completed"] is True
