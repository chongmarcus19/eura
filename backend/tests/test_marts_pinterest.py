"""Anonymous "Connect Pinterest" for eura.style/make (services/mart_intake/pinterest_link.py).

What matters here, in order:
  1. Read-only: the consent asks for no write scope, and only sha256(state) is stored.
  2. The token is encrypted at rest and only usable while the link is connected + unexpired.
  3. Every outcome of the consent screen lands somewhere sane: connected / denied / failed,
     and a reload of the callback doesn't redo the exchange.
  4. After submit, the chosen boards' pins land on their references and the link is deleted.
  5. Picked boards count toward the 5-board limit and are validated.

Offline: Pinterest and the DB are faked in memory.
Run:  cd backend && pytest tests/test_marts_pinterest.py -q
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes.marts as marts_route
from services.mart_intake import pinterest_link, store

ACCESS_TOKEN = "pina_SECRET_ACCESS_TOKEN_value"


class LinkDB:
    """Just enough of mart_pinterest_links + mart_references for this module's SQL."""

    def __init__(self):
        self.links: dict[str, dict] = {}
        self.ref_meta: dict[str, dict] = {}
        self.now = datetime.now(timezone.utc)

    def __call__(self):
        return self

    @contextmanager
    def get_connection(self):
        yield self

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        sql = " ".join(sql.split())
        self.rows = []
        if sql.startswith("DELETE FROM mart_pinterest_links WHERE expires_at"):
            self.links = {k: v for k, v in self.links.items() if v["expires_at"] > self.now}
        elif sql.startswith("INSERT INTO mart_pinterest_links"):
            h, exp, mode, ret = params
            self.links[h] = {
                "expires_at": exp,
                "mode": mode,
                "return_to": ret,
                "status": "pending",
                "access_token_enc": None,
            }
        elif sql.startswith("SELECT mode, return_to, status"):
            row = self._live(params[0])
            self.rows = [row] if row else []
        elif sql.startswith("UPDATE mart_pinterest_links SET status"):
            outcome, enc, h = params
            if h in self.links and self.links[h]["status"] == "pending":
                self.links[h].update(status=outcome, access_token_enc=enc)
        elif sql.startswith("SELECT status FROM mart_pinterest_links"):
            row = self._live(params[0])
            self.rows = [row] if row else []
        elif sql.startswith("SELECT access_token_enc"):
            row = self._live(params[0])
            self.rows = [row] if row and row["status"] == "connected" else []
        elif sql.startswith("DELETE FROM mart_pinterest_links WHERE state_hash"):
            self.links.pop(params[0], None)
        elif sql.startswith("UPDATE mart_references SET meta"):
            extra, ref_id = params
            self.ref_meta[ref_id] = {**self.ref_meta.get(ref_id, {}), **extra.adapted}
        else:
            raise AssertionError(sql)

    def _live(self, h):
        row = self.links.get(h)
        return row if row and row["expires_at"] > self.now else None

    def fetchone(self):
        return self.rows[0] if self.rows else None


class FakeOAuth:
    fail = False

    def __init__(self):
        self.redirect_uri = pinterest_link.redirect_uri()

    def get_authorization_url(self, scopes=None, state=None):
        q = {
            "client_id": "app123",
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": ",".join(scopes),
            "state": state,
        }
        return "https://www.pinterest.com/oauth/?" + "&".join(f"{k}={v}" for k, v in q.items()), state

    async def exchange_code_direct(self, code):
        if FakeOAuth.fail:
            raise RuntimeError("Token exchange failed: invalid_grant")
        return {"access_token": ACCESS_TOKEN}


class FakeClient:
    seen_tokens: list = []
    broken_boards: set = set()

    def __init__(self, token):
        FakeClient.seen_tokens.append(token)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get_user_account(self):
        return {"username": "shopper.one"}

    async def get_boards(self, page_size=25):
        return [
            {
                "id": "111",
                "name": "Fall fits",
                "pin_count": 40,
                "privacy": "PUBLIC",
                "media": {"image_cover_url": "https://i.pinimg.com/cover.jpg"},
            },
            {
                "id": "222",
                "name": "Rings",
                "pin_count": 3,
                "privacy": "SECRET",
                "media": {"pin_thumbnail_urls": ["http://insecure.example/x.jpg"]},
            },
        ]

    async def get_board_pins_list(self, board_id, limit=None):
        if board_id in FakeClient.broken_boards:
            raise RuntimeError("boom")
        return [
            {"id": f"{board_id}-{i}", "media": {"images": {"600x": {"url": f"https://i.pinimg.com/{i}.jpg"}}}}
            for i in range(3)
        ]

    @staticmethod
    def extract_image_url(pin, size="1200x"):
        return pin["media"]["images"]["600x"]["url"]


