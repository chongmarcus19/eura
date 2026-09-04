"""Hume access-token minting and caching — audit S5.

The phone used to open the EVI socket with the raw account key, inlined into the
JS bundle by EXPO_PUBLIC_*. These tests pin the replacement: mint server-side,
cache aggressively (voice-connect latency is the most sensitive path we have),
never leak credential material into an error, and refresh on demand.
"""

from __future__ import annotations

import base64
import sys
import time
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.hume import access_token as at


class _Response:
    def __init__(self, status_code=200, payload=None, text_body=None):
        self.status_code = status_code
        self._payload = payload
        self._text_body = text_body

    def json(self):
        if self._text_body is not None:
            raise ValueError("not json")
        return self._payload


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch):
    at.reset_cache()
    monkeypatch.setattr(at, "HUME_API_KEY", "test-api-key")
    monkeypatch.setenv("HUME_SECRET_KEY", "test-secret-key")
    yield
    at.reset_cache()


def _capture(monkeypatch, response, calls=None):
    recorded = calls if calls is not None else []

    def _post(url, headers=None, data=None, timeout=None):
        recorded.append({"url": url, "headers": headers, "data": data, "timeout": timeout})
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(at.requests, "post", _post)
    return recorded


def test_mints_with_basic_auth_and_client_credentials(monkeypatch):
    calls = _capture(monkeypatch, _Response(payload={"access_token": "tok-1", "expires_in": 1800}))

    token, expires_in = at.get_access_token()

    assert token == "tok-1"
    assert 1790 <= expires_in <= 1800
    assert len(calls) == 1
    assert calls[0]["url"] == "https://api.hume.ai/oauth2-cc/token"
    assert calls[0]["data"] == {"grant_type": "client_credentials"}

    expected = base64.b64encode(b"test-api-key:test-secret-key").decode()
    assert calls[0]["headers"]["Authorization"] == f"Basic {expected}"


def test_second_caller_reuses_the_cached_token(monkeypatch):
    """Minting per connect would put a Hume round-trip in front of every socket."""
    calls = _capture(monkeypatch, _Response(payload={"access_token": "tok-1", "expires_in": 1800}))

    first, _ = at.get_access_token()
    second, _ = at.get_access_token()

    assert first == second == "tok-1"
    assert len(calls) == 1, "cached token should not re-hit Hume"


def test_refreshes_inside_the_expiry_margin(monkeypatch):
    """A token that dies mid-handshake is worse than one minted slightly early."""
    calls = _capture(monkeypatch, _Response(payload={"access_token": "tok-1", "expires_in": 1800}))
    at.get_access_token()

    # Wind the cached expiry to just inside the refresh margin.
    at._cached_expires_at = time.time() + at.REFRESH_MARGIN_SECONDS - 1
    _capture(monkeypatch, _Response(payload={"access_token": "tok-2", "expires_in": 1800}), calls)

    token, _ = at.get_access_token()

    assert token == "tok-2"
    assert len(calls) == 2


def test_force_refresh_bypasses_a_live_cache(monkeypatch):
    """What the client sends after Hume rejects a socket — the one case where our
    cached expiry is provably wrong."""
    calls = _capture(monkeypatch, _Response(payload={"access_token": "tok-1", "expires_in": 1800}))
    at.get_access_token()
    _capture(monkeypatch, _Response(payload={"access_token": "tok-2", "expires_in": 1800}), calls)

    token, _ = at.get_access_token(force_refresh=True)

    assert token == "tok-2"
    assert len(calls) == 2


def test_missing_credentials_name_what_is_missing(monkeypatch):
    monkeypatch.setattr(at, "HUME_API_KEY", "")
    monkeypatch.delenv("HUME_SECRET_KEY", raising=False)

    with pytest.raises(at.HumeTokenError) as exc:
        at.get_access_token()

    assert "HUME_API_KEY" in str(exc.value)
    assert "HUME_SECRET_KEY" in str(exc.value)


def test_error_never_carries_credential_material(monkeypatch):
    """These errors get logged. A 401 body from Hume is not worth the risk."""
    _capture(monkeypatch, _Response(status_code=401, payload={"detail": "test-secret-key is invalid"}))

    with pytest.raises(at.HumeTokenError) as exc:
        at.get_access_token()

    message = str(exc.value)
    assert "401" in message
    assert "test-secret-key" not in message
    assert "test-api-key" not in message


def test_network_failure_is_wrapped(monkeypatch):
    _capture(monkeypatch, requests.ConnectionError("dns is having a day"))

    with pytest.raises(at.HumeTokenError, match="token request failed"):
        at.get_access_token()


def test_missing_access_token_in_payload_is_an_error(monkeypatch):
    _capture(monkeypatch, _Response(payload={"token_type": "Bearer"}))

    with pytest.raises(at.HumeTokenError, match="no access_token"):
        at.get_access_token()


def test_absent_expires_in_falls_back_to_the_documented_ttl(monkeypatch):
    _capture(monkeypatch, _Response(payload={"access_token": "tok-1"}))

    _, expires_in = at.get_access_token()

    assert expires_in > at.REFRESH_MARGIN_SECONDS
    assert abs(expires_in - at.DEFAULT_TTL_SECONDS) <= 2


