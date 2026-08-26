"""Sign in with Apple: code exchange and revocation on deletion — audit F5.

Apple has required since June 2022 that an app offering account deletion and
using Sign in with Apple call the REST revoke endpoint, and reviewers have
rejected under 5.1.1(v) for exactly this. The old flow verified the identity
token and stopped, so no refresh token was ever stored and there was nothing to
revoke — Eura stayed listed under the user's Apple ID after their account was
gone.

The awkward part, and what most of these tests pin: Apple issues no static
client secret. Every call needs a freshly signed ES256 JWT, and the private key
arrives from Railway as a single line with literal backslash-n in it.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.apple import signin


# A throwaway P-256 key. Generated for this test file; not a credential.
TEST_P8 = """-----BEGIN PRIVATE KEY-----
MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQgevZzL1gdAFr88hb2
OF/2NxApJCzGCEDdfSp6VQO30hyhRANCAAQRWz+jn65BtOMvdyHKcvjBeBSDZH2r
1RTwjmYSi9R/zpBnuQ4EiMnCqfMPWiZqB4QdbAd0E7oH50VpuZ1P087G
-----END PRIVATE KEY-----"""


class _Response:
    def __init__(self, status_code=200, payload=None, bad_json=False):
        self.status_code = status_code
        self._payload = payload or {}
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("not json")
        return self._payload


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("APPLE_SIGN_IN_PRIVATE_KEY", TEST_P8)
    monkeypatch.setenv("APPLE_SIGN_IN_KEY_ID", "KEYID12345")
    monkeypatch.setenv("APPLE_TEAM_ID", "TEAMID1234")
    monkeypatch.setenv("APPLE_CLIENT_ID", "com.mirafashionai.mira")


def _capture(monkeypatch, response):
    calls = []

    def _post(url, data=None, headers=None, timeout=None):
        calls.append({"url": url, "data": data})
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(signin.requests, "post", _post)
    return calls


# --- client secret ----------------------------------------------------------


def test_client_secret_is_a_signed_es256_jwt_with_the_key_id(configured):
    import jwt as pyjwt

    secret = signin._build_client_secret()

    header = pyjwt.get_unverified_header(secret)
    assert header["alg"] == "ES256"
    assert header["kid"] == "KEYID12345"

    claims = pyjwt.decode(secret, options={"verify_signature": False}, audience=signin.APPLE_AUDIENCE)
    assert claims["iss"] == "TEAMID1234"
    assert claims["sub"] == "com.mirafashionai.mira"
    assert claims["aud"] == "https://appleid.apple.com"
    assert claims["exp"] > time.time()


def test_escaped_newlines_in_the_key_are_normalised(monkeypatch, configured):
    """Railway and .env files collapse the .p8 to one line with literal \\n.
    PEM parsing fails on that with a message that does not say why."""
    monkeypatch.setenv("APPLE_SIGN_IN_PRIVATE_KEY", TEST_P8.replace("\n", "\\n"))

    secret = signin._build_client_secret()

    assert secret  # would raise if the PEM had not been repaired


def test_missing_configuration_names_every_absent_variable(monkeypatch):
    for name in ("APPLE_SIGN_IN_PRIVATE_KEY", "APPLE_SIGN_IN_KEY_ID", "APPLE_TEAM_ID", "APPLE_CLIENT_ID"):
        monkeypatch.delenv(name, raising=False)

    assert signin.is_configured() is False
    with pytest.raises(signin.AppleSignInError) as exc:
        signin._build_client_secret()

    for name in ("APPLE_SIGN_IN_PRIVATE_KEY", "APPLE_SIGN_IN_KEY_ID", "APPLE_TEAM_ID", "APPLE_CLIENT_ID"):
        assert name in str(exc.value)


def test_a_malformed_key_does_not_leak_its_contents(monkeypatch, configured):
    monkeypatch.setenv("APPLE_SIGN_IN_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nnot-a-key\n-----END PRIVATE KEY-----")

    with pytest.raises(signin.AppleSignInError) as exc:
        signin._build_client_secret()

    assert "not-a-key" not in str(exc.value)


def test_is_configured_is_false_when_one_piece_is_missing(monkeypatch, configured):
    monkeypatch.delenv("APPLE_TEAM_ID", raising=False)

    assert signin.is_configured() is False


# --- code exchange ----------------------------------------------------------


def test_exchange_posts_the_documented_grant(monkeypatch, configured):
    calls = _capture(monkeypatch, _Response(payload={"refresh_token": "rt-1"}))

    assert signin.exchange_authorization_code("code-123") == "rt-1"

    assert calls[0]["url"] == "https://appleid.apple.com/auth/token"
    assert calls[0]["data"]["grant_type"] == "authorization_code"
    assert calls[0]["data"]["code"] == "code-123"
    assert calls[0]["data"]["client_id"] == "com.mirafashionai.mira"
    assert calls[0]["data"]["client_secret"]


def test_exchange_returns_none_when_apple_omits_the_refresh_token(monkeypatch, configured):
    """Happens when the code was already redeemed. Not an error — there is just
    nothing to store."""
    _capture(monkeypatch, _Response(payload={"access_token": "at-1"}))

    assert signin.exchange_authorization_code("code-123") is None


def test_exchange_raises_on_a_non_200(monkeypatch, configured):
    _capture(monkeypatch, _Response(status_code=400, payload={"error": "invalid_grant"}))

    with pytest.raises(signin.AppleSignInError, match="400"):
        signin.exchange_authorization_code("code-123")


def test_exchange_wraps_transport_failures(monkeypatch, configured):
    _capture(monkeypatch, requests.Timeout("apple is slow"))

    with pytest.raises(signin.AppleSignInError, match="failed"):
        signin.exchange_authorization_code("code-123")


# --- revocation -------------------------------------------------------------


def test_revoke_posts_the_token_with_the_right_hint(monkeypatch, configured):
    calls = _capture(monkeypatch, _Response(status_code=200))

    signin.revoke_refresh_token("rt-1")

    assert calls[0]["url"] == "https://appleid.apple.com/auth/revoke"
    assert calls[0]["data"]["token"] == "rt-1"
    assert calls[0]["data"]["token_type_hint"] == "refresh_token"


def test_revoke_raises_on_a_non_200(monkeypatch, configured):
    _capture(monkeypatch, _Response(status_code=400))

    with pytest.raises(signin.AppleSignInError, match="400"):
        signin.revoke_refresh_token("rt-1")


# --- deletion ordering ------------------------------------------------------


def _run_delete_account(monkeypatch, stored_token, revoke):
    import asyncio

    from api.routes import user as user_routes

    order: list[str] = []

    def _revoke(token):
        order.append(f"revoke:{token}")
        return revoke(token)

    monkeypatch.setattr(user_routes.apple_signin, "revoke_refresh_token", _revoke)
    monkeypatch.setattr(user_routes.user_model, "get_apple_refresh_token", lambda uid: stored_token)
    monkeypatch.setattr(user_routes.s3_storage, "delete_user_objects", lambda uid: order.append("s3") or 0)
    monkeypatch.setattr(user_routes.user_model, "delete_user", lambda uid: order.append("db") or True)

    result = asyncio.run(user_routes.delete_account(current_user={"user_id": "u-1", "email": "a@b.com"}))
    return result, order


def test_revoke_runs_before_the_cascade_that_would_destroy_the_token(monkeypatch):
    result, order = _run_delete_account(monkeypatch, "rt-1", lambda t: None)

    assert result["success"] is True
    assert order == ["revoke:rt-1", "s3", "db"]


def test_no_stored_token_means_no_apple_call(monkeypatch):
    """Users who signed in before F5, or who never used Apple at all."""
    result, order = _run_delete_account(monkeypatch, None, lambda t: None)

    assert result["success"] is True
    assert order == ["s3", "db"]


def test_a_failed_revoke_does_not_block_deletion(monkeypatch):
    """5.1.1(v) requires deletion to work. Apple being down must not trap the
    user in an account they asked to remove."""

    def _boom(token):
        raise signin.AppleSignInError("Apple revoke returned 500")

    result, order = _run_delete_account(monkeypatch, "rt-1", _boom)

    assert result["success"] is True
    assert order == ["revoke:rt-1", "s3", "db"]


# --- the wiring into the sign-in route --------------------------------------
#
# Everything above tests the SERVICE. None of it caught the exchange block
# landing in the Google handler instead of the Apple one — the service was
# correct, the deletion path was correct, and the route that had to call it
# never did. CI caught it. These tests are what should have.


@pytest.fixture
def apple_client(monkeypatch):
    from unittest.mock import MagicMock

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import auth as auth_routes

    app = FastAPI()
    app.include_router(auth_routes.router)
    monkeypatch.setattr(auth_routes, "APPLE_CLIENT_ID", "com.eura.app")
    monkeypatch.setattr(auth_routes, "create_access_token", lambda *a, **k: "access")
    monkeypatch.setattr(auth_routes, "create_refresh_token", lambda *a, **k: ("refresh", None, "hash"))
    monkeypatch.setattr(auth_routes, "token_model", MagicMock())
    monkeypatch.setattr(auth_routes, "rate_limiter", MagicMock(is_rate_limited=lambda *a, **k: (False, 0, 0)))

    # Apple verification imports jwt/requests INSIDE the function, so the source
    # modules are the seam (same approach as test_apple_relay_nudge).
    import jwt as pyjwt
    import requests as http_requests
    from jwt.algorithms import RSAAlgorithm

    monkeypatch.setattr(pyjwt, "decode", lambda *a, **k: {"sub": "apple-sub", "email": "a@b.com"})
    monkeypatch.setattr(pyjwt, "get_unverified_header", lambda *a, **k: {"kid": "k"})
    monkeypatch.setattr(
        http_requests, "get", lambda *a, **k: MagicMock(json=lambda: {"keys": [{"kid": "k", "kty": "RSA"}]})
    )
    monkeypatch.setattr(RSAAlgorithm, "from_jwk", staticmethod(lambda *a, **k: "key"))

    users = MagicMock()
    users.get_user_by_apple_id.return_value = {"id": "u-1", "email": "a@b.com"}
    users.get_user_stats.return_value = {}
    monkeypatch.setattr(auth_routes, "user_model", users)

    return TestClient(app), auth_routes, users


def test_apple_signin_exchanges_the_code_and_stores_the_token(apple_client, monkeypatch):
    client, auth_routes, users = apple_client
    monkeypatch.setattr(auth_routes.apple_signin, "is_configured", lambda: True)
    monkeypatch.setattr(auth_routes.apple_signin, "exchange_authorization_code", lambda code: f"rt-for-{code}")

    r = client.post("/auth/apple", json={"identityToken": "tok", "authorizationCode": "code-abc"})

    assert r.status_code == 200
    users.set_apple_refresh_token.assert_called_once_with("u-1", "rt-for-code-abc")


def test_no_authorization_code_means_no_exchange(apple_client, monkeypatch):
    """Builds that predate F5 keep working; they simply store nothing."""
    client, auth_routes, users = apple_client
    monkeypatch.setattr(auth_routes.apple_signin, "is_configured", lambda: True)

    r = client.post("/auth/apple", json={"identityToken": "tok"})

    assert r.status_code == 200
    users.set_apple_refresh_token.assert_not_called()


def test_a_failed_exchange_does_not_block_sign_in(apple_client, monkeypatch):
    """The user came to talk to Eura. Losing revocation is recoverable on their
    next sign-in; losing the sign-in is not."""
    client, auth_routes, users = apple_client

    def _boom(code):
        raise signin.AppleSignInError("Apple code exchange returned 400")

    monkeypatch.setattr(auth_routes.apple_signin, "is_configured", lambda: True)
    monkeypatch.setattr(auth_routes.apple_signin, "exchange_authorization_code", _boom)

    r = client.post("/auth/apple", json={"identityToken": "tok", "authorizationCode": "code-abc"})

    assert r.status_code == 200
    users.set_apple_refresh_token.assert_not_called()


def test_unconfigured_deployment_skips_the_exchange_silently(apple_client, monkeypatch):
    client, auth_routes, users = apple_client
    monkeypatch.setattr(auth_routes.apple_signin, "is_configured", lambda: False)

    r = client.post("/auth/apple", json={"identityToken": "tok", "authorizationCode": "code-abc"})

    assert r.status_code == 200
    users.set_apple_refresh_token.assert_not_called()


def test_the_google_route_does_not_touch_apple(apple_client, monkeypatch):
    """The regression this file exists for: the exchange block was originally
    pasted into google_auth, whose request has no authorization_code at all."""
    client, auth_routes, _ = apple_client
    import inspect

    google_source = inspect.getsource(auth_routes.google_auth)
    assert "apple_signin" not in google_source
    assert "authorization_code" not in google_source

    apple_source = inspect.getsource(auth_routes.apple_auth)
    assert "apple_signin.exchange_authorization_code" in apple_source
