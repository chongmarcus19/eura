"""Apple's "Hide My Email" hands us random@privaterelay.appleid.com instead of the user's real
address, so email-based linking finds nothing and creates a SECOND account — the same person
ends up with their closet under one and an empty one under the relay.

Board #142/#144 ruled the NUDGE (option b): detect it, tell them, never block. The flag must
fire on exactly one case — a NEW account created from a relay address — because that is the
only case where the user might be in the wrong place. Firing it on a returning user, or on a
relay address that linked to an existing account, is noise on a correct outcome.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import auth as auth_routes
from api.routes.auth import _is_apple_relay_email

_RELAY = "k7m2x9p4@privaterelay.appleid.com"
_REAL = "jane.doe@example.com"
_EXISTING = {"id": "11111111-1111-1111-1111-111111111111", "email": _REAL, "name": "W"}


# --- the detector -----------------------------------------------------------


@pytest.mark.parametrize(
    "email",
    [_RELAY, "ABC@PRIVATERELAY.APPLEID.COM", "  x@privaterelay.appleid.com  "],
)
def test_relay_addresses_are_detected(email):
    assert _is_apple_relay_email(email) is True


@pytest.mark.parametrize(
    "email",
    [
        _REAL,
        None,
        "",
        "someone@apple.com",
        "notprivaterelay.appleid.com",
        # A lookalike domain must NOT match — endswith without the "@" would accept this.
        "attacker@evilprivaterelay.appleid.com",
    ],
)
def test_everything_else_is_not_a_relay(email):
    assert _is_apple_relay_email(email) is False


# --- the route --------------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(auth_routes.router)
    monkeypatch.setattr(auth_routes, "APPLE_CLIENT_ID", "com.eura.app")
    monkeypatch.setattr(auth_routes, "create_access_token", lambda *a, **k: "access")
    monkeypatch.setattr(auth_routes, "create_refresh_token", lambda *a, **k: ("refresh", None, "hash"))
    monkeypatch.setattr(auth_routes, "token_model", MagicMock())
    monkeypatch.setattr(auth_routes, "rate_limiter", MagicMock(is_rate_limited=lambda *a, **k: (False, 0, 0)))
    return TestClient(app)


def _apple_returns(monkeypatch, claims):
    """Apple verification is a JWKS fetch plus a decode. apple_auth imports jwt/requests
    INSIDE the function, so the route module has no attribute to patch — the source
    modules are the seam."""
    import jwt as pyjwt
    import requests as http_requests
    from jwt.algorithms import RSAAlgorithm

    monkeypatch.setattr(pyjwt, "decode", lambda *a, **k: claims)
    monkeypatch.setattr(pyjwt, "get_unverified_header", lambda *a, **k: {"kid": "k"})
    monkeypatch.setattr(
        http_requests,
        "get",
        lambda *a, **k: MagicMock(json=lambda: {"keys": [{"kid": "k", "kty": "RSA"}]}),
    )
    monkeypatch.setattr(RSAAlgorithm, "from_jwk", staticmethod(lambda *a, **k: "key"))


def _users(monkeypatch, *, by_sub=None, by_email=None, created_email=None):
    m = MagicMock()
    m.get_user_by_apple_id.return_value = by_sub
    m.get_user_by_email.return_value = dict(by_email) if by_email else None
    m.get_user_stats.return_value = {}
    m.create_social_user.return_value = {"id": "new-id", "email": created_email}
    monkeypatch.setattr(auth_routes, "user_model", m)
    return m


def _post(client):
    return client.post("/auth/apple", json={"identityToken": "tok"})


def test_a_new_account_from_a_relay_address_raises_the_flag(client, monkeypatch):
    """THE case the nudge exists for."""
    _apple_returns(monkeypatch, {"sub": "apple-sub", "email": _RELAY})
    _users(monkeypatch, by_sub=None, by_email=None, created_email=_RELAY)

    r = _post(client)
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["isNewUser"] is True
    assert data["usedAppleRelay"] is True


def test_a_relay_address_that_LINKS_does_not_nudge(client, monkeypatch):
    """If the relay somehow matches an existing account the user is already where they
    belong — nudging them would be noise on a correct outcome."""
    _apple_returns(monkeypatch, {"sub": "apple-sub", "email": _RELAY})
    _users(monkeypatch, by_sub=None, by_email={"id": "x", "email": _RELAY})

    data = _post(client).json()["data"]
    assert data["isNewUser"] is False
    assert data["usedAppleRelay"] is False


def test_a_returning_apple_user_never_nudges(client, monkeypatch):
    """Matched on apple_id — the sub is proof, and email never enters it."""
    _apple_returns(monkeypatch, {"sub": "apple-sub", "email": None})
    _users(monkeypatch, by_sub=dict(_EXISTING))

    data = _post(client).json()["data"]
    assert data["isNewUser"] is False
    assert data["usedAppleRelay"] is False


def test_share_my_email_linking_to_an_existing_account_does_not_nudge(client, monkeypatch):
    """Wahab's live 2026-08-21 path: Share My Email, real address, links, no nudge."""
    _apple_returns(monkeypatch, {"sub": "apple-sub", "email": _REAL})
    m = _users(monkeypatch, by_sub=None, by_email=_EXISTING)

    data = _post(client).json()["data"]
    assert data["usedAppleRelay"] is False
    m.link_apple_id.assert_called_once_with(_EXISTING["id"], "apple-sub")


def test_a_new_account_from_a_REAL_address_does_not_nudge(client, monkeypatch):
    """A genuinely new user who shared their real email has nothing to be told."""
    _apple_returns(monkeypatch, {"sub": "apple-sub", "email": _REAL})
    _users(monkeypatch, by_sub=None, by_email=None, created_email=_REAL)

    data = _post(client).json()["data"]
    assert data["isNewUser"] is True
    assert data["usedAppleRelay"] is False