@pytest.fixture
def link(monkeypatch):
    db = LinkDB()
    monkeypatch.setattr(pinterest_link, "_db", db)
    monkeypatch.setattr(pinterest_link, "_oauth", FakeOAuth)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret")
    monkeypatch.delenv("MARTS_TOKEN_KEY", raising=False)
    monkeypatch.delenv("MARTS_PINTEREST_SECRET_BOARDS", raising=False)
    import services.pinterest.client as client_mod

    monkeypatch.setattr(client_mod, "PinterestClient", FakeClient)
    FakeOAuth.fail = False
    FakeClient.seen_tokens = []
    FakeClient.broken_boards = set()
    return db


def _connect(db, mode="popup", return_to="page"):
    data = pinterest_link.start(mode, return_to)
    out = asyncio.run(pinterest_link.complete(data["state"], "the-code", None))
    return data, out


# ---------------------------------------------------------------- 1. read-only, hashed state


def test_start_asks_read_only_and_stores_only_the_state_hash(link):
    data = pinterest_link.start("popup", "page")
    q = parse_qs(urlparse(data["authorize_url"]).query)
    scopes = q["scope"][0].split(",")
    assert "boards:read" in scopes and "pins:read" in scopes
    assert not [s for s in scopes if s.endswith(":write")]
    assert q["redirect_uri"] == ["https://api.eura.style/marts/pinterest/callback"]
    assert q["state"] == [data["state"]]
    assert list(link.links) == [hashlib.sha256(data["state"].encode()).hexdigest()]
    assert data["state"] not in json.dumps(link.links, default=str)


def test_secret_board_scopes_only_when_switched_on(link, monkeypatch):
    assert "boards:read_secret" not in pinterest_link.scopes()
    monkeypatch.setenv("MARTS_PINTEREST_SECRET_BOARDS", "1")
    assert "boards:read_secret" in pinterest_link.scopes()


def test_start_rejects_unknown_mode(link):
    with pytest.raises(ValueError):
        pinterest_link.start("iframe", "page")


# ---------------------------------------------------------------- 2. token at rest


def test_connected_token_is_encrypted_and_usable(link):
    data, out = _connect(link)
    assert out == {"status": "connected", "mode": "popup", "return_to": "page"}
    (row,) = link.links.values()
    assert row["access_token_enc"] and ACCESS_TOKEN not in row["access_token_enc"]
    assert pinterest_link._token(data["state"]) == ACCESS_TOKEN


def test_expired_link_is_gone(link):
    data, _ = _connect(link)
    link.now = datetime.now(timezone.utc) + timedelta(hours=25)
    with pytest.raises(pinterest_link.LinkNotFound):
        pinterest_link.status(data["state"])
    with pytest.raises(pinterest_link.LinkNotFound):
        pinterest_link._token(data["state"])


# ---------------------------------------------------------------- 3. consent outcomes


def test_denied_failed_and_reload(link):
    a = pinterest_link.start("popup", "page")
    assert asyncio.run(pinterest_link.complete(a["state"], None, "access_denied"))["status"] == "denied"
    b = pinterest_link.start("popup", "page")
    FakeOAuth.fail = True
    assert asyncio.run(pinterest_link.complete(b["state"], "code", None))["status"] == "failed"
    FakeOAuth.fail = False
    # A reload of the callback page reports the recorded outcome; no second exchange.
    assert asyncio.run(pinterest_link.complete(b["state"], "code", None))["status"] == "failed"
    with pytest.raises(pinterest_link.LinkNotFound):
        pinterest_link._token(a["state"])
    with pytest.raises(pinterest_link.LinkNotFound):
        asyncio.run(pinterest_link.complete("never-issued-state-xyz", "code", None))


def test_boards_list_shape_and_https_covers_only(link):
    data, _ = _connect(link)
    out = asyncio.run(pinterest_link.list_boards(data["state"]))
    assert out["username"] == "shopper.one"
    assert out["boards"][0] == {
        "id": "111",
        "name": "Fall fits",
        "pin_count": 40,
        "privacy": "PUBLIC",
        "cover": "https://i.pinimg.com/cover.jpg",
    }
    assert out["boards"][1]["cover"] is None  # http thumbnail dropped
    assert FakeClient.seen_tokens == [ACCESS_TOKEN]


# ---------------------------------------------------------------- 4. after submit


