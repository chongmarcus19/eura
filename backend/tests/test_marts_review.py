"""Founder review tool for web marts: /marts/admin (page) + /marts/admin/api/*.

What matters here, in order:
  1. Nothing is reachable without the key, and with no key configured the API doesn't
     exist (404).
  2. Publish is all-or-nothing: no approved finds, an already-delivered mart, or a failed
     email publishes nothing; the stored hash matches the token in the link.
  3. Decisions are logged usefully: rejecting needs a reason, delivered marts are locked.
  4. Strangers' input can't reach the page as script: links are http(s) only, and the
     page ships with a self-only script CSP.

Offline: the DB and email are faked.
Run:  cd backend && pytest tests/test_marts_review.py -q
"""

from __future__ import annotations

import hashlib
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes.marts_admin as admin_route
from services.mart_intake import notify, review

KEY = "k" * 32
MART = str(uuid.uuid4())
ITEM = str(uuid.uuid4())
REF = str(uuid.uuid4())


# ---------------------------------------------------------------- fake DB


class _Cursor:
    def __init__(self, db):
        self.db = db
        self.rows: list = []

    def execute(self, sql, params=None):
        sql = " ".join(sql.split())
        self.db.log.append((sql, params))
        self.rows = list(self.db.handler(sql, params) or [])

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class _Conn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return _Cursor(self.db)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *rest):
        # Mirrors ClosetDatabase.get_connection: commit on success, rollback on error.
        self.db.outcome = "rollback" if exc_type else "commit"
        return False


class FakeDB:
    def __init__(self, handler):
        self.handler = handler
        self.log: list = []
        self.outcome = None

    def __call__(self):  # stands in for the ClosetDatabase class
        return self

    def get_connection(self):
        return _Conn(self)

    def sql(self, needle):
        return [(s, p) for s, p in self.log if needle in s]


@pytest.fixture
def fake_db(monkeypatch):
    def install(handler):
        db = FakeDB(handler)
        monkeypatch.setattr(review, "_db", db)
        return db

    return install


def _mart_row(status="in_review", lines=1):
    return {"id": MART, "status": status, "lines": [{"label": f"line {i}"} for i in range(lines)], "published_batch": 1}


# ---------------------------------------------------------------- auth + page


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("MARTS_ADMIN_KEY", KEY)
    app = FastAPI()
    app.include_router(admin_route.router)
    return TestClient(app)


def test_api_needs_the_key(client, monkeypatch):
    monkeypatch.setattr(review, "list_queue", lambda statuses: [])
    assert client.get("/marts/admin/api/queue").status_code == 401
    assert client.get("/marts/admin/api/queue", headers={"X-Admin-Key": "wrong"}).status_code == 401
    ok = client.get("/marts/admin/api/queue", headers={"X-Admin-Key": KEY})
    assert ok.status_code == 200
    assert ok.json()["data"]["reject_reasons"] == list(review.REJECT_REASONS)


@pytest.mark.parametrize("value", ["", "short-key"])
def test_api_does_not_exist_without_a_real_key(client, monkeypatch, value):
    # Unset or too short to be safe: the API is a 404 even with the "right" header.
    monkeypatch.setenv("MARTS_ADMIN_KEY", value)
    assert client.get("/marts/admin/api/queue", headers={"X-Admin-Key": value}).status_code == 404


def test_page_ships_with_self_only_script_csp(client):
    for path in ("/marts/admin", "/marts/admin/admin.js", "/marts/admin/admin.css"):
        r = client.get(path)
        assert r.status_code == 200, path
        csp = r.headers["content-security-policy"]
        assert "script-src 'self'" in csp and "unsafe-inline" not in csp
        assert r.headers["cache-control"] == "no-store"
    assert '<script src="/marts/admin/admin.js">' in client.get("/marts/admin").text


