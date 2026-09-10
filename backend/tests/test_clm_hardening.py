"""Two things that were safe only because there was one user and one deployment.

Both are pre-TestFlight hardening on the CLM endpoint:

  * `verify_clm_auth` skipped the check entirely when CLM_API_KEY was unset. On a
    laptop that is convenience; on Railway a missing or misspelled env var left
    Eura's coaching pipeline open to anyone who found the URL, on our token bill.
  * The voice path had no rate limit at all — the only route family without one —
    while every turn on it is a full pipeline run.

Offline: no controller, no DB, no network. The rate-limit test drives the real
generator with the identity and controller seams stubbed.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import hume


def _request(auth_header: str | None = None) -> SimpleNamespace:
    headers = {"Authorization": auth_header} if auth_header else {}
    # query_params/url are read only by the [CLM-AUTH] instrumentation line.
    return SimpleNamespace(headers=headers, query_params={}, url=SimpleNamespace(path="/chat/completions"))


# --- fail closed in production --------------------------------------------


def test_a_missing_key_in_production_refuses_traffic(monkeypatch):
    """A deployment fault should read as one. Serving anyway is how an unauthenticated
    endpoint stays unnoticed until someone else finds it."""
    monkeypatch.setattr(hume, "CLM_API_KEY", "")
    monkeypatch.setenv("ENVIRONMENT", "production")

    with pytest.raises(HTTPException) as e:
        hume.verify_clm_auth(_request())
    assert e.value.status_code == 503


def test_a_missing_key_outside_production_still_skips(monkeypatch):
    """Local dev runs without a CLM key on purpose — this must not become a
    laptop-configuration chore."""
    monkeypatch.setattr(hume, "CLM_API_KEY", "")
    monkeypatch.setenv("ENVIRONMENT", "development")

    hume.verify_clm_auth(_request())  # does not raise


def test_the_environment_is_read_per_call_not_at_import(monkeypatch):
    """An import-time snapshot would freeze whichever of tests/Railway set the var
    first, and the production branch would silently never run."""
    monkeypatch.setattr(hume, "CLM_API_KEY", "")
    monkeypatch.setenv("ENVIRONMENT", "development")
    hume.verify_clm_auth(_request())

    monkeypatch.setenv("ENVIRONMENT", "PRODUCTION")  # case-insensitive too
    with pytest.raises(HTTPException):
        hume.verify_clm_auth(_request())


@pytest.mark.parametrize("header", [None, "Basic abc", "Bearer wrong-key"])
def test_a_configured_key_still_rejects_bad_auth_in_any_environment(monkeypatch, header):
    monkeypatch.setattr(hume, "CLM_API_KEY", "the-real-key")
    monkeypatch.setenv("ENVIRONMENT", "development")

    with pytest.raises(HTTPException) as e:
        hume.verify_clm_auth(_request(header))
    assert e.value.status_code == 401


def test_the_right_key_passes(monkeypatch):
    monkeypatch.setattr(hume, "CLM_API_KEY", "the-real-key")
    monkeypatch.setenv("ENVIRONMENT", "production")

    hume.verify_clm_auth(_request("Bearer the-real-key"))  # does not raise


# --- how Hume actually authenticates ---------------------------------------


def test_humes_real_shape_its_key_in_the_header_ours_in_model(monkeypatch):
    """THE regression test. Hume calls us with the OpenAI SDK, so it always sends
    `Authorization: Bearer <its own key>` AND forwards its Identifier field as the
    payload's `model` — which is where our key is. An if/elif chain read the header,
    failed against Hume's key, and never looked at `model`. That ordering bug alone
    kept Eura mute; the credential was arriving the whole time."""
    monkeypatch.setattr(hume, "CLM_API_KEY", "our-key")
    monkeypatch.setenv("ENVIRONMENT", "production")

    hume.verify_clm_auth(_request("Bearer humes-own-key"), body={"messages": [], "model": "our-key"})  # does not raise


def test_a_non_matching_header_alone_is_still_refused(monkeypatch):
    """Any-of-N widens which channel may carry the key, never which key is accepted."""
    monkeypatch.setattr(hume, "CLM_API_KEY", "our-key")
    monkeypatch.setenv("ENVIRONMENT", "production")

    with pytest.raises(HTTPException) as e:
        hume.verify_clm_auth(_request("Bearer humes-own-key"), body={"model": "also-wrong"})
    assert e.value.status_code == 401


def test_the_key_is_accepted_from_the_body_model_field(monkeypatch):
    """Hume's Identifier field is the last channel it might forward — it lands in an
    OpenAI-shaped payload as `model`. Header, querystring and path prefix are all
    ruled out by measurement (see verify_clm_auth)."""
    monkeypatch.setattr(hume, "CLM_API_KEY", "the-real-key")
    monkeypatch.setenv("ENVIRONMENT", "production")

    hume.verify_clm_auth(_request(), body={"model": "the-real-key"})  # does not raise


@pytest.mark.parametrize("bad", [{}, {"model": ""}, {"model": "wrong"}, {"model": 7}, {"model": None}])
def test_a_bad_body_model_is_refused(monkeypatch, bad):
    """Including non-string `model` — an OpenAI-shaped payload is attacker-shaped too."""
    monkeypatch.setattr(hume, "CLM_API_KEY", "the-real-key")
    monkeypatch.setenv("ENVIRONMENT", "production")

    with pytest.raises(HTTPException) as e:
        hume.verify_clm_auth(_request(), body=bad)
    assert e.value.status_code == 401


def test_a_missing_key_in_production_is_not_rescued_by_the_body(monkeypatch):
    monkeypatch.setattr(hume, "CLM_API_KEY", "")
    monkeypatch.setenv("ENVIRONMENT", "production")

    with pytest.raises(HTTPException) as e:
        hume.verify_clm_auth(_request(), body={"model": "anything"})
    assert e.value.status_code == 503


# --- the voice path has a fuse --------------------------------------------


class _Limiter:
    """Records the key it was asked about and answers however the test wants."""

    def __init__(self, limited: bool):
        self.limited = limited
        self.calls: list[tuple] = []

    def is_rate_limited(self, key, limit, window_seconds):
        """The DB-backed entry point. Calling it from the voice path is the regression
        this raises on: it blocks on PostgreSQL inside an async generator, stalling the
        event loop for every concurrent turn (a turn went 0.3s -> 1.05s when it landed)."""
        raise AssertionError("the CLM path must use the in-memory check — is_rate_limited blocks on the DB")

    def _mem_check(self, key, limit, window_seconds):
        """The voice path calls the in-memory check directly — a DB round-trip on an
        async generator stalls the event loop (tests/test_turn_record.py)."""
        self.calls.append((key, limit, window_seconds))
        return (self.limited, 0, 0)


async def _drain(gen) -> str:
    return "".join([chunk async for chunk in gen])


@pytest.fixture
def limiter(monkeypatch):
    """Swap the limiter on api.auth — hume imports it lazily at the call site."""
    import api.auth as auth

    def _install(limited: bool) -> _Limiter:
        fake = _Limiter(limited)
        monkeypatch.setattr(auth, "rate_limiter", fake)
        return fake

    return _install


@pytest.fixture(autouse=True)
def stub_identity(monkeypatch):
    # Patches the two-value resolver, which is what `generate_live_response` calls: it needs the
    # id AND how the id was reached (the revised-transcript detector may not act on a guessed
    # identity). `_resolve_turn_user_id` is still the single-value wrapper over this.
    # `voice_ticket` is passed by keyword since voice tickets (de50db8e); a stub without it raises
    # before the limiter is ever reached.
    monkeypatch.setattr(
        hume, "_resolve_turn_user_id_with_source", lambda token, sid, voice_ticket=None: ("user-under-test", "token")
    )


@pytest.mark.asyncio
async def test_a_limited_turn_never_reaches_the_controller(monkeypatch, limiter):
    """The point of the fuse is the spend, so the assertion is that the pipeline
    never ran — not merely that the wording changed."""
    fake = limiter(limited=True)
    called = []
    monkeypatch.setattr(hume, "_controllers", {})
    # The real name, checked against the module rather than guessed — a stub on a
    # function that does not exist would make this assertion pass vacuously.
    assert hasattr(hume, "_get_or_create_controller")
    monkeypatch.setattr(hume, "_get_or_create_controller", lambda *a, **k: called.append(a) or SimpleNamespace())

    out = await _drain(hume.generate_live_response([{"role": "user", "content": "how does this look?"}], "sess-1"))

    assert not called, "a rate-limited turn still built a controller"
    assert "data: [DONE]" in out, "the SSE stream must still terminate or Hume hangs"
    assert fake.calls[0][0] == "clm_turn:user-under-test", "the fuse must key on the USER"


@pytest.mark.asyncio
async def test_the_limit_is_a_fuse_not_a_quota(limiter):
    """30/min sits far above conversation — a person speaks 10-20 turns a minute.
    Tightening this into a real quota would cut off live users mid-sentence."""
    fake = limiter(limited=True)
    await _drain(hume.generate_live_response([{"role": "user", "content": "hi"}], "sess-1"))

    _key, limit, window = fake.calls[0]
    assert limit >= 30 and window <= 60


@pytest.mark.asyncio
async def test_an_empty_turn_short_circuits_before_the_limiter(limiter):
    """ "I didn't catch that" costs nothing and should not burn a turn from the
    user's budget — the early return has to stay ahead of the fuse."""
    fake = limiter(limited=False)
    await _drain(hume.generate_live_response([{"role": "user", "content": ""}], "sess-1"))
    assert not fake.calls


