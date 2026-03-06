"""Tests for favorite brands — UUID validation, FK handling, limit behavior."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import uuid
import pytest
from unittest.mock import patch, MagicMock
import psycopg2.errors
from fastapi import HTTPException

from api.routes.mart import _validate_uuid


# ---------------------------------------------------------------------------
# _validate_uuid
# ---------------------------------------------------------------------------

class TestValidateUuid:
    def test_valid_uuid(self):
        valid = str(uuid.uuid4())
        assert _validate_uuid(valid) == valid

    def test_invalid_uuid_raises_400(self):
        with pytest.raises(HTTPException) as exc_info:
            _validate_uuid("not-a-uuid")
        assert exc_info.value.status_code == 400
        assert "Invalid brand_id" in exc_info.value.detail

    def test_empty_string_raises_400(self):
        with pytest.raises(HTTPException) as exc_info:
            _validate_uuid("")
        assert exc_info.value.status_code == 400

    def test_none_raises_400(self):
        with pytest.raises(HTTPException) as exc_info:
            _validate_uuid(None)
        assert exc_info.value.status_code == 400


# ---------------------------------------------------------------------------
# add_favorite_brand — FK and limit behavior
# ---------------------------------------------------------------------------

class TestAddFavoriteBrand:
    """Test add_favorite_brand DB method with mocked connection."""

    def _make_db(self):
        """Create a ClosetDatabase with mocked connection pool."""
        from services.storage.closet_db import ClosetDatabase
        db = ClosetDatabase.__new__(ClosetDatabase)
        db.pool = MagicMock()
        db.logger = MagicMock()
        return db

    def _mock_conn(self, db, rowcount=1, fetchone_val=None, raise_fk=False):
        """Wire up a mock connection + cursor for the context manager.
        First execute call is always the advisory lock (succeeds).
        FK error triggers on the second call (the INSERT)."""
        mock_cursor = MagicMock()
        if raise_fk:
            call_count = {"n": 0}
            def side_effect(*args, **kwargs):
                call_count["n"] += 1
                if call_count["n"] >= 2:  # INSERT is the second execute call
                    raise psycopg2.errors.ForeignKeyViolation("violates FK")
            mock_cursor.execute.side_effect = side_effect
        else:
            mock_cursor.rowcount = rowcount
            mock_cursor.fetchone.return_value = fetchone_val
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        db.get_connection = MagicMock(return_value=mock_conn)
        return mock_conn, mock_cursor

    def test_successful_add(self):
        db = self._make_db()
        self._mock_conn(db, rowcount=1)
        result = db.add_favorite_brand("user-1", str(uuid.uuid4()))
        assert result is True

    def test_at_limit_already_exists(self):
        """When at limit but brand already favorited, should return True."""
        db = self._make_db()
        _, cursor = self._mock_conn(db, rowcount=0, fetchone_val={"?column?": 1})
        result = db.add_favorite_brand("user-1", str(uuid.uuid4()))
        assert result is True

    def test_at_limit_new_brand(self):
        """When at limit and brand not favorited, should return False."""
        db = self._make_db()
        self._mock_conn(db, rowcount=0, fetchone_val=None)
        result = db.add_favorite_brand("user-1", str(uuid.uuid4()))
        assert result is False

    def test_unknown_brand_raises_value_error(self):
        """FK violation on nonexistent brand should raise ValueError."""
        db = self._make_db()
        self._mock_conn(db, raise_fk=True)
        with pytest.raises(ValueError, match="not found"):
            db.add_favorite_brand("user-1", str(uuid.uuid4()))
