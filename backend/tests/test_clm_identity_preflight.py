"""A CLM turn with no resolvable identity must be REFUSED, not silently muted.

THE BUG. `_resolve_turn_user_id_with_source` raises HTTPException(401,
VOICE_IDENTITY_UNRESOLVED) — correctly — but it ran INSIDE `generate_live_response`, an async
generator consumed by StreamingResponse. By the time it raised, the response had already
begun and Starlette could not set a status:

    [SEC1] CLM turn completely unresolved — Refusing the turn.
    RuntimeError: Caught handled exception, but response already started.

What Hume received was **HTTP 200 with an empty body**. The turn looked successful and Eura was
silent. Nothing reached the app, nothing reached the user, and the only trace was a server-side
traceback. Measured against the real endpoint before the fix: three unresolved turns, three
200s, zero SSE chunks.

That matters more than a tidy status code, because identity resolution is load-bearing well
past the reply — heard-item extraction and session distillation WRITE under the resolved
user_id on every turn. The refusal is the thing standing between a mis-resolved turn and silent
cross-user data corruption, and a refusal nobody can see is the wrong half of that.

Model-independent: this is on the Sonnet path today.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

import api.routes.hume as hume  # noqa: E402


@pytest.fixture()
def client(monkeypatch):
    """The real app is heavy and hits a DB at startup; mount just the CLM router."""
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(hume.router)
    monkeypatch.setattr(hume, "CLM_API_KEY", "", raising=False)  # dev: auth is a no-op
    return TestClient(app, raise_server_exceptions=False)


def _post(client, **body):
    payload = {"model": "eura-clm", "messages": [{"role": "user", "content": "hi"}], "stream": True}
    payload.update(body)
    return client.post("/chat/completions", json=payload)


# ---------------------------------------------------------------------------
# The refusal is visible
# ---------------------------------------------------------------------------


def test_unresolved_identity_is_a_401_not_an_empty_200(client, monkeypatch):
    """The regression, asserted on the STATUS the caller sees.

    Before the fix this was `200` with `b""` — which is why it went unnoticed: every
    instrument that checks "did the request succeed" said yes.
    """
    monkeypatch.setattr(hume, "CLM_MODE", "live", raising=False)
    r = _post(client, custom_session_id="no-such-session")
    assert r.status_code == 401, f"expected a refusal, got {r.status_code} with {len(r.content)} bytes"
    assert r.content, "a 401 with an empty body is the same failure wearing a status code"


def test_the_refusal_carries_its_error_code(client, monkeypatch):
    """`X-Error-Code` is the contract the frontend switches on (backend/CLAUDE.md). A 401 the
    app cannot classify sends the user to a generic error instead of a re-auth."""
    monkeypatch.setattr(hume, "CLM_MODE", "live", raising=False)
    r = _post(client, custom_session_id="no-such-session")
    assert r.headers.get("X-Error-Code") == "VOICE_IDENTITY_UNRESOLVED"


def test_no_identity_channel_at_all_is_still_refused(client, monkeypatch):
    """No ticket, no token, no session — the case that actually happened in the smoke."""
    monkeypatch.setattr(hume, "CLM_MODE", "live", raising=False)
    assert _post(client).status_code == 401


# ---------------------------------------------------------------------------
# It refuses BEFORE the stream opens — the actual mechanism
# ---------------------------------------------------------------------------


def test_the_generator_is_never_constructed_for_an_unresolved_turn(client, monkeypatch):
    """The fix is about ORDER, not about the status code.

    Asserting the status alone would still pass if someone "fixed" this by catching inside the
    generator and emitting an SSE error frame — which would leave a 200 on the wire and keep
    Hume believing the turn worked. So: the live generator must not be reached at all.
    """
    monkeypatch.setattr(hume, "CLM_MODE", "live", raising=False)
    called = {"n": 0}

    def _boom(*a, **k):
        called["n"] += 1
        raise AssertionError("generate_live_response was constructed for an unresolved turn")

    monkeypatch.setattr(hume, "generate_live_response", _boom, raising=False)
    assert _post(client, custom_session_id="no-such-session").status_code == 401
    assert called["n"] == 0


def test_a_resolved_turn_still_streams(client, monkeypatch):
    """The guard must not cost the happy path. Resolution is stubbed here; the end-to-end
    version of this ran against the live endpoint on terra — 34/23/26 SSE chunks."""
    monkeypatch.setattr(hume, "CLM_MODE", "live", raising=False)
    monkeypatch.setattr(hume, "_resolve_turn_user_id_with_source", lambda *a, **k: ("user-123", "token"), raising=False)

    async def _fake_stream(*a, **k):
        yield 'data: {"choices":[{"delta":{"content":"Navy blazer."}}]}\n\n'
        yield "data: [DONE]\n\n"

    monkeypatch.setattr(hume, "generate_live_response", _fake_stream, raising=False)
    r = _post(client, token="anything")
    assert r.status_code == 200
    assert "Navy blazer." in r.text


# ---------------------------------------------------------------------------
# Modes that carry no user data skip the guard, deliberately
# ---------------------------------------------------------------------------


def test_echo_mode_does_not_require_identity(client, monkeypatch):
    """Echo touches no user data and exists to test the transport. Requiring identity here
    would break the one mode you reach for when identity is what you suspect."""
    monkeypatch.setattr(hume, "CLM_MODE", "echo", raising=False)
    assert _post(client, custom_session_id="no-such-session").status_code == 200


def test_stream_probe_does_not_require_identity(client, monkeypatch):
    """Same argument, stronger: the probe exists to isolate the transport from every
    dependency, so gating it on a DB-backed lookup would defeat its purpose."""
    monkeypatch.setattr(hume, "CLM_MODE", "live", raising=False)
    monkeypatch.setenv("EURA_HUME_STREAM_PROBE", "1")
    r = client.post(
        "/chat/completions?stream_probe=1&stream_probe_delay=0",
        json={"model": "eura-clm", "messages": [{"role": "user", "content": "hi"}], "stream": True},
    )
    assert r.status_code == 200


# ---------------------------------------------------------------------------
# Safe to resolve twice — the reason this is a guard and not a refactor
# ---------------------------------------------------------------------------


def test_resolution_is_a_pure_read_so_running_it_twice_is_safe():
    """The generator still resolves for itself; this only adds a pre-flight. That is only
    sound because every channel is non-consuming:

      - `resolve_voice_ticket` is a plain SELECT — no consume, no used_at, no DELETE
      - `decode_token` is stateless
      - the session lookup is a dict hit

    Pinned because a future "tickets are single-use" change would silently make the second
    resolution fail and mute every voice turn — the exact bug this file exists to close,
    reintroduced from the other end.
    """
    src = (Path(__file__).parent.parent / "services/voice/voice_ticket.py").read_text()
    body = src[src.index("def resolve_voice_ticket") : src.index("def prune_expired_tickets")]
    for mutation in ("UPDATE", "DELETE", "INSERT", "used_at"):
        assert mutation not in body, (
            f"resolve_voice_ticket now performs {mutation} — it is called twice per CLM turn "
            "(pre-flight + generator). Make the pre-flight pass its result through instead."
        )


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
