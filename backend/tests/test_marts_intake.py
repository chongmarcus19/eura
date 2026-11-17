"""Web mart intake (eura.style/make): POST /marts/parse and POST /marts.

What matters here, in order:
  1. A brief is never lost to a photo problem (upload failure still saves the submission).
  2. Lines become marts exactly as the person grouped them, and references attach to the
     mart holding their line — or to nothing ("match it for me"), never to every mart.
  3. Nothing from the browser is trusted: caps, Pinterest-only boards, model output
     forced into shape before the page sees it.
  4. The public endpoints are rate limited, and /parse degrades (503) instead of failing
     the form.

Offline: DB, S3, email and the model call are all faked.
Run:  cd backend && pytest tests/test_marts_intake.py -q
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import api.routes.marts as marts_route
from services.mart_intake import parse, store

# ---------------------------------------------------------------- parse.sanitize


def test_sanitize_rejects_misaligned_line_count():
    # Questions attached to the wrong line are worse than no questions.
    assert parse.sanitize({"lines": [{"kind": "trip"}]}, 2) is None
    assert parse.sanitize({"nope": []}, 1) is None
    assert parse.sanitize("not a dict", 1) is None


def test_sanitize_forces_shape():
    data = {
        "lines": [
            {
                "kind": "spaceship",
                "facts": {"destination": "  Milan  ", "invented": "x", "dates": 5},
                "question": "When is it?",
                "placeholder": "e.g. mid-June",
            },
            {"kind": "gym", "facts": "junk", "question": "", "placeholder": "e.g. lifting"},
        ],
        "groups": [
            {"lines": [0, 1, 7, -1, "a"], "confidence": 3},
            {"lines": [1], "confidence": 0.9},
            {"lines": [0, 1], "confidence": "bad"},
        ],
    }
    out = parse.sanitize(data, 2)
    assert out["lines"][0] == {
        "kind": "general",
        "facts": {"destination": "Milan"},
        "question": {"text": "When is it?", "placeholder": "e.g. mid-June"},
    }
    assert out["lines"][1] == {"kind": "gym", "facts": {}, "question": None}
    # Out-of-range indexes dropped, confidence clamped, singletons dropped, and a line
    # claimed by an earlier group is not reused.
    assert out["groups"] == [{"lines": [0, 1], "confidence": 1.0}]


def test_parse_lines_caches_and_never_raises(monkeypatch):
    calls = []

    async def fake_call(lines):
        calls.append(lines)
        return {"lines": [{"kind": "trip", "facts": {}, "question": None}] * len(lines), "groups": []}

    parse._cache.clear()
    monkeypatch.setattr(parse, "_call_model", fake_call)
    first = asyncio.run(parse.parse_lines(["Italy in June"]))
    second = asyncio.run(parse.parse_lines(["Italy in June"]))
    assert first == second and len(calls) == 1

    async def boom(lines):
        raise RuntimeError("network down")

    monkeypatch.setattr(parse, "_call_model", boom)
    assert asyncio.run(parse.parse_lines(["Something new"])) is None

    async def garbage(lines):
        return {"lines": []}

    monkeypatch.setattr(parse, "_call_model", garbage)
    assert asyncio.run(parse.parse_lines(["Another new one"])) is None
    parse._cache.clear()


# ---------------------------------------------------------------- store.build_submission


def _pieces(*rows):
    return json.dumps([dict(r) for r in rows])


def _build(**overrides):
    fields = {
        "email": "Shopper@Example.com",
        "brief": "Italy in June\nRunning shoes",
        "pieces": _pieces(
            {"label": "Italy in June", "group": 0, "max_price_usd": 100, "question": "Q?", "answer": "Rome"},
            {"label": "Running shoes", "group": 1, "max_price_usd": None},
        ),
    }
    fields.update(overrides)
    return store.build_submission(**fields)


def test_build_submission_happy_path():
    sub = _build(
        boards=json.dumps(
            [{"url": "pinterest.com/me/italy", "piece": 0}, {"url": "https://pin.it/abc", "piece": None}]
        ),
        references_for=json.dumps([1, None]),
        photo_count=2,
        hook="italy",
        placement="popup",
        utm=json.dumps({"utm_source": "meta", "evil": "x", "utm_campaign": 5}),
        sizes="  M  tops ",
    )
    assert sub.email == "shopper@example.com"
    assert [line.max_price_usd for line in sub.lines] == [100, None]
    assert sub.lines[0].answer == "Rome"
    assert sub.boards == [("https://pinterest.com/me/italy", 0), ("https://pin.it/abc", None)]
    assert sub.photo_for == [1, None]
    assert sub.utm == {"utm_source": "meta"}
    assert (sub.hook, sub.placement, sub.sizes) == ("italy", "popup", "M tops")
    assert sub.mart_groups() == [[0], [1]]


def test_combined_lines_make_one_mart_in_written_order():
    sub = _build(
        pieces=_pieces(
            {"label": "A trip", "group": 2},
            {"label": "Gym clothes", "group": 1},
            {"label": "Italy in June", "group": 2},
        )
    )
    assert sub.mart_groups() == [[0, 2], [1]]


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"pieces": "[]"}, "between 1 and"),
        ({"pieces": "not json"}, "isn't valid"),
        ({"pieces": _pieces(*[{"label": f"line {i}"} for i in range(7)])}, "between 1 and"),
        ({"pieces": _pieces({"label": "x" * 301})}, "too long"),
        ({"pieces": _pieces({"label": " "})}, "few words"),
        ({"pieces": _pieces({"label": "Shoes", "max_price_usd": 0})}, "between $1"),
        ({"pieces": _pieces({"label": "Shoes", "max_price_usd": 12.5})}, "whole number"),
        ({"pieces": _pieces({"label": "Shoes", "max_price_usd": True})}, "whole number"),
        ({"boards": json.dumps([{"url": "https://evil.com/board"}])}, "Pinterest"),
        ({"boards": json.dumps([{"url": "https://pinterest.com/a"}] * 6)}, "Up to 5"),
        ({"photo_count": 7}, "Up to 6"),
        ({"parsed": "x" * 20_001}, "too much"),
    ],
)
def test_build_submission_rejects(overrides, message):
    with pytest.raises(store.IntakeError, match=message.replace("$", r"\$")):
        _build(**overrides)


def test_untrusted_refs_and_groups_fall_back_safely():
    sub = _build(
        pieces=_pieces({"label": "Shoes", "group": 99}, {"label": "Coat", "group": "x"}),
        boards=json.dumps([{"url": "pinterest.com/a", "piece": 9}]),
        references_for=json.dumps([5]),
        photo_count=2,
        hook="<script>",
        placement="elsewhere",
    )
    assert [line.group for line in sub.lines] == [0, 1]
    assert sub.boards[0][1] is None
    assert sub.photo_for == [None, None]
    assert sub.hook is None and sub.placement is None


# ---------------------------------------------------------------- store.normalize_photo


def _png_with_exif() -> bytes:
    img = Image.new("RGB", (3000, 1000), (200, 10, 10))
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # Make — stands in for GPS and friends
    buf = io.BytesIO()
    img.save(buf, format="PNG", exif=exif)
    return buf.getvalue()


def test_normalize_photo_downsizes_and_strips_exif():
    out = store.normalize_photo(_png_with_exif())
    with Image.open(io.BytesIO(out)) as img:
        assert img.format == "JPEG"
        assert max(img.size) == store.PHOTO_EDGE
        assert not img.getexif()


def test_normalize_photo_rejects_non_images():
    with pytest.raises(store.IntakeError):
        store.normalize_photo(b"definitely not an image")
    with pytest.raises(store.IntakeError):
        store.normalize_photo(b"")


# ---------------------------------------------------------------- store.save_submission


class _FakeCursor:
    def __init__(self, log):
        self.log = log
        self._row = None
        self._n = 0

    def execute(self, sql, params=None):
        self.log.append((" ".join(sql.split()), params))
        if "INSERT INTO marts" in sql:
            self._n += 1
            self._row = {"id": f"mart-{self._n}"}

    def fetchone(self):
        return self._row


class _FakeConn:
    def __init__(self, log):
        self.log = log

    def cursor(self):
        return _FakeCursor(self.log)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeDB:
    log: list = []

    def get_connection(self):
        return _FakeConn(_FakeDB.log)


def test_save_submission_maps_references_to_their_mart(monkeypatch):
    import services.storage.closet_db as closet_db

    _FakeDB.log = []
    monkeypatch.setattr(closet_db, "ClosetDatabase", _FakeDB)
    sub = _build(
        pieces=_pieces({"label": "A trip", "group": 0}, {"label": "Gym", "group": 1}, {"label": "Italy", "group": 0}),
        boards=json.dumps([{"url": "pinterest.com/a", "piece": 2}, {"url": "pinterest.com/b", "piece": None}]),
        references_for=json.dumps([1, None]),
        photo_count=2,
    )
    marts = store.save_submission(sub, "sub-1", [b"jpeg-one", b"jpeg-two"])

    assert marts == [{"id": "mart-1", "name": "A trip + Italy"}, {"id": "mart-2", "name": "Gym"}]
    inserts = {sql.split(" (")[0]: [] for sql, _ in _FakeDB.log}
    for sql, params in _FakeDB.log:
        inserts[sql.split(" (")[0]].append(params)
    sub_row = inserts["INSERT INTO mart_submissions"][0]
    assert sub_row[0] == "sub-1"
    mart_lines = [p[3].adapted for p in inserts["INSERT INTO marts"]]
    assert [len(lines) for lines in mart_lines] == [2, 1]
    refs = inserts["INSERT INTO mart_references"]
    # Boards: line 2 (Italy) -> mart-1, "match it for me" -> None.
    # Photos: line 1 (Gym) -> mart-2, "match it for me" -> None. Bytes stored as-is, in order.
    assert [r[1] for r in refs] == ["mart-1", None, "mart-2", None]
    assert [bytes(r[2].adapted) for r in refs[2:]] == [b"jpeg-one", b"jpeg-two"]


def test_save_submission_single_mart_takes_every_reference(monkeypatch):
    """One mart = nothing to match: the form never asks, so "not sure" lands on that mart."""
    import services.storage.closet_db as closet_db

    _FakeDB.log = []
    monkeypatch.setattr(closet_db, "ClosetDatabase", _FakeDB)
    sub = _build(
        pieces=_pieces({"label": "Knitwear", "group": 0}),
        boards=json.dumps([{"url": "pinterest.com/a", "piece": None}]),
        references_for=json.dumps([None, None]),
        photo_count=2,
    )
    store.save_submission(sub, "sub-1", [b"jpeg-one", b"jpeg-two"])
    refs = [p for sql, p in _FakeDB.log if sql.startswith("INSERT INTO mart_references")]
    assert [r[1] for r in refs] == ["mart-1", "mart-1", "mart-1"]


def test_clothing_category_is_saved_per_line_and_older_requests_remain_valid(monkeypatch):
    import services.storage.closet_db as closet_db

    _FakeDB.log = []
    monkeypatch.setattr(closet_db, "ClosetDatabase", _FakeDB)
    sub = _build(
        pieces=_pieces(
            {"label": "Vintage jackets", "group": 0, "clothing_category": "women"},
            {"label": "Running shoes", "group": 1},
            {"label": "Everyday clothes", "group": 2, "clothing_category": "both"},
        )
    )
    store.save_submission(sub, "sub-category", [])
    lines = [params[3].adapted[0] for sql, params in _FakeDB.log if sql.startswith("INSERT INTO marts ")]
    assert [line["clothing_category"] for line in lines] == ["women", None, "both"]


# ---------------------------------------------------------------- routes


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(marts_route.router)
    limits = {"limited": set()}

    def fake_limit(key, limit, window):
        return (any(key.startswith(p) for p in limits["limited"]), 0, 0)

    monkeypatch.setattr(marts_route.rate_limiter, "is_rate_limited", fake_limit)
    c = TestClient(app)
    c.limits = limits
    return c


def _form(**overrides):
    data = {
        "email": "a@example.com",
        "brief": "Italy in June",
        "pieces": _pieces({"label": "Italy in June", "group": 0}),
        "placement": "page",
    }
    data.update(overrides)
    return data


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def test_submit_stores_normalized_photos_with_the_brief(client, monkeypatch):
    saved = {}

    def fake_save(sub, submission_id, photos):
        saved.update(sub=sub, photos=photos)
        return [{"id": "m1", "name": "Italy in June"}]

    alerts = []
    monkeypatch.setattr(store, "save_submission", fake_save)
    monkeypatch.setattr(marts_route.notify, "alert_founders", lambda *a: alerts.append(a))

    files = [("references", ("a.jpg", _jpeg(), "image/jpeg")), ("references", ("b.jpg", _jpeg(), "image/jpeg"))]
    r = client.post("/marts", data=_form(references_for=json.dumps([0, None])), files=files)

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["success"] is True and body["data"]["marts"] == [{"id": "m1", "name": "Italy in June"}]
    # Both photos reach the one transaction, re-encoded as JPEG, aligned with their targets.
    assert len(saved["photos"]) == 2 and all(p[:2] == bytes([0xFF, 0xD8]) for p in saved["photos"])
    assert saved["sub"].photo_for == [0, None]
    assert len(alerts) == 1


def test_submit_rejects_bad_input_before_writing(client, monkeypatch):
    def must_not_save(*a):
        raise AssertionError("nothing should be written for an invalid submission")

    monkeypatch.setattr(store, "save_submission", must_not_save)

    assert client.post("/marts", data=_form(email="not-an-email")).status_code == 422
    assert client.post("/marts", data=_form(pieces="[]")).status_code == 422
    bad_photo = [("references", ("x.jpg", b"garbage", "image/jpeg"))]
    r = client.post("/marts", data=_form(), files=bad_photo)
    assert r.status_code == 422 and "couldn't be read" in r.json()["detail"]


def test_submit_is_rate_limited(client):
    client.limits["limited"] = {"marts_submit:"}
    assert client.post("/marts", data=_form()).status_code == 429


def test_submit_db_failure_is_a_500_not_a_silent_success(client, monkeypatch):
    def broken(*a):
        raise RuntimeError("db down")

    monkeypatch.setattr(store, "save_submission", broken)
    r = client.post("/marts", data=_form())
    assert r.status_code == 500 and r.headers["X-Error-Code"] == "MARTS_WRITE_FAILED"


def test_parse_route(client, monkeypatch):
    async def fake_parse(lines):
        return {"lines": [{"kind": "trip", "facts": {}, "question": None}] * len(lines), "groups": []}

    monkeypatch.setattr(parse, "parse_lines", fake_parse)
    r = client.post("/marts/parse", json={"lines": ["  Italy   in June ", ""]})
    assert r.status_code == 200 and r.json()["data"]["lines"][0]["kind"] == "trip"

    assert client.post("/marts/parse", json={"lines": []}).status_code == 422
    assert client.post("/marts/parse", json={"lines": ["x" * 301]}).status_code == 422
    assert client.post("/marts/parse", json={"lines": ["a"] * 7}).status_code == 422


def test_parse_route_degrades_instead_of_failing(client, monkeypatch):
    async def nothing(lines):
        return None

    monkeypatch.setattr(parse, "parse_lines", nothing)
    r = client.post("/marts/parse", json={"lines": ["Italy"]})
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "MARTS_PARSE_UNAVAILABLE"

    client.limits["limited"] = {"marts_parse:global"}
    assert client.post("/marts/parse", json={"lines": ["Italy"]}).status_code == 429


def test_client_ip_trusts_only_the_proxy_appended_entry():
    class Req:
        def __init__(self, xff, host="10.0.0.1"):
            self.headers = {"x-forwarded-for": xff} if xff is not None else {}
            self.client = type("C", (), {"host": host})()

    # A client-forged first entry is ignored; the proxy's appended one is used.
    assert marts_route.client_ip(Req("1.2.3.4, 203.0.113.9")) == "203.0.113.9"
    assert marts_route.client_ip(Req(None)) == "10.0.0.1"


# ---------------------------------------------------------------- migration 076


def test_076_creates_no_table_that_already_exists_elsewhere():
    """CREATE TABLE IF NOT EXISTS silently SKIPS a name that's taken, and every later
    statement in the file then runs against someone else's table. 076 first shipped a
    `mart_events` that collided with the in-app feed's tracking table; its index on
    `mart_id` would have failed and, in production, migrations re-raise — the API would
    not have started.
    """
    import re

    migrations = Path(__file__).parent.parent / "migrations"
    ours = (migrations / "076_mart_intake.sql").read_text(encoding="utf-8")
    pattern = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]*)", re.IGNORECASE)
    created = {name.lower() for name in pattern.findall(ours)}
    assert created == {"mart_submissions", "marts", "mart_references", "mart_items", "mart_request_events"}

    elsewhere: set[str] = set()
    sources = [p for p in migrations.glob("*.sql") if p.name != "076_mart_intake.sql"]
    sources.append(Path(__file__).parent.parent / "services" / "storage" / "schema.sql")
    for path in sources:
        elsewhere |= {name.lower() for name in pattern.findall(path.read_text(encoding="utf-8"))}
    assert not created & elsewhere, f"076 reuses existing table names: {sorted(created & elsewhere)}"


def test_normalize_photo_rejects_decompression_bombs(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)  # 1000 px ceiling -> 2x = bomb
    buf = io.BytesIO()
    Image.new("RGB", (100, 100)).save(buf, format="PNG")
    with pytest.raises(store.IntakeError):
        store.normalize_photo(buf.getvalue())


def test_077_is_idempotent_and_registered():
    """077 re-runs safely (ADD COLUMN IF NOT EXISTS, constraints dropped before re-adding)."""
    import re

    backend = Path(__file__).parent.parent
    body = (backend / "migrations" / "077_mart_reference_images_in_db.sql").read_text(encoding="utf-8")
    assert not re.findall(r"ADD\s+COLUMN\s+(?!IF\s+NOT\s+EXISTS)", body, re.IGNORECASE)
    for name in re.findall(r"ADD\s+CONSTRAINT\s+(\w+)", body, re.IGNORECASE):
        assert re.search(rf"DROP\s+CONSTRAINT\s+IF\s+EXISTS\s+{name}\b", body), name
    assert '"077_mart_reference_images_in_db.sql"' in (backend / "api" / "main.py").read_text(encoding="utf-8")
