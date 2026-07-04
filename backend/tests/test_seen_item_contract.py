"""Contract test: every SeenItem field maps 1:1 to a real (or D1-planned) closet_items column.

This is the guard against the column-drift bug CLASS — the kind that left `cv_gate.py`
querying non-existent `embedding`/`description` columns and `handlers/__init__.py:31`
selecting `image_url`/`display_image_url` before they existed. It does NOT inspect those raw
SQL strings (they never touch SeenItem); it locks the SeenItem→column mapping so NEW
seen-items code can't drift.

It reads the LIVE schema: `closet_items` columns from `services/storage/schema.sql` plus any
`ALTER TABLE closet_items ADD COLUMN` in `migrations/*.sql`, and falls back to the declared
D1 add-only list (`SeenItem.D1_ADDED_COLUMNS`) only while Marcus's migration is pending. When
that migration lands, a name-drift guard requires it to use the canonical D1 names (#9/#266).

Run:  cd backend && pytest tests/test_seen_item_contract.py -q
"""

from __future__ import annotations

import dataclasses
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from services.closet.seen_item import D1_ADDED_COLUMNS, EMBED_DIM, SeenItem

BACKEND = Path(__file__).parent.parent
SCHEMA_SQL = (BACKEND / "services" / "storage" / "schema.sql").read_text(encoding="utf-8", errors="ignore")
MIGRATIONS_DIR = BACKEND / "migrations"

_CONSTRAINT_KEYWORDS = {"constraint", "primary", "foreign", "check", "unique", "like", "exclude"}


def _split_top_level(body: str) -> list[str]:
    """Split a CREATE TABLE body on commas that are NOT inside parentheses."""
    out: list[str] = []
    depth = 0
    cur: list[str] = []
    for ch in body:
        if ch == "(":
            depth += 1
            cur.append(ch)
        elif ch == ")":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur))
    return out


def _closet_items_columns(schema_sql: str) -> set[str]:
    """Column names declared in the `closet_items` CREATE TABLE."""
    m = re.search(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?closet_items\s*\(", schema_sql, re.I)
    assert m, "closet_items CREATE TABLE not found in schema.sql"
    depth = 1
    i = m.end()
    start = i
    while i < len(schema_sql) and depth > 0:
        if schema_sql[i] == "(":
            depth += 1
        elif schema_sql[i] == ")":
            depth -= 1
        i += 1
    body = schema_sql[start : i - 1]
    body = re.sub(r"--[^\n]*", "", body)  # strip SQL line-comments so they don't shadow columns

    cols: set[str] = set()
    for seg in _split_top_level(body):
        seg = seg.strip()
        if not seg:
            continue
        first = seg.split()[0].strip('"').lower()
        if first in _CONSTRAINT_KEYWORDS:
            continue
        cols.add(first)
    return cols


def _migration_added_columns(migrations_dir: Path) -> set[str]:
    """Column names added to closet_items by any `ALTER TABLE closet_items ADD COLUMN`."""
    added: set[str] = set()
    if not migrations_dir.exists():
        return added
    pattern = re.compile(r"ALTER\s+TABLE\s+closet_items\s+ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)", re.I)
    for p in sorted(migrations_dir.glob("*.sql")):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for match in pattern.finditer(txt):
            added.add(match.group(1).lower())
    return added


def _live_columns() -> set[str]:
    return _closet_items_columns(SCHEMA_SQL) | _migration_added_columns(MIGRATIONS_DIR)


def _seen_item_fields() -> set[str]:
    return {f.name for f in dataclasses.fields(SeenItem)}


def test_every_seen_item_field_maps_to_a_column():
    """No SeenItem field may exist without a real-or-planned closet_items column."""
    allowed = _live_columns() | set(D1_ADDED_COLUMNS)
    unmapped = _seen_item_fields() - allowed
    assert not unmapped, f"SeenItem fields with no closet_items column: {sorted(unmapped)}"


def test_reused_columns_are_live_today():
    """The columns SeenItem REUSES (everything but the D1 add-only set) must exist now."""
    live = _live_columns()
    reused = _seen_item_fields() - set(D1_ADDED_COLUMNS)
    missing = reused - live
    assert not missing, f"SeenItem reuses columns absent from the live schema: {sorted(missing)}"


def test_d1_migration_uses_canonical_names_once_landed():
    """Name-drift guard (#9/#266): when the D1 migration lands (adds source + confidence),
    it MUST use the canonical D1 names — else a renamed column (e.g. last_referenced vs
    last_referenced_at) would silently leave SeenItem passing against the stale fallback."""
    migration_added = _migration_added_columns(MIGRATIONS_DIR)
    if not {"source", "confidence"} <= migration_added:
        pytest.skip("D1 migration not landed yet (founder-lane); fallback list in force")
    missing = set(D1_ADDED_COLUMNS) - _live_columns()
    assert not missing, f"D1 migration landed but drifted from canonical names; missing: {sorted(missing)}"


def test_embedding_dim_and_vector_columns():
    """SeenItem embeddings are 512-dim and the schema's vector columns agree."""
    assert EMBED_DIM == 512
    assert re.search(r"image_embedding\s+vector\(512\)", SCHEMA_SQL, re.I), "image_embedding not vector(512)"
    assert re.search(r"text_embedding\s+vector\(512\)", SCHEMA_SQL, re.I), "text_embedding not vector(512)"


def test_image_url_columns_present_after_d1():
    """The D1 migration adds BOTH url columns, fully resolving the handlers/__init__.py:31
    select-drift. Skipped while pending; asserts once the migration lands (D5-PR checkpoint)."""
    live = _live_columns()
    if not {"image_url", "display_image_url"} <= live:
        pytest.skip("D1 image_url/display_image_url not migrated yet (founder-lane)")
    assert {"image_url", "display_image_url"} <= live
