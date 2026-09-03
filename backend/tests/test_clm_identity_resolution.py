"""Who does a CLM turn belong to? (audit SEC-1)

The CLM endpoint resolves user_id per turn, and the answer is load-bearing far beyond
the reply: heard-item extraction and session distillation WRITE under it, so a wrong
resolution silently contaminates another user's wardrobe/taste/memory. These tests pin
the resolution order of `_resolve_turn_user_id`:

  token -> custom_session_id session match -> borrow -> dev fallback

Everything runs offline: sessions are a mocked in-memory dict, JWTs are minted against
a test secret, and no controller / DB / network is touched except in the one plumbing
test, which drives the real generator with all network seams stubbed.
"""

from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import api.auth as auth
from api.routes import hume

USER_A = "user-a-1111"
USER_B = "user-b-2222"

# Anything non-None makes Session.is_connected True; the resolution path never sends on it.
FAKE_WS = object()


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """Fresh session table + known JWT secret + no DEV_USER_ID for every test."""
    monkeypatch.setattr(hume.sessions, "_sessions", {})
    monkeypatch.setattr(auth, "JWT_SECRET_KEY", "test-secret-sec1-0123456789abcdef-0123456789abcdef")
    monkeypatch.delenv("DEV_USER_ID", raising=False)


def _connect(session_id: str, user_id: str | None, connected: bool = True) -> hume.Session:
    s = hume.Session(session_id=session_id, websocket=FAKE_WS if connected else None, user_id=user_id)
    hume.sessions._sessions[session_id] = s
    return s


def _token_for(user_id: str, expires_delta: timedelta | None = None) -> str:
    return auth.create_access_token(user_id, f"{user_id}@example.com", expires_delta=expires_delta)


# ---------------------------------------------------------------------------
# 1. Token is authoritative
# ---------------------------------------------------------------------------


def test_valid_token_wins_over_session_match():
    # The sidecar session says USER_B, but the turn carries USER_A's token. The
    # token must win — it is the only cryptographically-bound identity in sight.
    _connect("chat-1", USER_B)
    assert hume._resolve_turn_user_id(_token_for(USER_A), "chat-1") == USER_A


def test_valid_token_resolves_with_no_sessions_at_all():
    # Hume reconnect: fresh chatId, sidecar not yet re-registered, session table empty.
    # This is the routine case the token exists to make safe.
    assert hume._resolve_turn_user_id(_token_for(USER_A), "brand-new-chat-id") == USER_A


# ---------------------------------------------------------------------------
# 2. Bad tokens degrade gracefully — never fail the voice turn
# ---------------------------------------------------------------------------


def test_expired_token_falls_through_to_session_match(caplog):
    _connect("chat-1", USER_B)
    expired = _token_for(USER_A, expires_delta=timedelta(minutes=-5))
    with caplog.at_level("WARNING"):
        assert hume._resolve_turn_user_id(expired, "chat-1") == USER_B
    assert any("[SEC1]" in r.message for r in caplog.records)


def test_garbage_token_falls_through_to_session_match(caplog):
    _connect("chat-1", USER_B)
    with caplog.at_level("WARNING"):
        assert hume._resolve_turn_user_id("not.a.jwt", "chat-1") == USER_B
    assert any("[SEC1]" in r.message for r in caplog.records)


def test_token_signed_with_wrong_secret_falls_through():
    import jwt as pyjwt

    forged = pyjwt.encode({"sub": USER_A}, "attacker-secret-0123456789abcdef-0123456789abcdef", algorithm="HS256")
    _connect("chat-1", USER_B)
    assert hume._resolve_turn_user_id(forged, "chat-1") == USER_B


def test_token_without_user_claim_falls_through():
    import jwt as pyjwt

    claimless = pyjwt.encode(
        {"email": "x@example.com"}, "test-secret-sec1-0123456789abcdef-0123456789abcdef", algorithm="HS256"
    )
    _connect("chat-1", USER_B)
    assert hume._resolve_turn_user_id(claimless, "chat-1") == USER_B


