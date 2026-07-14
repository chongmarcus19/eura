"""Wave 3 item ③ — the conversation-derived signal pipe into the mart feed.

`DbProfileReader.read_preferences` used to return `[]` (unwired). It now reads
`distilled_sessions.preference_facts` + POSITIVE `taste_signals` into the feed's positive
preferences lane, and routes NEGATIVE `taste_signals` into `read_rejections`. Pipe only —
routing is by `taste_signals`' explicit `direction` field, no scoring/weighting (#327).

Offline/fake-based: a fake DB serves both the distilled_sessions read (get_connection) and the
user_style_dna read (get_user_style_preferences).
"""

from __future__ import annotations

import json

from services.closet.profile import DISTILLED_SESSION_WINDOW, DbProfileReader


class _FakeCursor:
    def __init__(self, rows):
        self._rows = rows
        self.executed: list[tuple] = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self._cursor


class _FakeDB:
    """Serves the distilled_sessions read AND the user_style_dna read the two methods make."""

    def __init__(self, distilled_rows=None, style_row=None, *, raise_on_connect=False):
        self.cursor = _FakeCursor(distilled_rows or [])
        self._style = style_row
        self._raise = raise_on_connect

    def get_connection(self):
        if self._raise:
            raise RuntimeError("db down")
        return _FakeConn(self.cursor)

    def get_user_style_preferences(self, user_id):
        return self._style


def _rows(*rows):
    return list(rows)


def test_read_preferences_pipes_facts_and_positive_signals():
    db = _FakeDB(
        distilled_rows=_rows(
            {
                "preference_facts": ["I prefer loose fits", "I always feel overdressed at work"],
                "taste_signals": [
                    {"signal": "prefers tailored jackets", "direction": "positive"},
                    {"signal": "dislikes oversized tops", "direction": "negative"},
                ],
            }
        )
    )
    prefs = DbProfileReader(db=db).read_preferences("u1")
    assert "I prefer loose fits" in prefs
    assert "I always feel overdressed at work" in prefs
    assert "prefers tailored jackets" in prefs
    # The negative signal must NOT reach the positive lane.
    assert "dislikes oversized tops" not in prefs


def test_negative_signals_route_to_rejections():
    db = _FakeDB(
        distilled_rows=_rows(
            {
                "preference_facts": [],
                "taste_signals": [
                    {"signal": "dislikes oversized tops", "direction": "negative"},
                    {"signal": "declined boots", "direction": "negative", "reason": "not feeling it"},
                    {"signal": "prefers navy", "direction": "positive"},
                ],
            }
        ),
        style_row={"dislikes_constraints": {"items": ["cargo pants"]}, "color_preferences": {}},
    )
    reader = DbProfileReader(db=db)
    rejections = reader.read_rejections("u1")
    # Style-DNA dislike + BOTH negative signals land in rejections; the positive one does not.
    assert "cargo pants" in rejections
    assert "dislikes oversized tops" in rejections
    assert "declined boots" in rejections
    assert "prefers navy" not in rejections


def test_read_preferences_dedups_across_sessions_case_insensitively():
    db = _FakeDB(
        distilled_rows=_rows(
            {"preference_facts": ["I prefer loose fits"], "taste_signals": []},
            {"preference_facts": ["i prefer loose fits"], "taste_signals": []},
        )
    )
    prefs = DbProfileReader(db=db).read_preferences("u1")
    assert prefs == ["I prefer loose fits"]  # first-seen casing wins, no dup


def test_query_uses_window_and_recency_order():
    db = _FakeDB(distilled_rows=_rows())
    DbProfileReader(db=db).read_preferences("u1")
    sql, params = db.cursor.executed[0]
    assert "distilled_sessions" in sql
    assert "ORDER BY distilled_at DESC" in sql
    assert "LIMIT" in sql
    assert params == ("u1", DISTILLED_SESSION_WINDOW)


def test_taste_signals_and_facts_as_json_strings_are_parsed():
    # Defensive: if JSONB ever arrives as an unparsed string, the pipe still reads it.
    db = _FakeDB(
        distilled_rows=_rows(
            {
                "preference_facts": json.dumps(["I hate skinny jeans"]),
                "taste_signals": json.dumps([{"signal": "prefers wide leg", "direction": "positive"}]),
            }
        )
    )
    prefs = DbProfileReader(db=db).read_preferences("u1")
    assert "I hate skinny jeans" in prefs
    assert "prefers wide leg" in prefs


def test_signal_read_error_degrades_gracefully():
    # A dead distilled read must not fail the feed: preferences empty, rejections keep style dislikes.
    db = _FakeDB(
        raise_on_connect=True,
        style_row={"dislikes_constraints": {"attributes": ["distressed"]}, "color_preferences": {}},
    )
    reader = DbProfileReader(db=db)
    assert reader.read_preferences("u1") == []
    assert reader.read_rejections("u1") == ["distressed"]


def test_blank_and_malformed_signals_are_skipped():
    db = _FakeDB(
        distilled_rows=_rows(
            {
                "preference_facts": ["  ", "real fact", 42, None],
                "taste_signals": [
                    {"signal": "   ", "direction": "positive"},  # blank -> skip
                    "not-a-dict",  # skip
                    {"direction": "positive"},  # no signal -> skip
                    {"signal": "prefers earth tones", "direction": ""},  # empty dir -> positive
                ],
            }
        )
    )
    prefs = DbProfileReader(db=db).read_preferences("u1")
    assert "real fact" in prefs
    assert "prefers earth tones" in prefs
    assert "  " not in prefs and "" not in prefs
    assert 42 not in prefs