def test_attach_pins_then_delete_link(link):
    data, _ = _connect(link)
    FakeClient.broken_boards = {"222"}
    asyncio.run(pinterest_link.attach_board_pins(data["state"], [("ref-a", "111"), ("ref-b", "222")]))
    assert [p["image_url"] for p in link.ref_meta["ref-a"]["pins"]] == [
        f"https://i.pinimg.com/{i}.jpg" for i in range(3)
    ]
    assert link.ref_meta["ref-b"] == {"pins": [], "error": "Couldn't read this board's pins."}
    assert link.links == {}  # our only copy of the token is gone


def test_attach_with_expired_link_notes_it(link):
    asyncio.run(pinterest_link.attach_board_pins("never-connected-state", [("ref-a", "111")]))
    assert link.ref_meta["ref-a"]["error"] == "The Pinterest link had expired."


# ---------------------------------------------------------------- 5. intake


def _pieces(*labels):
    return json.dumps([{"label": label, "group": i} for i, label in enumerate(labels)])


def _pick(n, **extra):
    return json.dumps(
        {
            "state": "s" * 43,
            "username": "shopper.one",
            "boards": [{"id": str(100 + i), "name": f"Board {i}", "piece": None} for i in range(n)],
            **extra,
        }
    )


def test_picked_boards_count_toward_five(link):
    two_pasted = json.dumps([{"url": "https://pin.it/abc"}, {"url": "https://pin.it/def"}])
    sub = store.build_submission(
        email="a@b.co", brief="", pieces=_pieces("Knitwear"), boards=two_pasted, pinterest=_pick(3)
    )
    assert sub.pinterest_state == "s" * 43 and [b[0] for b in sub.picked_boards] == ["100", "101", "102"]
    with pytest.raises(store.IntakeError):
        store.build_submission(
            email="a@b.co", brief="", pieces=_pieces("Knitwear"), boards=two_pasted, pinterest=_pick(4)
        )


def test_picked_boards_validated_and_deduped(link):
    sub = store.build_submission(
        email="a@b.co",
        brief="",
        pieces=_pieces("Knitwear"),
        pinterest=json.dumps(
            {"state": "s" * 43, "username": "bad name!", "boards": [{"id": "1", "name": "A"}, {"id": "1", "name": "A"}]}
        ),
    )
    assert sub.picked_boards == [("1", "A", None, None)]
    with pytest.raises(store.IntakeError):
        store.build_submission(
            email="a@b.co",
            brief="",
            pieces=_pieces("Knitwear"),
            pinterest=json.dumps({"state": "s" * 43, "boards": [{"id": "../etc"}]}),
        )
    # No state = the picks are ignored rather than trusted.
    assert (
        store.build_submission(
            email="a@b.co", brief="", pieces=_pieces("Knitwear"), pinterest=json.dumps({"boards": [{"id": "1"}]})
        ).picked_boards
        == []
    )


# ---------------------------------------------------------------- routes


@pytest.fixture
def client(link, monkeypatch):
    app = FastAPI()
    app.include_router(marts_route.router)
    monkeypatch.setattr(marts_route.rate_limiter, "is_rate_limited", lambda k, n, w: (False, 0, 0))
    return TestClient(app)


def test_callback_page_script_matches_its_csp_hash(client, link):
    data = pinterest_link.start("popup", "page")
    r = client.get("/marts/pinterest/callback", params={"state": data["state"], "code": "c"})
    assert r.status_code == 200 and 'data-status="connected"' in r.text
    script = re.search(r"<script>(.*?)</script>", r.text, re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"'sha256-{digest}'" in r.headers["content-security-policy"]
    assert "https://eura.style" in script  # postMessage only to our site


def test_callback_redirect_mode_returns_to_the_form(client, link):
    page = pinterest_link.start("redirect", "page")
    r = client.get(
        "/marts/pinterest/callback", params={"state": page["state"], "error": "access_denied"}, follow_redirects=False
    )
    assert r.status_code == 303 and r.headers["location"] == "https://eura.style/make/?pinterest=denied"
    popup = pinterest_link.start("redirect", "popup")
    r = client.get("/marts/pinterest/callback", params={"state": popup["state"], "code": "c"}, follow_redirects=False)
    assert r.headers["location"] == "https://eura.style/?pinterest=connected#make"


def test_status_and_boards_routes_use_the_header(client, link):
    data, _ = _connect(link)
    r = client.get("/marts/pinterest/status", headers={"X-Pinterest-State": data["state"]})
    assert r.json()["data"] == {"status": "connected"} and r.headers["cache-control"] == "no-store"
    assert client.get("/marts/pinterest/status").status_code == 404
    r = client.get("/marts/pinterest/boards", headers={"X-Pinterest-State": data["state"]})
    assert [b["id"] for b in r.json()["data"]["boards"]] == ["111", "222"]
    assert ACCESS_TOKEN not in r.text
