"""
Unit tests for WearSignalScheduler.

Covers: duplicate prevention (day-boundary dedup), empty-items skipping,
batch insertion, and basic happy-path.
"""

import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.wear_signal_scheduler import WearSignalScheduler


def _make_db_mock(rows):
    """Create a mock ClosetDatabase whose cursor returns the given rows."""
    cursor = MagicMock()
    cursor.fetchall.return_value = rows

    conn = MagicMock()
    conn.cursor.return_value = cursor
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)

    db = MagicMock()
    db.get_connection.return_value = conn

    return db, conn, cursor


class TestProcessScheduledWears:
    @patch("services.wear_signal_scheduler.execute_values")
    def test_happy_path_creates_wear_records(self, mock_exec_values):
        """Scheduled outfits with items produce wear records via batch insert."""
        import uuid

        uid = uuid.uuid4()
        oid = uuid.uuid4()
        sid = uuid.uuid4()
        iid = uuid.uuid4()

        rows = [
            {
                "schedule_id": sid,
                "user_id": uid,
                "outfit_id": oid,
                "scheduled_date": date(2026, 3, 10),
                "occasion": "work",
                "item_ids": [iid],
            }
        ]

        db, conn, cursor = _make_db_mock(rows)
        scheduler = WearSignalScheduler(db)

        result = scheduler._process_scheduled_wears()

        assert result["processed"] == 1
        assert result["created"] == 1
        assert result["skipped"] == 0
        mock_exec_values.assert_called_once()
        conn.commit.assert_called_once()

    def test_skips_rows_with_no_items(self):
        """Rows with empty item_ids are skipped, no batch insert occurs."""
        import uuid

        rows = [
            {
                "schedule_id": uuid.uuid4(),
                "user_id": uuid.uuid4(),
                "outfit_id": uuid.uuid4(),
                "scheduled_date": date(2026, 3, 10),
                "occasion": None,
                "item_ids": [],
            }
        ]

        db, conn, cursor = _make_db_mock(rows)
        scheduler = WearSignalScheduler(db)

        result = scheduler._process_scheduled_wears()

        assert result["processed"] == 1
        assert result["created"] == 0
        assert result["skipped"] == 1
        # Only the SELECT, no batch insert
        assert cursor.execute.call_count == 1

    def test_no_rows_returns_zero_counts(self):
        """When no scheduled outfits are found, all counts are zero."""
        db, conn, cursor = _make_db_mock([])
        scheduler = WearSignalScheduler(db)

        result = scheduler._process_scheduled_wears()

        assert result == {"processed": 0, "created": 0, "skipped": 0}

    def test_db_error_is_caught_and_logged(self):
        """Database errors don't propagate — they're logged and result is returned."""
        cursor = MagicMock()
        cursor.execute.side_effect = Exception("connection lost")

        conn = MagicMock()
        conn.cursor.return_value = cursor
        conn.__enter__ = MagicMock(return_value=conn)
        conn.__exit__ = MagicMock(return_value=False)

        db = MagicMock()
        db.get_connection.return_value = conn

        scheduler = WearSignalScheduler(db)
        result = scheduler._process_scheduled_wears()

        # Should return zeroes, not raise
        assert result["processed"] == 0
        assert result["created"] == 0

    def test_dedup_query_uses_day_window(self):
        """The NOT EXISTS clause should bound action_at to a single-day window."""
        db, conn, cursor = _make_db_mock([])
        scheduler = WearSignalScheduler(db)

        scheduler._process_scheduled_wears()

        # Extract the SQL from the SELECT call
        select_sql = cursor.execute.call_args_list[0][0][0]

        # Verify day-window dedup: both >= and < (date + 1 day)
        assert "og.action_at >= so.scheduled_date::timestamp" in select_sql
        assert "og.action_at < (so.scheduled_date::timestamp + interval '1 day')" in select_sql

    @patch("services.wear_signal_scheduler.execute_values")
    def test_multiple_rows_processed_in_single_batch(self, mock_exec_values):
        """Multiple valid rows are inserted in one execute_values call."""
        import uuid

        rows = [
            {
                "schedule_id": uuid.uuid4(),
                "user_id": uuid.uuid4(),
                "outfit_id": uuid.uuid4(),
                "scheduled_date": date(2026, 3, d),
                "occasion": None,
                "item_ids": [uuid.uuid4()],
            }
            for d in range(10, 15)
        ]

        db, conn, cursor = _make_db_mock(rows)
        scheduler = WearSignalScheduler(db)

        result = scheduler._process_scheduled_wears()

        assert result["processed"] == 5
        assert result["created"] == 5
        assert result["skipped"] == 0
        # Single batch call, not 5 individual inserts
        mock_exec_values.assert_called_once()
        # Verify 5 value tuples were passed
        values_arg = mock_exec_values.call_args[0][2]
        assert len(values_arg) == 5
        conn.commit.assert_called_once()

    @patch("services.wear_signal_scheduler.execute_values")
    def test_occasion_included_in_context_when_present(self, mock_exec_values):
        """When occasion is set, it appears in the generation_context JSON."""
        import uuid

        rows = [
            {
                "schedule_id": uuid.uuid4(),
                "user_id": uuid.uuid4(),
                "outfit_id": uuid.uuid4(),
                "scheduled_date": date(2026, 3, 10),
                "occasion": "date night",
                "item_ids": [uuid.uuid4()],
            }
        ]

        db, conn, cursor = _make_db_mock(rows)
        scheduler = WearSignalScheduler(db)
        scheduler._process_scheduled_wears()

        # extract the values list from execute_values call
        values_arg = mock_exec_values.call_args[0][2]
        assert len(values_arg) == 1
        # values_arg[0][2] is the context Json wrapper
        context = values_arg[0][2].adapted
        assert context["occasion"] == "date night"

    @patch("services.wear_signal_scheduler.execute_values")
    def test_mixed_valid_and_empty_rows(self, mock_exec_values):
        """Valid rows are batched, empty-item rows are skipped."""
        import uuid

        rows = [
            {
                "schedule_id": uuid.uuid4(),
                "user_id": uuid.uuid4(),
                "outfit_id": uuid.uuid4(),
                "scheduled_date": date(2026, 3, 10),
                "occasion": None,
                "item_ids": [uuid.uuid4()],
            },
            {
                "schedule_id": uuid.uuid4(),
                "user_id": uuid.uuid4(),
                "outfit_id": uuid.uuid4(),
                "scheduled_date": date(2026, 3, 11),
                "occasion": None,
                "item_ids": [],  # empty — should be skipped
            },
            {
                "schedule_id": uuid.uuid4(),
                "user_id": uuid.uuid4(),
                "outfit_id": uuid.uuid4(),
                "scheduled_date": date(2026, 3, 12),
                "occasion": None,
                "item_ids": [uuid.uuid4()],
            },
        ]

        db, conn, cursor = _make_db_mock(rows)
        scheduler = WearSignalScheduler(db)

        result = scheduler._process_scheduled_wears()

        assert result["processed"] == 3
        assert result["created"] == 2
        assert result["skipped"] == 1
        values_arg = mock_exec_values.call_args[0][2]
        assert len(values_arg) == 2
