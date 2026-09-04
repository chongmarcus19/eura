"""H4 (security audit): validation for services.hume.chat_purge.

The gap this file closes: `record()` builds a non-trivial SQL statement
(nested SELECT / array_append / dedupe via DISTINCT / tail-bound cap). If
that statement is wrong, we silently record nothing — the fail-safe is only
useful if it actually writes. `purge_at_deletion()` reads the array back and
logs the diagnostic; a wrong column name or a missing row must not raise
through account deletion.
"""

from __future__ import annotations

import contextlib

import pytest

from services.hume import chat_purge


class _FakeCursor:
    def __init__(self, rows: list[dict] | None = None):
        self.rows = rows or []
        self.statements: list[tuple[str, tuple]] = []

    def execute(self, sql, params=None):
        self.statements.append((" ".join(sql.split()), params))

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


class _FakeDB:
    def __init__(self, cursor):
        self._cursor = cursor

    @contextlib.contextmanager
    def get_connection(self):
        yield _FakeConn(self._cursor)


def test_record_targets_the_users_row_and_binds_the_chat_id():
    """The SQL must touch `hume_chat_ids` on the users table, bind the chat_id
    into the parameter tuple, and scope by user_id. A wrong column name or a
    missing user_id predicate would either error at deploy time (and log-and-
    proceed swallows it) or silently update the wrong row."""
    cursor = _FakeCursor()
    chat_purge.record(_FakeDB(cursor), "user-uuid-1", "chat-abc-123")

    assert len(cursor.statements) == 1
    sql, params = cursor.statements[0]
    assert "UPDATE users" in sql
    assert "SET hume_chat_ids" in sql
    assert "WHERE user_id = %s" in sql
    # chat_id is bound twice (build the candidate array, measure length before
    # applying the tail cap). user_id is the last parameter. Cap is bound
    # between them. Assert positional shape rather than exact indices — the
    # SQL author is free to tweak the query as long as these values arrive.
    assert "chat-abc-123" in params
    assert "user-uuid-1" == params[-1]
    assert chat_purge._MAX_TRACKED_CHATS in params, "the tail cap must reach the query"


@pytest.mark.parametrize(
    "user_id,chat_id",
    [
        (None, "chat-1"),          # missing user
        ("user-1", None),          # missing chat
        ("", "chat-1"),            # empty user
        ("user-1", ""),            # empty chat
        (123, "chat-1"),           # non-string user
        ("user-1", 456),           # non-string chat
    ],
)
def test_record_is_a_no_op_on_bad_inputs(user_id, chat_id):
    """The recorder runs from a background session-end task where a stray
    non-string can appear during a race. It must silently no-op rather than
    raise (which would leak into distillation) OR write a garbage row."""
    cursor = _FakeCursor()
    chat_purge.record(_FakeDB(cursor), user_id, chat_id)
    assert cursor.statements == [], f"bad input reached the DB: user={user_id!r} chat={chat_id!r}"


def test_record_swallows_db_errors_and_never_raises():
    """Session-end runs after transport cleanup and MUST NOT take down
    distillation on a transient DB blip."""

    class _Boom:
        @contextlib.contextmanager
        def get_connection(self):
            raise RuntimeError("db down")
            yield  # unreachable

    chat_purge.record(_Boom(), "user-1", "chat-1")  # no exception


def test_purge_at_deletion_reports_no_chats_when_empty():
    cursor = _FakeCursor(rows=[None])
    result = chat_purge.purge_at_deletion(_FakeDB(cursor), "user-with-no-chats")
    assert result == {"tracked": 0, "action": "none", "reason": "no_chats_recorded"}


def test_purge_at_deletion_logs_the_ids_and_reports_them_tracked(caplog):
    """Retention is OFF at the account level (verified 2026-09-03 in the Hume
    dashboard) so there's no REST call to make; the purpose of the call at
    deletion time is to LEAVE a log line naming what would need purging IF
    retention was ever on. That log line has to include the user_id AND the
    chat_ids so a human can complete the sweep from Hume's dashboard."""
    import logging

    cursor = _FakeCursor(rows=[{"hume_chat_ids": ["chat-a", "chat-b", "chat-c"]}])
    with caplog.at_level(logging.WARNING, logger="services.hume.chat_purge"):
        result = chat_purge.purge_at_deletion(_FakeDB(cursor), "user-42")

    assert result == {"tracked": 3, "action": "logged", "reason": "no_api_endpoint"}
    joined = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "user-42" in joined
    for chat_id in ("chat-a", "chat-b", "chat-c"):
        assert chat_id in joined, f"chat_id {chat_id} missing from H4 log line"


def test_purge_at_deletion_swallows_read_errors_and_reports_zero():
    """`delete_account` runs this before the cascade — the docstring's rule
    ("Deletion must not block on a vendor") means a broken read here must
    not raise."""

    class _Boom:
        @contextlib.contextmanager
        def get_connection(self):
            raise RuntimeError("db down")
            yield  # unreachable

    result = chat_purge.purge_at_deletion(_Boom(), "user-99")
    # Empty list from the read failure lands us in the no-chats branch.
    assert result == {"tracked": 0, "action": "none", "reason": "no_chats_recorded"}
