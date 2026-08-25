"""The wardrobe read path across migration states — the branch that shipped broken.

THE REGRESSION THIS PINS. Migration 062 added five predication columns and the wardrobe
SELECT was extended to read them, wrapped in try/except so a database one migration
behind would degrade rather than fail. psycopg2 ABORTS THE TRANSACTION on
UndefinedColumn, so the fallback query inside the except block failed too, and the
wardrobe came back EMPTY rather than degraded.

`eura_mcp.server` does not run migrations — only `api/main.py`'s lifespan does — so the
dev DB never had 062 and every WARM harness run silently became a cold one. Six seeded
`closet_items` rows present, `wardrobe_knowledge` empty, `owns: []` on turn 1. It was
found by a live probe against an un-migrated database, not by the suite: 8,500 tests
passed over it, because the test database HAS the migration.

So these tests drive the branch by MIGRATION STATE rather than by luck of which database
happens to be attached. A fake cursor is the right tool here precisely because the real
one cannot be put into both states in one run.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.memory.session_memory import _sync_load_tier1

WARDROBE_ROW = {
    "text": "white oxford shirt",
    "source": "heard",
    "confidence": 0.6,
    "last_referenced_at": None,
    "brand": None,
}


class _Cursor:
    """Records every SQL it is asked to run and answers by migration state.

    `has_062` drives the catalog probe. `catalog_raises` simulates the probe itself
    failing, which must still leave a usable query rather than no query.
    """

    def __init__(self, *, has_062: bool, catalog_raises: bool = False):
        self.has_062 = has_062
        self.catalog_raises = catalog_raises
        self.executed: list[str] = []
        self._last = ""

    def execute(self, sql, params=None):
        self.executed.append(sql)
        self._last = sql
        if "information_schema" in sql:
            if self.catalog_raises:
                raise RuntimeError("catalog unavailable")
            return
        # THE PRODUCTION FAILURE, REPRODUCED: asking for a column that does not exist.
        if "fit_concern" in sql and not self.has_062:
            raise RuntimeError('column "fit_concern" does not exist')

    def fetchone(self):
        if "information_schema" in self._last:
            return {"exists": 1} if self.has_062 else None
        return None

    def fetchall(self):
        if "FROM closet_items" in self._last:
            return [dict(WARDROBE_ROW)]
        return []


class _Conn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _DB:
    def __init__(self, cursor):
        self._cursor = cursor

    def get_connection(self):
        return _Conn(self._cursor)


def _load(cursor):
    return _sync_load_tier1("u-1", _DB(cursor))


class TestTheWardrobeSurvivesEveryMigrationState:
    def test_a_migrated_database_reads_the_predication_columns(self):
        cur = _Cursor(has_062=True)
        result = _load(cur)
        assert result["wardrobe_knowledge"], "a migrated DB returned no wardrobe"
        assert any("fit_concern" in sql for sql in cur.executed)

    def test_an_unmigrated_database_still_returns_the_wardrobe(self):
        """THE REGRESSION. This is the assertion whose absence let it ship: the rows are
        there, the columns are not, and the user's closet must still reach the prompt."""
        cur = _Cursor(has_062=False)
        result = _load(cur)
        assert result["wardrobe_knowledge"], "an un-migrated DB emptied the closet"
        assert result["wardrobe_knowledge"][0]["text"] == "white oxford shirt"

    def test_an_unmigrated_database_never_asks_for_the_missing_columns(self):
        """The mechanism, not just the outcome. Asking and catching is what aborted the
        transaction; the fix is to not ask. If a future change reintroduces the ask, the
        outcome test above could still pass on a driver that tolerates it — this one
        cannot."""
        cur = _Cursor(has_062=False)
        _load(cur)
        wardrobe_queries = [s for s in cur.executed if "FROM closet_items" in s]
        assert wardrobe_queries, "no wardrobe query ran at all"
        assert not any("fit_concern" in s for s in wardrobe_queries)

    def test_a_failing_catalog_probe_degrades_rather_than_empties(self):
        """If the probe itself cannot run, the safe assumption is the older schema —
        never no query at all."""
        cur = _Cursor(has_062=False, catalog_raises=True)
        result = _load(cur)
        assert result["wardrobe_knowledge"]

    def test_the_degraded_row_shapes_with_the_axes_absent(self):
        """`_shape_wardrobe` reads the predication keys with `.get`. On the degraded path
        they are simply not present, and that must be None rather than a KeyError."""
        cur = _Cursor(has_062=False)
        row = _load(cur)["wardrobe_knowledge"][0]
        assert row["fit_concern"] is None
        assert row["general_dislike"] is False


class TestNoFStringReachesTheWardrobeQuery:
    """CLAUDE.md forbids f-strings in SQL outright. The first version of this code built
    the column list by interpolation — safe in fact, because the value was a literal, and
    exactly the judgement call the rule exists to remove."""

    def test_both_query_shapes_are_literals(self):
        src = (Path(__file__).parent.parent / "services" / "memory" / "session_memory.py").read_text(encoding="utf-8")
        start = src.index("_WARDROBE_SELECT_WITH_PREDICATION")
        end = src.index("wardrobe = cursor.fetchall()", start)
        assert 'f"""' not in src[start:end]
        assert 'f"' not in src[start:end]


class TestThePredicationWriterOnlyNamesAllowedColumns:
    """`apply_predications` builds an UPDATE's assignment list from module constants.
    Also safe by argument, which is where injection post-mortems start."""

    def test_a_stray_key_is_dropped_rather_than_interpolated(self):
        from services.memory.predication import _WRITABLE_COLUMNS

        assert "fit_concern" in _WRITABLE_COLUMNS
        assert "name" not in _WRITABLE_COLUMNS
        assert "user_id" not in _WRITABLE_COLUMNS

    def test_the_allow_list_is_exactly_the_durable_axes(self):
        """Not a hand-maintained second list — derived from the axis tuples, so adding an
        axis cannot leave the guard behind."""
        from services.memory.predication import _FLAG_AXES, _TEXT_AXES, _WRITABLE_COLUMNS

        assert _WRITABLE_COLUMNS == frozenset(_TEXT_AXES) | frozenset(_FLAG_AXES)

    @pytest.mark.parametrize("forbidden", ["stance", "rejection_scope", "shopping_interest"])
    def test_session_scoped_axes_are_not_writable(self, forbidden):
        """The durable/session line, enforced at the writer. `stance` expiring with the
        occasion is CLAUDE.md's never-infer-a-preference-from-an-occasion-request rule."""
        from services.memory.predication import _WRITABLE_COLUMNS

        assert forbidden not in _WRITABLE_COLUMNS
