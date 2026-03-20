"""
Tests for the time-based DB connection health check optimization in closet_db.py.
Verifies idle-threshold gating, stale-connection replacement, and last-used bookkeeping.
"""

import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock
from contextlib import contextmanager

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from services.storage.closet_db import (
    _conn_last_used,
    _HEALTH_CHECK_IDLE_THRESHOLD,
    ClosetDatabase,
)


@pytest.fixture(autouse=True)
def clean_conn_tracking():
    """Reset the _conn_last_used dict before/after each test."""
    _conn_last_used.clear()
    yield
    _conn_last_used.clear()


class TestHealthCheckThreshold:
    """Verify SELECT 1 only runs when connection has been idle > threshold."""

    def test_threshold_is_30_seconds(self):
        assert _HEALTH_CHECK_IDLE_THRESHOLD == 30.0

    def test_recently_used_connection_skips_health_check(self):
        """If connection was used < 30s ago, SELECT 1 should NOT run."""
        mock_conn = MagicMock()
        mock_conn.closed = False
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        mock_pool = MagicMock()
        mock_pool.getconn.return_value = mock_conn

        # Pre-populate last-used as "just now"
        conn_id = id(mock_conn)
        _conn_last_used[conn_id] = time.monotonic()

        with patch("services.storage.closet_db._get_pool", return_value=mock_pool):
            db = ClosetDatabase()
            with db.get_connection() as conn:
                pass  # just checkout and return

        # cursor.execute should NOT have been called for health check
        # (it would have been called with "SELECT 1")
        for call in mock_cursor.execute.call_args_list:
            assert "SELECT 1" not in str(call), "SELECT 1 ran on recently-used connection"

    def test_idle_connection_runs_health_check(self):
        """If connection was idle > 30s, SELECT 1 should run."""
        mock_conn = MagicMock()
        mock_conn.closed = False
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        mock_pool = MagicMock()
        mock_pool.getconn.return_value = mock_conn

        # Pre-populate last-used as "long ago"
        conn_id = id(mock_conn)
        _conn_last_used[conn_id] = time.monotonic() - 60  # 60s ago

        with patch("services.storage.closet_db._get_pool", return_value=mock_pool):
            db = ClosetDatabase()
            with db.get_connection() as conn:
                pass

        # SELECT 1 should have been called
        health_check_calls = [
            c for c in mock_cursor.execute.call_args_list
            if "SELECT 1" in str(c)
        ]
        assert len(health_check_calls) > 0, "SELECT 1 did not run on idle connection"

    def test_brand_new_connection_runs_health_check(self):
        """A connection with no entry in _conn_last_used should be health-checked."""
        mock_conn = MagicMock()
        mock_conn.closed = False
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        mock_pool = MagicMock()
        mock_pool.getconn.return_value = mock_conn

        # No entry in _conn_last_used — default to 0 (epoch), so idle > threshold

        with patch("services.storage.closet_db._get_pool", return_value=mock_pool):
            db = ClosetDatabase()
            with db.get_connection() as conn:
                pass

        health_check_calls = [
            c for c in mock_cursor.execute.call_args_list
            if "SELECT 1" in str(c)
        ]
        assert len(health_check_calls) > 0, "New connection should be health-checked"


class TestLastUsedBookkeeping:
    """Verify _conn_last_used is updated correctly."""

    def test_connection_timestamp_updated_on_return(self):
        """After get_connection yields and returns, _conn_last_used should be updated."""
        mock_conn = MagicMock()
        mock_conn.closed = False

        mock_pool = MagicMock()
        mock_pool.getconn.return_value = mock_conn

        # Mark as recently used so health check is skipped
        conn_id = id(mock_conn)
        _conn_last_used[conn_id] = time.monotonic()

        before = time.monotonic()

        with patch("services.storage.closet_db._get_pool", return_value=mock_pool):
            db = ClosetDatabase()
            with db.get_connection() as conn:
                pass

        after = time.monotonic()

        assert conn_id in _conn_last_used
        assert _conn_last_used[conn_id] >= before
        assert _conn_last_used[conn_id] <= after

    def test_closed_connection_entry_is_removed(self):
        """When a connection is detected as closed, its entry should be cleaned up."""
        mock_closed_conn = MagicMock()
        mock_closed_conn.closed = True

        mock_fresh_conn = MagicMock()
        mock_fresh_conn.closed = False

        mock_pool = MagicMock()
        mock_pool.getconn.side_effect = [mock_closed_conn, mock_fresh_conn]

        # Pre-populate stale entry
        closed_id = id(mock_closed_conn)
        _conn_last_used[closed_id] = time.monotonic() - 100

        with patch("services.storage.closet_db._get_pool", return_value=mock_pool):
            db = ClosetDatabase()
            with db.get_connection() as conn:
                pass

        # Stale entry should have been removed
        assert closed_id not in _conn_last_used
        # putconn should have been called with close=True for the dead connection
        mock_pool.putconn.assert_any_call(mock_closed_conn, close=True)