def test_bad_token_never_logs_the_token_itself(caplog):
    secret_material = "eyJhbGciOiJIUzI1NiJ9.SECRET-MATERIAL.sig"
    with caplog.at_level("WARNING"):
        hume._resolve_turn_user_id(secret_material, None)
    assert not any("SECRET-MATERIAL" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# 3. No token: today's behavior for the shipping app (back-compat)
# ---------------------------------------------------------------------------


def test_no_token_session_match_resolves():
    _connect("chat-1", USER_B)
    assert hume._resolve_turn_user_id(None, "chat-1") == USER_B


def test_no_token_no_match_one_live_session_borrows(caplog):
    # The reconnect-healing path the shipping (token-less) app depends on: Hume
    # minted a fresh chatId, but exactly one user is live — attribute to them.
    _connect("old-chat", USER_B)
    with caplog.at_level("WARNING"):
        assert hume._resolve_turn_user_id(None, "fresh-chat-id") == USER_B
    assert any("[SEC1]" in r.message and "borrow" in r.message for r in caplog.records)


def test_reconnect_overlap_same_user_still_borrows():
    # A reconnect is briefly TWO live sessions for the SAME user (the old socket
    # not yet torn down, the new one registered). One distinct user = no
    # ambiguity — the healing must still fire.
    _connect("old-chat", USER_B)
    _connect("new-chat", USER_B)
    assert hume._resolve_turn_user_id(None, "fresh-chat-id") == USER_B


def test_two_distinct_users_refuses_to_borrow(caplog):
    # The SEC-1 scenario itself: two users online, an unresolved turn. The old
    # code handed the turn to whichever session iterated first — reading AND
    # writing another user's memory. It must now refuse and fall to the dev
    # fallback, loudly.
    _connect("chat-a", USER_A)
    _connect("chat-b", USER_B)
    with caplog.at_level("ERROR"):
        assert hume._resolve_turn_user_id(None, "fresh-chat-id") == "test-user"
    assert any("[SEC1]" in r.message and "refusing to borrow" in r.message for r in caplog.records)


def test_two_distinct_users_with_valid_token_resolves_fine():
    # Ambiguity only blocks the GUESS — a token cuts straight through it.
    _connect("chat-a", USER_A)
    _connect("chat-b", USER_B)
    assert hume._resolve_turn_user_id(_token_for(USER_A), "fresh-chat-id") == USER_A


def test_disconnected_sessions_are_never_borrowed():
    _connect("old-chat", USER_B, connected=False)
    assert hume._resolve_turn_user_id(None, "fresh-chat-id") == "test-user"


def test_disconnected_second_user_does_not_block_the_borrow():
    # A user who already hung up is not "live" — their lingering session entry
    # must not turn a healthy single-user borrow into a refusal.
    _connect("gone-chat", USER_A, connected=False)
    _connect("live-chat", USER_B)
    assert hume._resolve_turn_user_id(None, "fresh-chat-id") == USER_B


def test_dev_fallback_when_nothing_resolves(monkeypatch):
    monkeypatch.setenv("DEV_USER_ID", "dev-user-42")
    assert hume._resolve_turn_user_id(None, None) == "dev-user-42"


# ---------------------------------------------------------------------------
# 4. Plumbing: the token reaches the resolution from the real generator
# ---------------------------------------------------------------------------


class _StubController:
    def __init__(self, user_id: str):
        self.user_id = user_id
        self.turns: list[str] = []
        self.state = SimpleNamespace(
            session_id=f"sess-{user_id}",
            get_fresh_cv_context=lambda: None,
        )

    async def process_user_request(self, user_input, **kwargs):
        self.turns.append(user_input)
        return {"response": "Looking sharp.", "data": None}


@pytest.mark.asyncio
async def test_generate_live_response_routes_turn_by_token(monkeypatch):
    """A turn carrying USER_A's token runs USER_A's controller even when the only
    live sidecar session belongs to USER_B — end to end through the generator."""

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)
    monkeypatch.setattr(hume, "persist_in_background", lambda record: None)

    _connect("chat-b", USER_B)
    controller_a = _StubController(USER_A)
    controller_b = _StubController(USER_B)
    monkeypatch.setitem(hume._controllers, USER_A, controller_a)
    monkeypatch.setitem(hume._controllers, USER_B, controller_b)

    messages = [{"role": "user", "content": "what should I wear tonight?"}]
    chunks = [
        c async for c in hume.generate_live_response(messages, custom_session_id="chat-b", token=_token_for(USER_A))
    ]

    assert controller_a.turns == ["what should I wear tonight?"]
    assert controller_b.turns == []
    assert chunks[-1] == "data: [DONE]\n\n"