def test_page_script_never_renders_html_from_data():
    js = (admin_route._PAGE_DIR / "admin.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "outerHTML" not in js


def test_bad_ids_are_422_before_the_db(client):
    r = client.patch("/marts/admin/api/items/not-a-uuid", json={"status": "approved"}, headers={"X-Admin-Key": KEY})
    assert r.status_code == 422


def test_admin_router_registered_before_marts_router():
    main = (Path(admin_route.__file__).parent.parent / "main.py").read_text(encoding="utf-8")
    assert main.index("include_router(marts_admin_router)") < main.index("include_router(marts_router)")


# ---------------------------------------------------------------- add_item


def test_add_item_is_manual_candidate_and_starts_review(fake_db):
    def handler(sql, params):
        if sql.startswith("SELECT id, status, lines, delivered_at, published_batch FROM marts"):
            return [_mart_row("received", lines=2)]
        if sql.startswith("INSERT INTO mart_items"):
            return [{"id": ITEM, "position": 0}]

    db = fake_db(handler)
    out = review.add_item(
        MART,
        {"title": "  Linen  shirt ", "url": "https://shop.example/p/1", "price_usd": "49.5", "line_index": 1},
    )
    assert out == {"id": ITEM, "position": 0}
    ((sql, params),) = db.sql("INSERT INTO mart_items")
    assert "'manual', 'candidate'" in sql
    assert params[:5] == (MART, 1, "Linen shirt", None, 49.5)
    assert db.sql("SET status = 'in_review'")
    assert db.outcome == "commit"


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"url": "https://x.example"}, "Title"),
        ({"title": "x", "url": "javascript:alert(1)"}, "http"),
        ({"title": "x", "url": "https://x.example", "image_url": "data:image/png;base64,AA"}, "http"),
        ({"title": "x", "url": "https://x.example", "price_usd": "lots"}, "Price"),
        ({"title": "x", "url": "https://x.example", "line_index": 5}, "line"),
        ({"title": "x", "url": "https://x.example", "line_index": True}, "line"),
    ],
)
def test_add_item_rejects_bad_fields(fake_db, fields, message):
    fake_db(lambda sql, params: [_mart_row()] if "FROM marts" in sql else [])
    with pytest.raises(review.ReviewError, match=message):
        review.add_item(MART, fields)


def test_add_item_refuses_an_archived_mart(fake_db):
    db = fake_db(lambda sql, params: [_mart_row("archived")] if "FROM marts" in sql else [])
    with pytest.raises(review.Conflict):
        review.add_item(MART, {"title": "x", "url": "https://x.example"})
    assert not db.sql("INSERT INTO mart_items")


# ---------------------------------------------------------------- update_item


def _item_handler(mart_status="in_review"):
    def handler(sql, params):
        if sql.startswith("SELECT i.mart_id, i.batch_no, m.published_batch, m.status"):
            return [{"mart_id": MART, "status": mart_status, "batch_no": 1, "published_batch": 1}]
        if sql.startswith("UPDATE mart_items"):
            return [{"id": ITEM, "status": params[0], "reason_tag": params[1], "position": None}]

    return handler


def test_reject_needs_a_reason(fake_db):
    db = fake_db(_item_handler())
    with pytest.raises(review.ReviewError, match="why"):
        review.update_item(ITEM, {"status": "rejected", "reason_tag": "  "})
    assert not db.sql("UPDATE mart_items")


def test_decisions_are_stamped_and_approve_clears_the_reason(fake_db):
    db = fake_db(_item_handler())
    review.update_item(ITEM, {"status": "rejected", "reason_tag": "wrong price"})
    review.update_item(ITEM, {"status": "approved", "reason_tag": "wrong price"})
    updates = db.sql("UPDATE mart_items")
    assert all("decided_at = NOW()" in sql for sql, _ in updates)
    assert [p[:2] for _, p in updates] == [("rejected", "wrong price"), ("approved", None)]


def test_delivered_items_are_locked(fake_db):
    db = fake_db(_item_handler("delivered"))
    with pytest.raises(review.Conflict):
        review.update_item(ITEM, {"status": "rejected", "reason_tag": "duplicate"})
    assert not db.sql("UPDATE mart_items")


