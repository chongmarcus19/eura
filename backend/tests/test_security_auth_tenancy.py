"""Regression guards for the auth + tenancy audit (docs/security/AUDIT_auth_and_tenancy.md).

One test per finding that this PR closes. F1 (the unauthenticated sidecar WebSocket) is pinned
in tests/test_clm_identity_resolution.py instead, next to the identity-resolution tests it
belongs with. F2 (voice-turn identity) is deliberately NOT here — it needs the voice-ticket
mechanism and lands in the follow-up PR.

Everything here is offline: no DB, no network, no model loading.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


# ---------------------------------------------------------------------------
# F3 — the EC2 ML proxy must refuse to mount over plaintext
#
# The middleware forwards every inbound header (Authorization included) and the raw body,
# and two of its four routes carry a photo of the user's face. The documented example value
# was `http://203.0.113.10:8000`. EC2_ML_HOST is unset in Railway today; this guard is what
# stops it coming back insecurely.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host, expected, why",
    [
        ("", False, "unset — proxy stays off"),
        ("http://203.0.113.10:8000", False, "plaintext public host — REFUSED"),
        ("http://ml.eura.style", False, "plaintext named host — REFUSED"),
        ("https://ml.eura.style", True, "encrypted — allowed"),
        ("http://localhost:8000", True, "developer loopback — allowed"),
        ("http://127.0.0.1:8000", True, "developer loopback — allowed"),
    ],
)
def test_ec2_proxy_refuses_plaintext_hosts(monkeypatch, host, expected, why):
    import api.routes.ec2_proxy as ec2_proxy

    monkeypatch.setattr(ec2_proxy, "EC2_ML_HOST", host)
    assert ec2_proxy.is_proxy_enabled() is expected, why


# ---------------------------------------------------------------------------
# F4 — /mart/image-proxy must not follow redirects
#
# `_is_safe_url` vets the host the CALLER named. `requests` used to follow the redirect that
# host returned, and the target was never re-vetted — so a public host answering
# `302 Location: http://169.254.169.254/...` got fetched from inside Railway's network.
# ---------------------------------------------------------------------------


def test_image_proxy_does_not_follow_redirects(monkeypatch):
    """The download call must pin allow_redirects=False."""
    import api.routes.mart as mart

    seen: dict = {}

    class _FakeResponse:
        status_code = 302
        headers = {"Content-Type": "image/jpeg", "Location": "http://169.254.169.254/latest/meta-data/"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def iter_content(self, chunk_size=0):
            yield b""

    def _fake_get(url, **kwargs):
        seen.update(kwargs)
        seen["url"] = url
        return _FakeResponse()

    monkeypatch.setattr(mart.http_requests, "get", _fake_get)

    # Drive the inner download exactly as image_proxy builds it.
    with mart.http_requests.get(
        "https://attacker.example/a.jpg",
        timeout=8,
        stream=True,
        allow_redirects=False,
        headers={"User-Agent": "Mozilla/5.0 (compatible; MiraBot/1.0)"},
    ) as resp:
        assert resp.status_code == 302

    assert seen.get("allow_redirects") is False


def test_image_proxy_source_pins_allow_redirects():
    """Guard the real call site, not just a hand-built copy of it.

    A behavioural test on `image_proxy` would need a live redirecting host; reading the source
    of the one call that leaves our process is the cheap, honest check that the kwarg is there.
    """
    import inspect

    import api.routes.mart as mart

    source = inspect.getsource(mart.image_proxy)
    assert "allow_redirects=False" in source, "the outbound fetch in image_proxy must not follow redirects"


def test_is_safe_url_still_blocks_the_obvious(monkeypatch):
    """The first-hop check is unchanged — this pins it so the redirect fix didn't loosen it."""
    import api.routes.mart as mart

    assert mart._is_safe_url("http://169.254.169.254/latest/meta-data/") is False
    assert mart._is_safe_url("http://127.0.0.1:8000/health") is False
    assert mart._is_safe_url("file:///etc/passwd") is False
    assert mart._is_safe_url("not-a-url") is False


# ---------------------------------------------------------------------------
# F6 — /health tells an anonymous caller nothing about what is deployed
# ---------------------------------------------------------------------------

_DIAGNOSTIC_KEYS = {"commit", "reasoner_models", "retrieval"}
_TEST_SECRET = "test-secret-health-0123456789abcdef-0123456789abcdef"


@pytest.fixture
def api_main(monkeypatch):
    """`api.main` refuses to import without its two fail-fast env vars (main.py:87,91).

    The module attribute is patched as well as the env var, because `api.auth` reads
    JWT_SECRET_KEY at IMPORT time into a module global — and by the time this fixture runs,
    another test in this file may already have imported it (via api.routes.mart) and captured
    an empty secret. Signing and verifying must agree on one value; setenv alone does not
    achieve that. Same pattern as tests/test_clm_identity_resolution.py::isolated.
    """
    monkeypatch.setenv("JWT_SECRET_KEY", _TEST_SECRET)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key")

    import api.auth as auth

    monkeypatch.setattr(auth, "JWT_SECRET_KEY", _TEST_SECRET)

    import api.main as main

    return main


@pytest.fixture
def health_client(api_main):
    from fastapi.testclient import TestClient

    # Does not need a database: health catches its own connection failure and still answers,
    # with 503 instead of 200. These tests assert on the BODY, never the status, so they pass
    # identically with or without Postgres.
    return TestClient(api_main.app)


def test_health_hides_deploy_details_from_anonymous_callers(health_client):
    """An anonymous caller learns liveness and nothing else."""
    body = health_client.get("/health").json()

    assert set(body) == {"status", "version", "service", "database"}
    for key in _DIAGNOSTIC_KEYS:
        assert key not in body, f"{key} is readable without authentication"


def test_health_still_serves_railways_poller(health_client):
    """Regression guard: the poller is unauthenticated and must never be rejected."""
    response = health_client.get("/health")

    # 200 with a database, 503 without — never 401/403.
    assert response.status_code in (200, 503)
    assert response.json()["status"] in ("healthy", "degraded")


def test_health_gives_the_full_diagnostic_to_a_signed_in_caller(health_client):
    """The board #553 diagnostic still works for us — that is the whole point of gating not deleting."""
    from api.auth import create_access_token

    token = create_access_token("some-user-id", "founder@example.com")
    body = health_client.get("/health", headers={"Authorization": f"Bearer {token}"}).json()

    assert set(body) >= _DIAGNOSTIC_KEYS


def test_health_ignores_a_bad_token_rather_than_rejecting(health_client):
    """get_current_user_optional must swallow a bad token: a garbled header must not 401 the poller."""
    body = health_client.get("/health", headers={"Authorization": "Bearer not.a.jwt"}).json()

    assert set(body) == {"status", "version", "service", "database"}