@pytest.mark.asyncio
async def test_utterance_content_is_not_logged_on_the_clm_door(monkeypatch, caplog):
    """H3 (audit): the per-turn `Last (role): <content[:100]>` log line at
    `chat_completions` was writing utterance excerpts to Railway and to
    backend.log — a place account deletion never touches. This test asserts the
    replacement logs SHAPE (chars + hash) and does NOT contain the raw content."""
    import logging

    from fastapi import Request

    monkeypatch.setenv("CLM_API_KEY", "")  # skip auth in tests
    monkeypatch.setattr(hume, "_is_production", lambda: False)

    async def _receive():
        import json

        body = {
            "messages": [{"role": "user", "content": "MY VERY UNIQUE SECRET NAVY BLAZER STORY"}],
            "custom_session_id": "sess-h3",
        }
        return {"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/chat/completions",
        "headers": [],
        "query_string": b"",
    }
    request = Request(scope, _receive)

    with caplog.at_level(logging.INFO, logger="api.routes.hume"):
        try:
            await hume.chat_completions(request)
        except Exception:
            pass  # downstream failure is fine — we only care about the door log

    joined = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "SECRET NAVY BLAZER" not in joined, "utterance content leaked into logs"
    # Positive assertion: the shape line is present.
    assert "chars=" in joined and "fp=" in joined, "expected chars=/fp= log line missing"