# ---------------------------------------------------------------- references + mart


def test_reference_cannot_move_to_another_persons_mart(fake_db):
    def handler(sql, params):
        if "FROM mart_references" in sql:
            return [{"submission_id": "sub-a"}]
        if "FROM marts" in sql:
            return [{"submission_id": "sub-b"}]

    db = fake_db(handler)
    with pytest.raises(review.ReviewError):
        review.assign_reference(REF, MART)
    assert not db.sql("UPDATE mart_references")


def test_reference_back_to_match_it_for_me(fake_db):
    db = fake_db(lambda sql, params: [{"submission_id": "sub-a"}])
    assert review.assign_reference(REF, None) == {"id": REF, "mart_id": None}
    assert db.sql("UPDATE mart_references")[0][1] == (None, REF)


@pytest.mark.parametrize("current, target", [("in_review", "delivered"), ("delivered", "in_review")])
def test_mart_status_cannot_fake_or_undo_delivery(fake_db, current, target):
    db = fake_db(lambda sql, params: [_mart_row(current)] if "FROM marts" in sql else [])
    with pytest.raises((review.ReviewError, review.Conflict)):
        review.update_mart(MART, {"status": target})
    assert not db.sql("UPDATE marts")


def test_delivered_then_archived_mart_cannot_reenter_the_queue(fake_db):
    row = dict(_mart_row("archived"), delivered_at=datetime(2026, 11, 5, tzinfo=timezone.utc))
    db = fake_db(lambda sql, params: [row] if "FROM marts" in sql else [])
    with pytest.raises(review.Conflict):
        review.update_mart(MART, {"status": "received"})
    assert not db.sql("UPDATE marts")


def test_preferences_are_shape_checked_and_kept():
    prefs = review.clean_preferences(
        [{"rule": " no  wool ", "since": "2026-11-05"}, {"rule": "olive is fine", "active": False}]
    )
    assert prefs == [
        {"rule": "no wool", "since": "2026-11-05", "active": True},
        {"rule": "olive is fine", "active": False},
    ]
    with pytest.raises(review.ReviewError):
        review.clean_preferences([{"rule": ""}])
    with pytest.raises(review.ReviewError):
        review.clean_preferences({"rule": "x"})


# ---------------------------------------------------------------- publish


def _publish_handler(status="in_review", approved=2):
    def handler(sql, params):
        if sql.startswith("SELECT id, email, name, status FROM marts"):
            return [{"id": MART, "email": "a@example.com", "name": "Italy in June", "status": status}]
        if "count(*)" in sql:
            return [{"n": approved}]

    return handler


def test_publish_stores_only_the_hash_of_the_token_in_the_link(fake_db):
    db = fake_db(_publish_handler())
    sent = []
    out = review.publish(MART, "https://eura.style/", lambda mart, link: sent.append((mart, link)) or True)

    assert out["emailed"] is True and out["approved"] == 2
    prefix = f"https://eura.style/m/?id={MART}#t="
    assert out["link"].startswith(prefix)
    token = out["link"][len(prefix) :]
    assert len(token) >= 40
    ((_, params),) = db.sql("UPDATE marts SET status = 'delivered'")
    assert params == (hashlib.sha256(token.encode()).hexdigest(), MART)
    assert token not in str(db.log)  # the raw token never reaches the DB
    assert sent[0][0]["email"] == "a@example.com" and sent[0][1] == out["link"]
    assert db.outcome == "commit"


def test_publish_without_email_still_returns_the_link(fake_db):
    fake_db(_publish_handler())
    out = review.publish(MART, "https://eura.style", None)
    assert out["emailed"] is False and "#t=" in out["link"]


def test_failed_email_publishes_nothing(fake_db):
    db = fake_db(_publish_handler())
    with pytest.raises(review.DeliveryFailed):
        review.publish(MART, "https://eura.style", lambda mart, link: False)
    # The UPDATE ran inside the transaction, which must roll back.
    assert db.outcome == "rollback"