@pytest.mark.asyncio
async def test_two_users_unresolved_turn_never_runs_either_real_controller(monkeypatch):
    """The audit SEC-1 scenario end-to-end: two users live, a token-less turn whose
    custom_session_id resolves to nothing. The turn must run under the dev fallback —
    neither real user's controller sees it, neither user's memory is written."""

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(hume, "refresh_ambient_if_stale", _noop)
    monkeypatch.setattr(hume, "settle_camera_invoke", _noop)
    monkeypatch.setattr(hume, "persist_in_background", lambda record: None)

    _connect("chat-a", USER_A)
    _connect("chat-b", USER_B)
    controller_a = _StubController(USER_A)
    controller_b = _StubController(USER_B)
    controller_dev = _StubController("test-user")
    monkeypatch.setitem(hume._controllers, USER_A, controller_a)
    monkeypatch.setitem(hume._controllers, USER_B, controller_b)
    monkeypatch.setitem(hume._controllers, "test-user", controller_dev)

    messages = [{"role": "user", "content": "I never wear yellow"}]
    chunks = [c async for c in hume.generate_live_response(messages, custom_session_id="fresh-chat-id")]

    assert controller_a.turns == []
    assert controller_b.turns == []
    assert controller_dev.turns == ["I never wear yellow"]
    assert chunks[-1] == "data: [DONE]\n\n"


def test_chat_completions_extracts_token_from_query_params(monkeypatch):
    """The one line between the phone's CLM URL and the resolution: the endpoint must
    pull `token` off the query params and hand it to generate_live_response."""
    captured = {}

    def fake_generator(messages, custom_session_id, location=None, token=None, client_owns_opener=False, **kwargs):
        captured.update(
            custom_session_id=custom_session_id,
            token=token,
            client_owns_opener=client_owns_opener,
        )

        async def _gen():
            yield "data: [DONE]\n\n"

        return _gen()

    monkeypatch.setattr(hume, "generate_live_response", fake_generator)
    monkeypatch.setattr(hume, "CLM_MODE", "live")
    monkeypatch.setattr(hume, "CLM_API_KEY", "")

    tok = _token_for(USER_A)
    resp = _sidecar_client().post(
        f"/chat/completions?custom_session_id=chat-1&token={tok}&first_session=1",
        json={"messages": [{"role": "user", "content": "hey"}]},
    )

    assert resp.status_code == 200
    # first_session rides the same query string as token and lat/lon, so this is also
    # the one place the beats' "I own the opener" hint is proven to survive the trip
    # from the socket URL into the generator.
    assert captured == {"custom_session_id": "chat-1", "token": tok, "client_owns_opener": True}


# ---------------------------------------------------------------------------
# 5. Sidecar handshake: a valid token overrides a pre-stamped guess
# ---------------------------------------------------------------------------


def _sidecar_client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(hume.router)
    return TestClient(app)


def test_sidecar_token_overrides_prestamped_fallback_user(monkeypatch):
    # The race: an unresolved CLM turn arrives before this handshake and stamps
    # the chatId session with the dev fallback. The sidecar's own valid token is
    # proof of who the socket belongs to — it must reclaim the session, or every
    # later session-matched turn of this chat stays pinned to the wrong user.
    monkeypatch.setattr(hume, "_SESSION_END_GRACE_SEC", 0)
    stamped = hume.sessions.get_or_create("chat-x")
    stamped.user_id = "test-user"
    stamped.id_source = "fallback"  # a GUESS — reclaimable

    with _sidecar_client().websocket_connect(f"/ws/chat-x?token={_token_for(USER_A)}") as ws:
        assert ws.receive_json()["type"] == "agent_ready"
        assert hume.sessions.get("chat-x").user_id == USER_A


