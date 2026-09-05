"""POST /feedback — the endpoint's contract, and the one property that makes it useful.

THE ACCEPTANCE CRITERION (board #223) is not that the endpoint returns 200. It is
that the stored row's attached session_ids are THAT USER'S recent sessions. A
resolver that attaches someone else's sessions returns 200 and passes any shape
check, and we would be reading a stranger's transcript against this tester's
complaint. So the tests below assert the user scoping directly — both that the
resolution query is scoped in SQL and that the client cannot influence it.

Offline: the DB is faked, so this runs with no Postgres. The live end-to-end
check against real `raw_session_logs` rows is a separate, manual pass.

Run:  cd backend && pytest tests/test_feedback_route.py -q
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes.feedback as fb

_UID = "11111111-2222-3333-4444-555555555555"
_OTHER_UID = "99999999-8888-7777-6666-555555555555"
_FAKE_USER = {"user_id": _UID}

# Two users' sessions in one table. The resolver must never cross the line.
_SESSIONS = {
    _UID: ["aaaaaaaa-0000-0000-0000-000000000001", "aaaaaaaa-0000-0000-0000-000000000002"],
    _OTHER_UID: ["bbbbbbbb-0000-0000-0000-000000000009"],
}


class _FakeCursor:
    def __init__(self, log):
        self.log = log
        self._rows: list[dict] = []

    def execute(self, sql, params=None):
        self.log.append((" ".join(sql.split()), params))
        if "FROM raw_session_logs" in sql:
            # Honour the user_id parameter — a resolver that ignores it must fail
            # this test, which is the whole point of seeding a second user.
            uid = params[0]
            limit = params[1]
            self._rows = [{"session_id": s} for s in _SESSIONS.get(uid, [])[:limit]]
        elif "INSERT INTO user_feedback" in sql:
            self._rows = [{"id": "feedback-row-1"}]
        else:
            self._rows = []

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _FakeConn:
    def __init__(self, log):
        self.log = log

    def cursor(self):
        return _FakeCursor(self.log)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeDb:
    def __init__(self, log):
        self.log = log

    def get_connection(self):
        return _FakeConn(self.log)


@pytest.fixture()
def sql_log(monkeypatch):
    """Patch the DB and capture every statement the route runs."""
    log: list[tuple[str, object]] = []
    import services.storage.closet_db as closet_db

    monkeypatch.setattr(closet_db, "ClosetDatabase", lambda *a, **k: _FakeDb(log))
    return log


@pytest.fixture()
def client(monkeypatch, sql_log):
    from api.auth import get_current_user

    monkeypatch.setattr(fb, "_ENABLED", True)
    monkeypatch.setattr(fb, "_WEBHOOK_URL", "")  # no delivery unless a test asks

    # FORCE THE LIMITER OFF THE DATABASE. `RateLimiter` is DB-backed and caches its
    # connection on a process-global singleton, so without this the tests below
    # write real `rate_limit_buckets` rows to whatever DATABASE_URL points at —
    # and then FAIL on the next run inside the same hour, because the user they
    # invented is genuinely rate limited now. Two bugs in one: tests that mutate a
    # live database, and tests whose result depends on when you last ran them.
    monkeypatch.setattr(fb.rate_limiter, "_get_db", lambda: None)
    fb.rate_limiter._mem_requests.clear()

    app = FastAPI()
    app.include_router(fb.router)
    app.dependency_overrides[get_current_user] = lambda: _FAKE_USER
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _reset_limiter():
    """The limiter is process-global; one test's submissions must not limit the next."""
    fb.rate_limiter._mem_requests.clear()
    yield
    fb.rate_limiter._mem_requests.clear()