@pytest.mark.parametrize(
    "handler, error",
    [
        (_publish_handler(approved=0), review.ReviewError),
        (_publish_handler(status="delivered"), review.Conflict),
        (_publish_handler(status="archived"), review.Conflict),
        (lambda sql, params: [], review.NotFound),
    ],
)
def test_publish_refuses(fake_db, handler, error):
    db = fake_db(handler)
    with pytest.raises(error):
        review.publish(MART, "https://eura.style", lambda mart, link: True)
    assert not db.sql("UPDATE marts")


def test_publish_route_maps_failed_email_to_502(client, monkeypatch):
    def boom(mart_id, base, send):
        assert send is notify.send_delivery
        raise review.DeliveryFailed("nope")

    monkeypatch.setattr(review, "publish", boom)
    r = client.post(f"/marts/admin/api/marts/{MART}/publish", json={}, headers={"X-Admin-Key": KEY})
    assert r.status_code == 502


def test_delivery_email_carries_the_link_and_reply_address(monkeypatch):
    import services.email_service as email_service

    sent = {}
    monkeypatch.setattr(
        email_service,
        "send_email",
        lambda to, subject, html, text, reply_to=None: (
            sent.update(to=to, html=html, text=text, reply_to=reply_to) or True
        ),
    )
    link = f"https://eura.style/m/{MART}#t=abc"
    assert notify.send_delivery({"email": "a@example.com", "name": "<b>Italy</b>", "approved": 1}, link)
    assert "<b>Italy</b>" not in sent["html"]
    assert link in sent["text"] and "Thank you so much for trying out Eura!" in sent["text"]
    for word in ("taste", "vibe", " AI"):
        assert word not in sent["text"]
    # The mart page says "reply to the email": replies reach the founders' inbox.
    assert sent["reply_to"] == "eurastyleai@gmail.com"


def test_delivery_note_matches_preview_and_is_safe_in_html(monkeypatch, client):
    import services.email_service as email_service

    sent = {}
    monkeypatch.setattr(
        email_service,
        "send_email",
        lambda to, subject, html, text, reply_to=None: sent.update(subject=subject, html=html, text=text) or True,
    )
    note = "What size & width?\n<please reply>"
    link = "https://eura.style/m/?id=123#t=secret"
    assert notify.send_delivery({"email": "a@example.com"}, link, note)
    assert note in sent["text"]
    assert "\n\n" + note + "\n\n— Eura team\neura.style" in sent["text"]
    assert (
        '<p>What size &amp; width?<br>&lt;please reply&gt;</p><p>— Eura team<br><a href="https://eura.style">eura.style</a></p>'
        in sent["html"]
    )
    assert "Anyone with your Mart link" not in sent["text"]
    response = client.post(
        "/marts/admin/api/email-preview", json={"personal_message": note}, headers={"X-Admin-Key": KEY}
    )
    assert response.status_code == 200
    preview = response.json()["data"]
    assert preview["subject"] == sent["subject"]
    assert preview["text"].replace("[Your customer's private Mart link]", link) == sent["text"]


def test_delivery_note_optional_and_preview_length_limited(client):
    subject, body, text = notify.delivery_content("https://example.com", "  \n ")
    assert subject == "Your Eura Mart is ready"
    assert "\n\n\n" not in text
    assert "Tell us what you like or want to change" in body and "opt in" in text
    assert "you’re in charge of what we look for" in text
    response = client.post(
        "/marts/admin/api/email-preview", json={"personal_message": "x" * 2001}, headers={"X-Admin-Key": KEY}
    )
    assert response.status_code == 422


def test_publish_passes_personal_note_to_delivery(client, monkeypatch):
    received = {}

    def delivery(mart, link, personal_message=None):
        received.update(mart=mart, link=link, personal_message=personal_message)
        return True

    def publish(mart_id, base, send):
        assert send({"email": "a@example.com"}, "https://example.com/m")
        return {"id": mart_id, "link": "https://example.com/m", "emailed": True, "approved": 1}

    monkeypatch.setattr(notify, "send_delivery", delivery)
    monkeypatch.setattr(review, "publish", publish)
    response = client.post(
        f"/marts/admin/api/marts/{MART}/publish", json={"personal_message": "What size?"}, headers={"X-Admin-Key": KEY}
    )
    assert response.status_code == 200
    assert received["personal_message"] == "What size?"


