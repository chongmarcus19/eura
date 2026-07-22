"""Build the live column universe by replaying DDL in application order.

`schema.sql` is no longer canonical on its own (CLAUDE.md says so, and the
migrations bear it out: 044-051 DROP tables and columns the base schema still
declares). So the catalog replays the base schema first, then every migration in
the order `api/main.py` runs them, applying ADD/DROP/RENAME as it goes. A column
dropped by migration 045 must not show up in the model as dead weight — it isn't
weight at all, it's gone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# CREATE TABLE [IF NOT EXISTS] name ( ... );
_CREATE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_][\w.]*)\s*\((.*?)\n\s*\)\s*;",
    re.IGNORECASE | re.DOTALL,
)
_DROP_TABLE_RE = re.compile(r"DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?([A-Za-z_][\w.]*)", re.IGNORECASE)
_ALTER_RE = re.compile(r"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?([A-Za-z_][\w.]*)\s+(.*?);", re.IGNORECASE | re.DOTALL)
_ADD_COL_RE = re.compile(r"ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_]\w*)", re.IGNORECASE)
_DROP_COL_RE = re.compile(r"DROP\s+COLUMN\s+(?:IF\s+EXISTS\s+)?([A-Za-z_]\w*)", re.IGNORECASE)
_RENAME_COL_RE = re.compile(r"RENAME\s+COLUMN\s+([A-Za-z_]\w*)\s+TO\s+([A-Za-z_]\w*)", re.IGNORECASE)

# Lines inside CREATE TABLE (...) that are constraints, not columns.
_CONSTRAINT_WORDS = {
    "primary",
    "foreign",
    "unique",
    "check",
    "constraint",
    "exclude",
    "like",
}


@dataclass
class Table:
    name: str
    columns: dict[str, str] = field(default_factory=dict)  # column -> defined_in
    defined_in: str = ""
    dropped: bool = False
    # Columns the DATABASE fills in: PRIMARY KEY, SERIAL, or DEFAULT. Application
    # code not writing these is normal, so they must never be reported as
    # phantoms — that noise would drown the real ones.
    db_managed: set[str] = field(default_factory=set)


def _strip_sql_comments(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", "", sql)
    return re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)


def _split_top_level(body: str) -> list[str]:
    """Split a CREATE TABLE body on commas that aren't inside parentheses."""
    parts, depth, buf = [], 0, []
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return parts


def _columns_from_body(body: str) -> list[tuple[str, bool]]:
    """Return (column, db_managed) for each real column in a CREATE TABLE body."""
    cols = []
    for part in _split_top_level(body):
        part = part.strip()
        if not part:
            continue
        first = part.split()[0].strip('"').lower()
        if first in _CONSTRAINT_WORDS:
            continue
        if re.match(r"^[A-Za-z_]\w*$", first):
            rest = part[len(first) :].upper()
            managed = bool(re.search(r"\bDEFAULT\b|\bPRIMARY\s+KEY\b|\bSERIAL\b|\bGENERATED\b", rest))
            cols.append((first, managed))
    return cols


def _apply(sql: str, origin: str, tables: dict[str, Table]) -> None:
    sql = _strip_sql_comments(sql)

    for m in _CREATE_RE.finditer(sql):
        name = m.group(1).lower()
        tbl = tables.setdefault(name, Table(name=name, defined_in=origin))
        tbl.dropped = False
        if not tbl.defined_in:
            tbl.defined_in = origin
        for col, managed in _columns_from_body(m.group(2)):
            tbl.columns.setdefault(col, origin)
            if managed:
                tbl.db_managed.add(col)

    for m in _ALTER_RE.finditer(sql):
        name = m.group(1).lower()
        rest = m.group(2)
        tbl = tables.setdefault(name, Table(name=name, defined_in=origin))
        for col in _ADD_COL_RE.findall(rest):
            tbl.columns.setdefault(col.lower(), origin)
            after = rest[rest.upper().find(col.upper()) + len(col) :].upper()
            if re.match(r"^[^,;]*\b(DEFAULT|PRIMARY\s+KEY|SERIAL|GENERATED)\b", after):
                tbl.db_managed.add(col.lower())
        for col in _DROP_COL_RE.findall(rest):
            tbl.columns.pop(col.lower(), None)
            tbl.db_managed.discard(col.lower())
        for old, new in _RENAME_COL_RE.findall(rest):
            tbl.columns.pop(old.lower(), None)
            tbl.columns.setdefault(new.lower(), origin)

    for m in _DROP_TABLE_RE.finditer(sql):
        name = m.group(1).lower()
        if name in tables:
            tables[name].dropped = True
            tables[name].columns.clear()


def _migration_order(backend: Path) -> list[Path]:
    """The order `api/main.py` actually runs migrations, not lexical order.

    Reading the list out of main.py rather than globbing means a migration that
    was written but never registered shows up as absent from the catalog — which
    is itself a real finding, and one a glob would hide.
    """
    main_py = backend / "api" / "main.py"
    names: list[str] = []
    if main_py.exists():
        text = main_py.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"migration_files\s*=\s*\[(.*?)\]", text, re.DOTALL)
        if m:
            names = re.findall(r"[\"']([\w./-]+\.sql)[\"']", m.group(1))
    mig_dir = backend / "migrations"
    ordered = [mig_dir / n for n in names if (mig_dir / n).exists()]
    seen = {p.name for p in ordered}
    # Anything on disk but unregistered still goes last, so the catalog reflects
    # a DB where someone ran it by hand. Flagged separately by unregistered().
    ordered += sorted(p for p in mig_dir.glob("*.sql") if p.name not in seen)
    return ordered


def unregistered_migrations(backend: Path) -> list[str]:
    main_py = backend / "api" / "main.py"
    if not main_py.exists():
        return []
    text = main_py.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"migration_files\s*=\s*\[(.*?)\]", text, re.DOTALL)
    registered = set(re.findall(r"[\"']([\w./-]+\.sql)[\"']", m.group(1))) if m else set()
    return sorted(p.name for p in (backend / "migrations").glob("*.sql") if p.name not in registered)


def build_catalog(backend: Path, registered_only: bool = False) -> dict[str, Table]:
    """Return {table_name: Table} for the schema as it stands after migrations.

    `registered_only=True` replays ONLY what `api/main.py` actually runs, which
    is what a freshly created database ends up with. The difference between that
    and the default is precisely the Pinterest bug: `003_pinterest_taste_profile`
    sat on disk unregistered, so its three tables existed on every machine
    someone had applied it to by hand and on no fresh database at all. The
    default catalog includes unregistered files because it is describing the
    databases we actually have; this flag describes the one a deploy builds.
    """
    tables: dict[str, Table] = {}
    base = backend / "services" / "storage" / "schema.sql"
    if base.exists():
        _apply(base.read_text(encoding="utf-8", errors="replace"), "services/storage/schema.sql", tables)

    skip = set(unregistered_migrations(backend)) if registered_only else set()
    for path in _migration_order(backend):
        if path.name in skip:
            continue
        _apply(
            path.read_text(encoding="utf-8", errors="replace"),
            f"migrations/{path.name}",
            tables,
        )
    return {name: t for name, t in tables.items() if not t.dropped and t.columns}


def column_owner(catalog: dict[str, Table], column: str, candidates: set[str]) -> set[str]:
    """Which of `candidates` actually has a column by this name."""
    return {t for t in candidates if t in catalog and column in catalog[t].columns}
