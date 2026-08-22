"""#625 made the app send custom_session_id up to Hume. Hume accepted it and forwards it —
in the request BODY. The CLM read only the query string, so on every real Hume turn the id
was None, `_resolve_turn_user_id` never saw the key the sidecar registers under, and the
turn fell through to the shared `test-user` fallback: no closet, no taste identity, memory
writes merged into one account. The fix #625 shipped was inert in production.

Measured on prod: the Hume request logged `query_keys=[]`, so the query read could only
ever have returned None.
"""

import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import hume

_SESSION = "2b59fcd9-61af-444a-9efe-fca8491bc1ff"
_USER = "69aa84cf-fba9-494a-94ea-58b91aa60dda"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(hume, "CLM_API_KEY", "")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setattr(hume, "CLM_MODE", "echo")
    app = FastAPI()
    app.include_router(hume.router)
    return TestClient(app)


def _post(client, body):
    return client.post("/chat/completions", json=body)


def test_the_session_id_is_read_from_the_body(client, caplog):
    """THE regression test — the Hume shape: id in the body, nothing in the query."""
    with caplog.at_level("INFO"):
        r = _post(client, {"messages": [{"role": "user", "content": "hi"}], "custom_session_id": _SESSION})
    assert r.status_code == 200
    assert f"custom_session_id={_SESSION}" in caplog.text
    assert "source=body" in caplog.text


def test_the_query_param_still_wins_when_present(client, caplog):
    """The sandbox and the local repro drive this endpoint by query param."""
    with caplog.at_level("INFO"):
        r = client.post(
            f"/chat/completions?custom_session_id={_SESSION}",
            json={"messages": [{"role": "user", "content": "hi"}], "custom_session_id": "body-one"},
        )
    assert r.status_code == 200
    assert f"custom_session_id={_SESSION}" in caplog.text
    assert "source=query" in caplog.text


def test_absent_from_both_is_still_absent(client, caplog):
    with caplog.at_level("INFO"):
        r = _post(client, {"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200
    assert "source=absent" in caplog.text


@pytest.mark.parametrize("bad", [7, None, {"a": 1}, [], "", "   "])
def test_a_non_string_or_blank_body_id_is_ignored(client, caplog, bad):
    """The payload is attacker-shaped too — a dict here must not become a session key."""
    with caplog.at_level("INFO"):
        r = _post(client, {"messages": [{"role": "user", "content": "hi"}], "custom_session_id": bad})
    assert r.status_code == 200
    assert "source=absent" in caplog.text


def test_the_body_id_actually_resolves_the_user_not_the_fallback(monkeypatch):
    """The point of the whole thing: a body-carried id must reach _resolve_turn_user_id and
    resolve the sidecar's authenticated user, instead of the shared dev fallback."""
    session = hume.sessions.get_or_create(_SESSION)
    session.user_id = _USER
    try:
        assert hume._resolve_turn_user_id(None, _SESSION) == _USER
    finally:
        hume.sessions._sessions.pop(_SESSION, None)