# ---------------------------------------------------------------- queue


def test_queue_groups_marts_items_and_refs_under_their_submission(fake_db):
    created = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)
    sub_id, other_mart = uuid.uuid4(), uuid.uuid4()

    def handler(sql, params):
        if "FROM mart_submissions" in sql:
            return [
                {
                    "id": sub_id,
                    "created_at": created,
                    "email": "a@example.com",
                    "brief": "b",
                    "sizes": None,
                    "parsed": None,
                    "hook": None,
                    "placement": "page",
                    "utm": {},
                }
            ]
        if "FROM marts" in sql:
            return [
                {
                    "id": uuid.UUID(MART),
                    "submission_id": sub_id,
                    "created_at": created,
                    "name": "A",
                    "lines": [],
                    "preferences": [],
                    "status": "in_review",
                    "delivered_at": None,
                    "last_refresh_at": None,
                    "updates_requested_at": None,
                },
                {
                    "id": other_mart,
                    "submission_id": sub_id,
                    "created_at": created,
                    "name": "B",
                    "lines": [],
                    "preferences": [],
                    "status": "delivered",
                    "delivered_at": created,
                    "last_refresh_at": None,
                    "updates_requested_at": None,
                },
            ]
        if "FROM mart_items" in sql:
            return [
                {
                    "id": uuid.UUID(ITEM),
                    "mart_id": uuid.UUID(MART),
                    "price_usd": None,
                    "decided_at": None,
                    "created_at": created,
                    "status": "candidate",
                }
            ]
        if "FROM mart_references" in sql:
            return [
                {
                    "id": uuid.UUID(REF),
                    "submission_id": sub_id,
                    "mart_id": None,
                    "kind": "photo",
                    "url": None,
                    "has_image": True,
                }
            ]

    db = fake_db(handler)
    (s,) = review.list_queue()
    assert db.sql("FROM mart_submissions")[0][1] == (["received", "in_review"], review.MAX_QUEUE)
    assert s["due_at"] == "2026-11-07T12:00:00+00:00"
    # The delivered sibling is still shown, so its references can be seen in context.
    assert [m["name"] for m in s["marts"]] == ["A", "B"]
    assert [i["id"] for i in s["marts"][0]["items"]] == [ITEM] and s["marts"][1]["items"] == []
    assert s["references"] == [{"id": REF, "mart_id": None, "kind": "photo", "url": None, "has_image": True}]


def test_queue_rejects_unknown_status():
    with pytest.raises(review.ReviewError):
        review.list_queue(("received", "nope"))


# ---------------------------------------------------------------- route wiring (what admin.js sends)


def test_route_unassigns_a_reference_with_null(client, monkeypatch):
    calls = []
    monkeypatch.setattr(review, "assign_reference", lambda ref, mart: calls.append((ref, mart)) or {"id": ref})
    h = {"X-Admin-Key": KEY}
    assert client.patch(f"/marts/admin/api/references/{REF}", json={"mart_id": None}, headers=h).status_code == 200
    assert client.patch(f"/marts/admin/api/references/{REF}", json={"mart_id": MART}, headers=h).status_code == 200
    assert calls == [(REF, None), (REF, MART)]


def test_route_publish_without_email_passes_no_sender(client, monkeypatch):
    seen = []
    monkeypatch.setattr(
        review,
        "publish",
        lambda mart, base, send: (
            seen.append((base, send)) or {"id": mart, "link": "x", "emailed": False, "approved": 1}
        ),
    )
    r = client.post(f"/marts/admin/api/marts/{MART}/publish", json={"send_email": False}, headers={"X-Admin-Key": KEY})
    assert r.status_code == 200 and seen == [("https://eura.style", None)]