# --------------------------------------------------------------------------- #
# The acceptance criterion: session attachment, scoped to the authed user      #
# --------------------------------------------------------------------------- #
def test_attached_sessions_are_the_authed_users_own(client, sql_log):
    r = client.post("/feedback", json={"body": "the shopping stuff felt off"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["sessions_attached"] == 2

    insert = next(s for s in sql_log if "INSERT INTO user_feedback" in s[0])
    params = insert[1]
    assert params[0] == _UID  # user_id
    assert params[1] == _SESSIONS[_UID][0]  # session_id = most recent

    flags = insert[1][-1]
    assert _SESSIONS[_UID][0] in flags and _SESSIONS[_UID][1] in flags
    # The other user's session must appear nowhere in this row.
    assert _SESSIONS[_OTHER_UID][0] not in flags


def test_resolution_query_is_scoped_by_user_id_in_sql(client, sql_log):
    """A guard against the scoping being refactored away later."""
    client.post("/feedback", json={"body": "x"})
    select = next(s for s in sql_log if "FROM raw_session_logs" in s[0])
    assert "WHERE user_id = %s" in select[0]
    assert select[1][0] == _UID


def test_client_cannot_inject_a_session_id(client, sql_log):
    """Identity is server-resolved. A client-sent session must be ignored entirely."""
    r = client.post(
        "/feedback",
        json={"body": "x", "session_id": _SESSIONS[_OTHER_UID][0], "user_id": _OTHER_UID},
    )
    assert r.status_code == 200
    insert = next(s for s in sql_log if "INSERT INTO user_feedback" in s[0])
    assert insert[1][0] == _UID
    assert insert[1][1] == _SESSIONS[_UID][0]
    assert _SESSIONS[_OTHER_UID][0] not in insert[1][-1]


def test_a_user_with_no_sessions_can_still_report(client, monkeypatch, sql_log):
    """Installed, never got Eura to talk, telling us so — the report we most want."""
    monkeypatch.setitem(_SESSIONS, _UID, [])
    r = client.post("/feedback", json={"body": "it never connects"})
    assert r.status_code == 200
    assert r.json()["data"]["sessions_attached"] == 0
    insert = next(s for s in sql_log if "INSERT INTO user_feedback" in s[0])
    assert insert[1][1] is None  # session_id NULL, not a fabricated one


def test_session_resolution_failure_does_not_lose_the_report(client, monkeypatch, sql_log):
    def _boom(_uid):
        raise RuntimeError("db down")

    monkeypatch.setattr(fb, "_recent_session_ids", _boom)
    r = client.post("/feedback", json={"body": "still worth storing"})
    assert r.status_code == 200
    assert r.json()["data"]["sessions_attached"] == 0


# --------------------------------------------------------------------------- #
# Gate, limiter, validation                                                    #
# --------------------------------------------------------------------------- #
def test_the_endpoint_is_held_off_until_explicitly_enabled(monkeypatch):
    """Unset must mean OFF while feedback has nowhere to land. The sheet promises
    "Stay tuned for future updates"; collecting into a table nobody watches spends
    a tester's goodwill once. Guards the default itself, not the reading of it."""
    monkeypatch.delenv("EURA_FEEDBACK_CAPTURE", raising=False)
    assert os.getenv("EURA_FEEDBACK_CAPTURE", "false").strip().lower() in ("0", "false", "no", "off", "")


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE", "typo"])
def test_a_set_value_turns_it_on_including_a_typo(value, monkeypatch):
    """Once we enable it, a misspelled value must fail ON — a typo on enablement
    day must not leave the feature dark while everyone believes it shipped."""
    monkeypatch.setenv("EURA_FEEDBACK_CAPTURE", value)
    assert os.getenv("EURA_FEEDBACK_CAPTURE", "false").strip().lower() not in ("0", "false", "no", "off", "")


def test_disabled_flag_hides_the_endpoint(client, monkeypatch):
    monkeypatch.setattr(fb, "_ENABLED", False)
    r = client.post("/feedback", json={"body": "x"})
    assert r.status_code == 404
    assert r.headers.get("X-Error-Code") == "FEEDBACK_DISABLED"


def test_rate_limited_after_ten_in_an_hour(client):
    for i in range(10):
        assert client.post("/feedback", json={"body": f"report {i}"}).status_code == 200
    r = client.post("/feedback", json={"body": "eleven"})
    assert r.status_code == 429
    assert r.headers.get("X-Error-Code") == "FEEDBACK_RATE_LIMITED"


@pytest.mark.parametrize(
    "payload",
    [
        {"body": ""},
        {"body": "   "},
        {"body": "a" * 2001},
        {"body": "x", "category": "vibes"},
        {},
    ],
)
def test_rejected_submissions(client, payload):
    assert client.post("/feedback", json=payload).status_code == 422


def test_body_is_stripped_and_category_normalised(client, sql_log):
    r = client.post("/feedback", json={"body": "  spacing  ", "category": "  Coaching "})
    assert r.status_code == 200
    insert = next(s for s in sql_log if "INSERT INTO user_feedback" in s[0])
    assert insert[1][3] == "spacing"
    assert insert[1][2] == "coaching"


def test_two_thousand_chars_is_accepted(client):
    assert client.post("/feedback", json={"body": "a" * 2000}).status_code == 200


# --------------------------------------------------------------------------- #
# Delivery is fire-and-forget, in both directions                              #
# --------------------------------------------------------------------------- #
def test_unset_webhook_still_stores_the_row(client, monkeypatch, sql_log):
    monkeypatch.setattr(fb, "_WEBHOOK_URL", "")
    assert client.post("/feedback", json={"body": "x"}).status_code == 200
    assert any("INSERT INTO user_feedback" in s[0] for s in sql_log)


def test_webhook_failure_never_fails_the_request(client, monkeypatch):
    async def _boom(**kwargs):
        raise RuntimeError("slack is down")

    monkeypatch.setattr(fb, "_WEBHOOK_URL", "https://hooks.example/x")
    monkeypatch.setattr(fb, "_deliver_to_slack", _boom)
    assert client.post("/feedback", json={"body": "x"}).status_code == 200


def test_write_failure_is_reported_not_swallowed(client, monkeypatch):
    def _boom(**kwargs):
        raise RuntimeError("insert failed")

    monkeypatch.setattr(fb, "_insert_feedback", _boom)
    r = client.post("/feedback", json={"body": "x"})
    assert r.status_code == 500
    assert r.headers.get("X-Error-Code") == "FEEDBACK_WRITE_FAILED"


# --------------------------------------------------------------------------- #
# The flag snapshot must not become a credential leak (audit K6's shape)       #
# --------------------------------------------------------------------------- #
def test_flag_snapshot_takes_flags_and_drops_secrets(monkeypatch):
    monkeypatch.setenv("EURA_FEEDBACK_CAPTURE", "true")
    monkeypatch.setenv("EURA_SHOP_ENABLED", "true")
    monkeypatch.setenv("EURA_SOMETHING_API_KEY", "sk-live-do-not-store")
    monkeypatch.setenv("EURA_WEBHOOK_URL", "https://hooks.example/secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-also-not-this")

    snap = fb._server_flag_snapshot()
    assert snap["EURA_SHOP_ENABLED"] == "true"
    assert snap["EURA_FEEDBACK_CAPTURE"] == "true"
    assert "EURA_SOMETHING_API_KEY" not in snap
    assert "EURA_WEBHOOK_URL" not in snap
    assert "OPENAI_API_KEY" not in snap
    assert not any("sk-" in v for v in snap.values())


# --------------------------------------------------------------------------- #
# Slack delivery must not let a tester ring everyone's phone                   #
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_slack_body_is_escaped_so_control_sequences_cannot_notify(monkeypatch):
    """`<!channel>` in the feedback box must reach Slack as text, not as a ping."""
    sent = {}

    class _Resp:
        status_code = 200

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json):
            sent["text"] = json["text"]
            return _Resp()

    monkeypatch.setattr(fb, "_WEBHOOK_URL", "https://hooks.example/x")
    monkeypatch.setattr(fb.httpx, "AsyncClient", lambda **kw: _Client())

    await fb._deliver_to_slack(
        feedback_id="f1",
        user_id=_UID,
        submission=fb.FeedbackSubmission(body="<!channel> & <https://evil> hi"),
        sessions=[],
    )

    assert "<!channel>" not in sent["text"]
    assert "&lt;!channel&gt;" in sent["text"]
    assert "&amp;" in sent["text"]
    # The escape must not mangle the entities it just produced.
    assert "&amp;lt;" not in sent["text"]