# ---------------------------------------------------------------------------
# 5b. Sidecar door: authentication is REQUIRED, and it happens before accept()
#
# These pin audit finding F1 (docs/security/AUDIT_auth_and_tenancy.md). The door used to
# accept every socket and authenticate none: a caller who knew a session_id inherited the
# identity stamped on it AND took over `session.websocket`, i.e. the victim's push channel.
# `test_sidecar_bad_token_keeps_existing_session_user` used to assert exactly that, as
# intended behaviour. It is replaced by the three refusals below.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query, case",
    [
        ("", "no token at all"),
        ("?token=not.a.jwt", "malformed token"),
        ("?token=", "empty token"),
    ],
)
def test_sidecar_refuses_unauthenticated_socket(monkeypatch, query, case):
    """An anonymous socket must not reach a session, whatever identity is on it."""
    monkeypatch.setattr(hume, "_SESSION_END_GRACE_SEC", 0)
    victim_socket = object()
    victim = hume.sessions.get_or_create("chat-y")
    victim.user_id = USER_B
    victim.id_source = "token"
    victim.websocket = victim_socket

    # Bare Exception on purpose: the handshake is rejected before accept(), so the client
    # raises rather than yielding a socket, and the exact type is a TestClient detail.
    with (
        pytest.raises(Exception),  # noqa: B017
        _sidecar_client().websocket_connect(f"/ws/chat-y{query}") as ws,
    ):
        ws.receive_json()

    live = hume.sessions.get("chat-y")
    assert live.user_id == USER_B, case
    # The victim keeps their push channel — this is the half that leaked cards and camera invokes.
    assert live.websocket is victim_socket, case


def test_sidecar_refuses_valid_token_for_a_session_another_user_proved(monkeypatch):
    """A valid JWT is not a licence to join someone else's session."""
    monkeypatch.setattr(hume, "_SESSION_END_GRACE_SEC", 0)
    victim_socket = object()
    victim = hume.sessions.get_or_create("chat-z")
    victim.user_id = USER_B
    victim.id_source = "token"  # PROVEN, not a guess
    victim.websocket = victim_socket

    with (
        pytest.raises(Exception),  # noqa: B017 — see the note in the test above
        _sidecar_client().websocket_connect(f"/ws/chat-z?token={_token_for(USER_A)}") as ws,
    ):
        ws.receive_json()

    assert hume.sessions.get("chat-z").user_id == USER_B
    assert hume.sessions.get("chat-z").websocket is victim_socket


def test_sidecar_admits_the_owner_reconnecting(monkeypatch):
    """Regression guard: the real phone reconnecting to its own session still gets in."""
    monkeypatch.setattr(hume, "_SESSION_END_GRACE_SEC", 0)
    owned = hume.sessions.get_or_create("chat-own")
    owned.user_id = USER_A
    owned.id_source = "token"

    with _sidecar_client().websocket_connect(f"/ws/chat-own?token={_token_for(USER_A)}") as ws:
        assert ws.receive_json()["type"] == "agent_ready"
        assert hume.sessions.get("chat-own").user_id == USER_A


def test_sidecar_stamps_id_source_token_on_connect(monkeypatch):
    """A socket that authenticated marks the session PROVEN, so nothing may reclaim it after."""
    monkeypatch.setattr(hume, "_SESSION_END_GRACE_SEC", 0)

    with _sidecar_client().websocket_connect(f"/ws/chat-fresh?token={_token_for(USER_A)}") as ws:
        assert ws.receive_json()["type"] == "agent_ready"
        live = hume.sessions.get("chat-fresh")
        assert live.user_id == USER_A
        assert live.id_source == "token"
        assert live.id_source in hume.AUTHORITATIVE_ID_SOURCES