def test_route_queue_status_filter(client, monkeypatch):
    real = review.list_queue
    seen = []
    monkeypatch.setattr(review, "list_queue", lambda statuses: seen.append(statuses) or [])
    h = {"X-Admin-Key": KEY}
    client.get("/marts/admin/api/queue?status=delivered, archived", headers=h)
    assert seen == [("delivered", "archived")]
    # The real list_queue rejects unknown statuses before touching the DB -> 422.
    monkeypatch.setattr(review, "list_queue", real)
    assert client.get("/marts/admin/api/queue?status=bogus", headers=h).status_code == 422


def test_route_photo_bytes_and_missing_photo(client, monkeypatch):
    monkeypatch.setattr(review, "get_photo", lambda ref: (b"\xff\xd8jpeg", "image/jpeg"))
    r = client.get(f"/marts/admin/api/references/{REF}/photo", headers={"X-Admin-Key": KEY})
    assert r.status_code == 200 and r.content == b"\xff\xd8jpeg"
    assert r.headers["content-type"] == "image/jpeg" and "no-store" in r.headers["cache-control"]

    def missing(ref):
        raise review.NotFound("No such photo.")

    monkeypatch.setattr(review, "get_photo", missing)
    assert client.get(f"/marts/admin/api/references/{REF}/photo", headers={"X-Admin-Key": KEY}).status_code == 404


# ---------------------------------------------------------------- rename + reorder


def test_rename_before_publish_only(fake_db):
    db = fake_db(lambda sql, params: [_mart_row("in_review")] if "FROM marts" in sql else [{"id": MART}])
    review.update_mart(MART, {"name": "  Italy,  June  "})
    assert db.sql("UPDATE marts SET name")[0][1] == ("Italy, June", MART)
    with pytest.raises(review.ReviewError):
        review.update_mart(MART, {"name": "   "})

    db = fake_db(lambda sql, params: [_mart_row("delivered")] if "FROM marts" in sql else [])
    with pytest.raises(review.Conflict):
        review.update_mart(MART, {"name": "New"})
    assert not db.sql("UPDATE marts")


def _order_handler(items, status="in_review"):
    def handler(sql, params):
        if "FROM marts" in sql:
            return [_mart_row(status)]
        if sql.startswith("SELECT id FROM mart_items"):
            return [{"id": i} for i in items]

    return handler


def test_reorder_writes_the_full_order_in_one_statement(fake_db):
    a, b, c = (str(uuid.uuid4()) for _ in range(3))
    db = fake_db(_order_handler([a, b, c]))
    review.reorder_items(MART, [c, a, b])
    ((sql, params),) = db.sql("UPDATE mart_items AS i SET position")
    assert params == ([c, a, b], MART) and "WITH ORDINALITY" in sql


@pytest.mark.parametrize("order", [["a", "b"], ["a", "a", "b", "c"], ["a", "b", "x"], "a,b,c"])
def test_reorder_refuses_a_list_that_is_not_the_marts_items(fake_db, order):
    db = fake_db(_order_handler(["a", "b", "c"]))
    with pytest.raises(review.ReviewError):
        review.reorder_items(MART, order)
    assert not db.sql("UPDATE mart_items")


def test_reorder_is_locked_after_delivery(fake_db):
    db = fake_db(_order_handler(["a"], status="delivered"))
    with pytest.raises(review.Conflict):
        review.reorder_items(MART, ["a"])
    assert not db.sql("UPDATE mart_items")


def test_reorder_route_takes_uuids(client, monkeypatch):
    seen = []
    monkeypatch.setattr(review, "reorder_items", lambda mart, ids: seen.append(ids) or {"id": mart})
    h = {"X-Admin-Key": KEY}
    ok = client.put(f"/marts/admin/api/marts/{MART}/order", json={"item_ids": [ITEM]}, headers=h)
    assert ok.status_code == 200 and seen == [[ITEM]]
    bad = client.put(f"/marts/admin/api/marts/{MART}/order", json={"item_ids": ["nope"]}, headers=h)
    assert bad.status_code == 422
