"""Guard for eura_mcp.profiles._write_owned.

Regression guard for audit #1: the buildloop persona seeder INSERTed owned items into
closet_items WITHOUT `category`, which is NOT NULL — crashing the whole seed transaction. This
was never caught because the selftest that exercises it isn't pytest-collected (needs a DB). This
test fakes the cursor and proves `category` is now supplied and non-null.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from eura_mcp.profiles import _write_owned


class _FakeCursor:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params):
        self.calls.append((sql, params))


def test_write_owned_supplies_non_null_category():
    cur = _FakeCursor()
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", ["oxford shirt", "chelsea boots"])
    assert len(cur.calls) == 2
    for sql, params in cur.calls:
        assert "category" in sql  # column present in the INSERT
        # params: (user_uuid, name, category, subcategory, semantic_data_json)
        assert params[2], "category must be non-null (closet_items.category is NOT NULL)"


def test_write_owned_skips_empty_and_none_owns():
    cur = _FakeCursor()
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", None)
    _write_owned(cur, "00000000-0000-0000-0000-000000000001", ["", None])
    assert cur.calls == []
