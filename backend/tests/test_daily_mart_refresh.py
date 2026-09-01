from __future__ import annotations

import asyncio
import sys
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.mart import daily_refresh
from services.mart.persistence import DROPS_SHOWN_CAP, HISTORY_CAP, ledger_for_storage


class _FakeMart:
    def __init__(self, delta=None, *, fail=False):
        self.delta = delta or {"kept": 1, "new": 1, "dropped": 1, "moved": 0, "change_rate": 1.0}
        self.fail = fail

    async def commit_drop(self):
        if self.fail:
            raise RuntimeError("retrieval down")
        return {"delta": self.delta}

    def snapshot(self):
        return {
            "ledger": {
                "feed": {"feed": [{"title": "new", "source": "shop"}]},
                "history": [],
                "drops_shown": [],
                "drop_count": 2,
            }
        }


class _FakeDb:
    def __init__(self, *, revision=3):
        self.revision = revision
        self.candidate = None
        self.saved = []
        self.unchanged = []
        self.rows = []

    def get_mart_daily_context(self, user_id):
        return {
            "mart_state": {"feed": {"feed": []}},
            "mart_candidate_state": self.candidate,
            "mart_input_revision": self.revision,
        }

    def save_mart_candidate_if_current(
        self, user_id, baseline_revision, target_day, drop_id, candidate_state, delta
    ):
        if baseline_revision != self.revision or self.candidate is not None:
            return False
        self.candidate = candidate_state
        self.saved.append((user_id, baseline_revision, target_day, drop_id, delta))
        return True

    def record_unchanged_mart_attempt(self, user_id, baseline_revision, target_day, drop_id, delta):
        if baseline_revision != self.revision:
            return False
        self.unchanged.append((user_id, baseline_revision, target_day, drop_id, delta))
        return True


    def list_daily_mart_candidates(self, *args, **kwargs):
        return self.rows


def test_current_eura_day_uses_chicago_boundary():
    # 04:30 UTC is still the prior Central day during daylight time.
    assert daily_refresh.current_eura_day(datetime(2026, 9, 1, 4, 30, tzinfo=ZoneInfo("UTC"))) == date(2026, 8, 31)


def test_candidate_is_queued_without_touching_active(monkeypatch):
    db = _FakeDb()
    monkeypatch.setattr(daily_refresh.mart_factory, "build_mart_for_user", lambda *a, **k: _FakeMart())

    result = asyncio.run(
        daily_refresh.build_candidate_for_user(
            "u1",
            db=db,
            target_day=date(2026, 9, 1),
            active_state={"feed": {"feed": [{"title": "old"}]}},
            baseline_revision=3,
            eligibility_reason="new_input",
        )
    )

    assert result.status == "built"
    assert result.external_calls == {"retrieval_search": 0, "retailer_link": 0}
    assert db.candidate["_eura_drop_meta"]["baseline_input_revision"] == 3
    assert db.candidate["_eura_drop_meta"]["eligibility_reason"] == "new_input"


def test_revision_move_discards_generated_candidate(monkeypatch):
    db = _FakeDb(revision=4)
    monkeypatch.setattr(daily_refresh.mart_factory, "build_mart_for_user", lambda *a, **k: _FakeMart())

    result = asyncio.run(
        daily_refresh.build_candidate_for_user(
            "u1",
            db=db,
            active_state={"feed": {}},
            baseline_revision=3,
        )
    )

    assert result.status == "stale_discarded"
    assert db.candidate is None


def test_exactly_unchanged_build_advances_guarded_watermark(monkeypatch):
    db = _FakeDb()
    delta = {"kept": 2, "new": 0, "dropped": 0, "moved": 2, "change_rate": 0.0}
    monkeypatch.setattr(daily_refresh.mart_factory, "build_mart_for_user", lambda *a, **k: _FakeMart(delta))

    result = asyncio.run(
        daily_refresh.build_candidate_for_user(
            "u1", db=db, active_state={"feed": {}}, baseline_revision=3
        )
    )

    assert result.status == "unchanged"
    assert db.candidate is None
    assert len(db.unchanged) == 1


def test_batch_isolates_one_users_failure(monkeypatch):
    db = _FakeDb()
    db.rows = [
        {"user_id": "good", "mart_state": {"feed": {}}, "mart_input_revision": 3},
        {"user_id": "bad", "mart_state": {"feed": {}}, "mart_input_revision": 3},
    ]

    def _factory(user_id, **kwargs):
        return _FakeMart(fail=user_id == "bad")

    monkeypatch.setattr(daily_refresh.mart_factory, "build_mart_for_user", _factory)
    summary = asyncio.run(daily_refresh.build_daily_candidates(db=db, limit=2, concurrency=2))

    assert summary["attempted"] == 2
    assert summary["built"] == 1
    assert summary["failed"] == 1
    assert summary["actual_external_calls_by_provider"] == {
        "retrieval_search": 0,
        "retailer_link": 0,
    }