def test_a_failed_mint_does_not_poison_the_cache(monkeypatch):
    calls = _capture(monkeypatch, _Response(status_code=500, payload={}))
    with pytest.raises(at.HumeTokenError):
        at.get_access_token()

    _capture(monkeypatch, _Response(payload={"access_token": "tok-ok", "expires_in": 1800}), calls)
    token, _ = at.get_access_token()

    assert token == "tok-ok"


# --- the HTTP surface -------------------------------------------------------


def _reset_rate_limiter():
    """The limiter is a module-level singleton with in-process state — audit K5.

    Without this, the first test to exhaust a bucket poisons every later one, and the
    order-dependence would show up as a flake rather than a failure.
    """
    from api.auth import rate_limiter

    rate_limiter._mem_requests.clear()


def _call_route(monkeypatch, result, force_refresh=False, user_id="u-1"):
    import asyncio

    from api.routes import voice as voice_route

    seen = {}

    def _get(force_refresh=False):
        seen["force_refresh"] = force_refresh
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(voice_route, "get_access_token", _get)
    # mint_voice_ticket writes to the voice_tickets table. Stubbing it keeps this
    # file's route tests independent of a live Postgres — they were failing on
    # `connection refused` outside CI, which is why the K5 limit below had no
    # runnable coverage until this helper stopped reaching for the database.
    monkeypatch.setattr(voice_route, "mint_voice_ticket", lambda uid: ("ticket-for-" + uid, 1800))
    coro = voice_route.hume_token(force_refresh=force_refresh, current_user={"user_id": user_id})
    return asyncio.run(coro), seen


def test_route_returns_the_standard_envelope(monkeypatch):
    response, _ = _call_route(monkeypatch, ("tok-1", 1800))

    # The voice ticket joined this payload when F2's fix landed; the assertion was
    # still the pre-ticket strict-equality one and had been failing on a live DB
    # before it ever got to compare. Assert the envelope contract and the token
    # fields, not the exact key set — a new field here is additive by design.
    assert response["success"] is True
    assert response["error"] is None
    assert response["data"]["access_token"] == "tok-1"
    assert response["data"]["expires_in"] == 1800
    assert response["data"]["voice_ticket"] == "ticket-for-u-1"


def test_route_passes_force_refresh_through(monkeypatch):
    _, seen = _call_route(monkeypatch, ("tok-2", 1800), force_refresh=True)

    assert seen["force_refresh"] is True


def test_route_turns_a_mint_failure_into_503_with_an_error_code(monkeypatch):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        _call_route(monkeypatch, at.HumeTokenError("Hume token endpoint returned 401"))

    assert exc.value.status_code == 503
    assert exc.value.headers["X-Error-Code"] == "HUME_TOKEN_UNAVAILABLE"
    assert "401" not in exc.value.detail, "upstream detail must not leak to the client"


# --- audit K5: the rate limit on the token door ----------------------------
#
# READ WHAT THIS DOES NOT DO. The token handed out here is ACCOUNT-scoped and the
# same cached value for every caller, so this limit does NOT stop an authenticated
# user from obtaining a credential that runs sessions on our Hume account — one call
# is enough. It caps the two things that are genuinely per-call: force_refresh, which
# triggers a real OAuth2 mint against Hume, and scripted hammering of the cached path.


def test_the_cached_path_is_capped(monkeypatch):
    _reset_rate_limiter()
    from fastapi import HTTPException

    for _ in range(20):
        _call_route(monkeypatch, ("tok", 1800), user_id="u-cap")

    with pytest.raises(HTTPException) as exc:
        _call_route(monkeypatch, ("tok", 1800), user_id="u-cap")

    assert exc.value.status_code == 429
    assert exc.value.headers["X-Error-Code"] == "VOICE_TOKEN_RATE_LIMITED"


def test_force_refresh_is_capped_tighter_because_it_costs_a_real_mint(monkeypatch):
    _reset_rate_limiter()
    from fastapi import HTTPException

    for _ in range(5):
        _call_route(monkeypatch, ("tok", 1800), force_refresh=True, user_id="u-refresh")

    with pytest.raises(HTTPException) as exc:
        _call_route(monkeypatch, ("tok", 1800), force_refresh=True, user_id="u-refresh")

    assert exc.value.status_code == 429


def test_the_two_buckets_do_not_share_a_budget(monkeypatch):
    """Exhausting force_refresh must not lock a user out of the cheap cached path."""
    _reset_rate_limiter()

    for _ in range(5):
        _call_route(monkeypatch, ("tok", 1800), force_refresh=True, user_id="u-split")

    response, _ = _call_route(monkeypatch, ("tok", 1800), user_id="u-split")
    assert response["success"] is True


def test_one_user_hitting_the_limit_does_not_limit_another(monkeypatch):
    """The bucket is keyed by user_id — this is the whole point of a per-user limit."""
    _reset_rate_limiter()

    for _ in range(20):
        _call_route(monkeypatch, ("tok", 1800), user_id="u-noisy")

    response, _ = _call_route(monkeypatch, ("tok", 1800), user_id="u-quiet")
    assert response["success"] is True
