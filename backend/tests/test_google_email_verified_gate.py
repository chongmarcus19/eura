"""Google account-linking must not trust an unverified email claim.

`google_auth` upserts by google_id first, then falls back to matching on EMAIL and
linking the Google identity onto whatever account already holds that address. A
google_id match is proof of the Google account. An email match is only proof of a
CLAIM to that address — and a Workspace admin can create accounts with arbitrary
unverified emails, so without a check on `email_verified` an attacker who controls
any domain can mint a `victim@…`-shaped claim and link straight into the victim's
password account, taking the closet, taste identity and memory with it.

Google's own guidance: use `email` for account linking only when `email_verified`.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import auth as auth_routes
from api.routes.auth import _claim_is_true

_VICTIM = {"id": "11111111-1111-1111-1111-111111111111", "email": "victim@gmail.com", "name": "Victim"}


# --- the claim parser ------------------------------------------------------


@pytest.mark.parametrize("value", [True, "true", "True", "  TRUE  "])
def test_verified_shapes(value):
    """Providers send this as a bool or the STRING "true"."""
    assert _claim_is_true(value) is True


@pytest.mark.parametrize("value", [False, "false", "False", None, "", 0, 1, "1", "yes", {}, []])
def test_everything_else_is_unverified(value):
    """Absent must read the same as false. Defaulting the other way would make a
    missing claim indistinguishable from a verified one — the whole failure."""
    assert _claim_is_true(value) is False


# --- the route -------------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(auth_routes.router)
    monkeypatch.setattr(auth_routes, "create_access_token", lambda *a, **k: "access")
    monkeypatch.setattr(auth_routes, "create_refresh_token", lambda *a, **k: ("refresh", None, "hash"))
    monkeypatch.setattr(auth_routes, "token_model", MagicMock())
    monkeypatch.setattr(auth_routes, "rate_limiter", MagicMock(is_rate_limited=lambda *a, **k: (False, 0, 0)))
    # The route refuses with 503 "not configured" before it ever looks at a token.
    monkeypatch.setattr(auth_routes, "GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
    return TestClient(app)


def _google_returns(monkeypatch, claims):
    from google.oauth2 import id_token as google_id_token

    monkeypatch.setattr(google_id_token, "verify_oauth2_token", lambda *a, **k: claims)


def _user_model(monkeypatch, *, by_sub=None, by_email=None):
    m = MagicMock()
    m.get_user_by_google_id.return_value = by_sub
    m.get_user_by_email.return_value = dict(by_email) if by_email else None
    m.get_user_stats.return_value = {}
    m.create_social_user.return_value = {"id": "new-id", "email": "new@x.com"}
    monkeypatch.setattr(auth_routes, "user_model", m)
    return m


def test_an_unverified_email_cannot_link_into_an_existing_account(client, monkeypatch):
    """THE test. Attacker holds a Google account asserting the victim's address."""
    _google_returns(monkeypatch, {"sub": "attacker-sub", "email": _VICTIM["email"], "email_verified": False})
    m = _user_model(monkeypatch, by_sub=None, by_email=_VICTIM)

    r = client.post("/auth/google", json={"idToken": "x"})

    assert r.status_code == 403
    assert r.headers.get("X-Error-Code") == "AUTH_EMAIL_NOT_VERIFIED"
    m.link_google_id.assert_not_called()
    m.create_social_user.assert_not_called()


def test_a_missing_claim_is_treated_as_unverified(client, monkeypatch):
    """Absent must not be a bypass — this is the shape a stripped claim takes."""
    _google_returns(monkeypatch, {"sub": "attacker-sub", "email": _VICTIM["email"]})
    m = _user_model(monkeypatch, by_sub=None, by_email=_VICTIM)

    r = client.post("/auth/google", json={"idToken": "x"})

    assert r.status_code == 403
    m.link_google_id.assert_not_called()


def test_a_verified_email_still_links(client, monkeypatch):
    """The legitimate case must keep working — same Gmail, password account, links."""
    _google_returns(monkeypatch, {"sub": "real-sub", "email": _VICTIM["email"], "email_verified": True})
    m = _user_model(monkeypatch, by_sub=None, by_email=_VICTIM)

    r = client.post("/auth/google", json={"idToken": "x"})

    assert r.status_code == 200
    m.link_google_id.assert_called_once_with(_VICTIM["id"], "real-sub")


def test_a_google_id_match_does_not_depend_on_the_email_claim(client, monkeypatch):
    """Matching google_id IS proof of the account. The gate must not touch this path."""
    _google_returns(monkeypatch, {"sub": "real-sub", "email": _VICTIM["email"], "email_verified": False})
    m = _user_model(monkeypatch, by_sub=dict(_VICTIM), by_email=None)

    r = client.post("/auth/google", json={"idToken": "x"})

    assert r.status_code == 200
    m.get_user_by_email.assert_not_called()


def test_an_unverified_email_with_no_existing_account_still_creates(client, monkeypatch):
    """The gate protects EXISTING accounts. With nothing to hijack there is nothing
    to refuse — otherwise we lock out legitimate first-time sign-ups."""
    _google_returns(monkeypatch, {"sub": "new-sub", "email": "nobody@gmail.com", "email_verified": False})
    m = _user_model(monkeypatch, by_sub=None, by_email=None)

    r = client.post("/auth/google", json={"idToken": "x"})

    assert r.status_code == 200
    m.create_social_user.assert_called_once()