def test_daily_migration_is_registered_and_additive():
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    body = (backend / "migrations" / "067_daily_mart_refresh.sql").read_text().lower()
    registry = (backend / "api" / "main.py").read_text()
    assert "067_daily_mart_refresh.sql" in registry
    assert "mart_candidate_state" in body and "mart_drop_editions" in body
    assert "drop table" not in body and "drop column" not in body


def test_shared_persistence_bounds_append_only_state():
    class SnapshotOnly:
        def snapshot(self):
            return {
                "ledger": {
                    "history": list(range(HISTORY_CAP + 9)),
                    "drops_shown": [[i] for i in range(DROPS_SHOWN_CAP + 9)],
                    "drop_count": 99,
                }
            }

    ledger = ledger_for_storage(SnapshotOnly())
    assert len(ledger["history"]) == HISTORY_CAP
    assert len(ledger["drops_shown"]) == DROPS_SHOWN_CAP
    assert ledger["drop_count"] == 99


def test_foreground_route_delegates_promotion_without_generation(monkeypatch):
    import utils.config as cfg
    from api.routes import mart as mart_route

    class ForegroundDb:
        def record_mart_app_open_and_promote(self, user_id, eura_day, **kwargs):
            assert user_id == "u1"
            assert kwargs["promotion_enabled"] is True
            return {
                "promoted": True,
                "active_drop_id": "drop-2",
                "candidate_stale": False,
                "candidate_expired": False,
                "should_prefetch_mart": True,
            }

    monkeypatch.setattr(cfg, "EURA_DAILY_MART_REFRESH_ENABLED", True)
    monkeypatch.setattr(mart_route, "db", ForegroundDb())
    response = asyncio.run(mart_route.post_foreground(current_user={"user_id": "u1"}))
    assert response["data"]["promoted"] is True


def test_edition_attribution_rejects_non_uuid_ids():
    from api.routes.mart import BookmarkRequest
    from models.tracking_models import MartEventCreate

    with pytest.raises(ValidationError):
        BookmarkRequest(product_id="p1", product_data={}, source_drop_id="not-an-edition")
    with pytest.raises(ValidationError):
        MartEventCreate(event_type="impression", product_id="p1", drop_id="not-an-edition")


class _PromotionCursor:
    def __init__(self, row):
        self.row = row
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append((" ".join(sql.split()), params))

    def fetchone(self):
        row, self.row = self.row, None
        return row


def _promotion_db(row):
    from services.storage.closet_db import ClosetDatabase

    cursor = _PromotionCursor(row)
    database = ClosetDatabase.__new__(ClosetDatabase)

    @contextmanager
    def connection():
        class Conn:
            def cursor(self):
                return cursor

        yield Conn()

    database.get_connection = connection
    return database, cursor


def test_foreground_atomically_promotes_due_revision_safe_candidate():
    candidate_id = "11111111-2222-3333-4444-555555555555"
    database, cursor = _promotion_db(
        {
            "mart_candidate_state": {"feed": {"feed": [{"title": "next"}]}},
            "mart_input_revision": 4,
            "mart_candidate_input_revision": 4,
            "mart_candidate_drop_id": candidate_id,
            "mart_candidate_drop_date": date(2026, 9, 1),
            "mart_last_mart_view_at": datetime(2026, 8, 31, tzinfo=ZoneInfo("UTC")),
            "mart_active_drop_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "mart_active_drop_date": date(2026, 8, 31),
        }
    )

    result = database.record_mart_app_open_and_promote(
        "u1",
        date(2026, 9, 1),
        candidate_max_age_days=7,
        prefetch_recent_days=14,
        now=datetime(2026, 9, 1, tzinfo=ZoneInfo("UTC")),
    )

    assert result["promoted"] is True
    assert result["active_drop_id"] == candidate_id
    assert any("mart_state = mart_candidate_state" in sql for sql, _ in cursor.statements)


def test_foreground_discards_revision_stale_candidate_without_promotion():
    database, cursor = _promotion_db(
        {
            "mart_candidate_state": {"feed": {}},
            "mart_input_revision": 5,
            "mart_candidate_input_revision": 4,
            "mart_candidate_drop_id": "11111111-2222-3333-4444-555555555555",
            "mart_candidate_drop_date": date(2026, 9, 1),
            "mart_last_mart_view_at": None,
            "mart_active_drop_id": None,
            "mart_active_drop_date": None,
        }
    )

    result = database.record_mart_app_open_and_promote(
        "u1",
        date(2026, 9, 1),
        candidate_max_age_days=7,
        prefetch_recent_days=14,
        now=datetime(2026, 9, 1, tzinfo=ZoneInfo("UTC")),
    )

    assert result["promoted"] is False
    assert result["candidate_stale"] is True
    assert any("mart_candidate_state = NULL" in sql for sql, _ in cursor.statements)
    assert not any("mart_state = mart_candidate_state" in sql for sql, _ in cursor.statements)
