"""Tests for the voice ticket mechanism (security audit F2).

Covers: minting, resolution, expiry, and the identity cascade in hume.py.
Offline — no DB, no network, no model loading.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


# ---------------------------------------------------------------------------
# voice_ticket service — mint / resolve / prune
# ---------------------------------------------------------------------------


class _FakeCursor:
    def __init__(self):
        self.rows: list[dict] = []
        self._last_params = None

    def execute(self, sql, params=None):
        self._last_params = params

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def mock_db():
    cursor = _FakeCursor()
    conn = _FakeConn(cursor)
    db = MagicMock()
    db.get_connection.return_value = conn
    with patch("services.voice.voice_ticket.ClosetDatabase", return_value=db):
        yield cursor


def test_mint_returns_ticket_and_expiry(mock_db):
    from services.voice.voice_ticket import mint_voice_ticket

    ticket, expires_in = mint_voice_ticket("user-123")
    assert isinstance(ticket, str)
    assert len(ticket) > 20
    assert 1700 < expires_in <= 1800  # ~30 minutes


def test_resolve_returns_user_for_valid_ticket(mock_db):
    from services.voice.voice_ticket import resolve_voice_ticket

    mock_db.rows = [{"user_id": "abc-def"}]
    assert resolve_voice_ticket("some-ticket") == "abc-def"


def test_resolve_returns_none_for_expired_or_missing(mock_db):
    from services.voice.voice_ticket import resolve_voice_ticket

    mock_db.rows = []
    assert resolve_voice_ticket("expired-ticket") is None


def test_resolve_returns_none_for_none_input(mock_db):
    from services.voice.voice_ticket import resolve_voice_ticket

    assert resolve_voice_ticket(None) is None


def test_resolve_returns_none_for_empty_string(mock_db):
    from services.voice.voice_ticket import resolve_voice_ticket

    assert resolve_voice_ticket("") is None


# ---------------------------------------------------------------------------
# Identity resolution cascade — ticket takes priority
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated(monkeypatch):
    """Isolate hume.py identity resolution from the DB and session store."""
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-0123456789abcdef-0123456789abcdef")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key")

    import api.auth as auth

    monkeypatch.setattr(auth, "JWT_SECRET_KEY", "test-secret-0123456789abcdef-0123456789abcdef")


def test_ticket_resolves_before_token(isolated, monkeypatch):
    """Voice ticket takes priority over a JWT."""
    import api.routes.hume as hume

    monkeypatch.setattr(
        "services.voice.voice_ticket.resolve_voice_ticket",
        lambda t: "ticket-user" if t == "good-ticket" else None,
    )

    user_id, source = hume._resolve_turn_user_id_with_source(
        token=None, custom_session_id=None, voice_ticket="good-ticket"
    )
    assert user_id == "ticket-user"
    assert source == "ticket"


def test_falls_through_to_token_when_ticket_invalid(isolated, monkeypatch):
    """An expired/invalid ticket falls through to JWT resolution."""
    import api.routes.hume as hume
    from api.auth import create_access_token

    monkeypatch.setattr(
        "services.voice.voice_ticket.resolve_voice_ticket",
        lambda t: None,
    )

    jwt = create_access_token("jwt-user", "test@example.com")
    user_id, source = hume._resolve_turn_user_id_with_source(
        token=jwt, custom_session_id=None, voice_ticket="expired-ticket"
    )
    assert user_id == "jwt-user"
    assert source == "token"


def test_refuses_turn_when_nothing_resolves(isolated, monkeypatch):
    """With no ticket, no token, and no session match, the turn is refused."""
    import api.routes.hume as hume

    monkeypatch.setattr(
        "services.voice.voice_ticket.resolve_voice_ticket",
        lambda t: None,
    )

    with pytest.raises(Exception) as exc_info:
        hume._resolve_turn_user_id_with_source(token=None, custom_session_id=None, voice_ticket="bad")
    assert exc_info.value.status_code == 401


def test_no_borrow_path_exists(isolated):
    """The borrow and dev fallback paths have been deleted."""
    import inspect

    import api.routes.hume as hume

    source = inspect.getsource(hume._resolve_turn_user_id_with_source)
    assert "borrow" not in source.lower() or "deleted" in source.lower()
    assert "DEV_USER_ID" not in source
    assert '"test-user"' not in source


# ---------------------------------------------------------------------------
# /voice/hume-token response shape
# ---------------------------------------------------------------------------


def test_hume_token_response_includes_voice_ticket(isolated, monkeypatch):
    """The hume-token endpoint must return a voice_ticket alongside the access token."""
    import api.routes.voice as voice_mod

    monkeypatch.setattr(
        voice_mod,
        "get_access_token",
        lambda force_refresh=False: ("hume-token-value", 1800),
    )
    monkeypatch.setattr(
        voice_mod,
        "mint_voice_ticket",
        lambda user_id: ("minted-ticket", 1800),
    )

    from fastapi.testclient import TestClient

    import api.main as main_mod
    from api.auth import create_access_token

    client = TestClient(main_mod.app)
    token = create_access_token("test-user-id", "test@example.com")
    resp = client.get("/voice/hume-token", headers={"Authorization": f"Bearer {token}"})
    body = resp.json()

    assert body["success"] is True
    assert "voice_ticket" in body["data"]
    assert body["data"]["voice_ticket"] == "minted-ticket"
