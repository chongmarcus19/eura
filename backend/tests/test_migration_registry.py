"""The migration registry and the migrations directory must agree.

WHY THIS EXISTS
`003_pinterest_taste_profile.sql` sat on disk, unregistered, for months. It
creates `pinterest_connections`, `pinterest_board_scans` and `style_signals`;
nothing else creates them; and `api/routes/pinterest.py` reads and writes all
three. Production was fine only because someone had applied it by hand — a
freshly built database would have come up with no Pinterest schema at all and
every Pinterest route failing on "relation does not exist". The kind of bug that
stays invisible until a disaster-recovery rebuild, which is the worst possible
moment to find it.

The cause was a NUMBER COLLISION: two files begin `003_`, and the registry lists
the other one. Registering the file fixes today; this test is what stops the next
one. A migration that is deliberately not registered has to say so out loud.
"""

from __future__ import annotations

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = BACKEND / "migrations"
MAIN_PY = BACKEND / "api" / "main.py"


# A migration on disk that is deliberately NOT run by the app. Add an entry only
# with a reason — an empty allowlist is the healthy state, and every addition is
# a claim that a fresh database is correct without that file.
INTENTIONALLY_UNREGISTERED: dict[str, str] = {}

# Registered but not on disk. The runner tolerates this by design — see the
# `migration_path.exists()` guard — because a migration is sometimes listed in
# one PR and its .sql lands in another. Entries here are historical: applied to
# every environment long ago and the files since removed.
KNOWN_ABSENT: dict[str, str] = {
    "002_add_ai_quality_tracking.sql": "file removed; applied everywhere before deletion",
    "024_add_image_urls.sql": "file removed; applied everywhere before deletion",
}


def _registered() -> list[str]:
    """The migration_files list as api/main.py actually declares it."""
    text = MAIN_PY.read_text(encoding="utf-8")
    match = re.search(r"migration_files\s*=\s*\[(.*?)\]", text, re.DOTALL)
    assert match, "could not find the migration_files list in api/main.py"
    return re.findall(r"[\"']([\w./-]+\.sql)[\"']", match.group(1))


def _on_disk() -> list[str]:
    return sorted(p.name for p in MIGRATIONS_DIR.glob("*.sql"))


def test_every_migration_on_disk_is_registered_or_explicitly_skipped():
    """The guard. A new .sql file that nobody wires up fails the build.

    This is the assertion that would have caught 003_pinterest_taste_profile
    the day it was added.
    """
    registered = set(_registered())
    unaccounted = [name for name in _on_disk() if name not in registered and name not in INTENTIONALLY_UNREGISTERED]
    assert not unaccounted, (
        "these migration files exist but api/main.py never runs them, so a fresh "
        f"database will not get them: {unaccounted}. Either add them to "
        "migration_files, or add them to INTENTIONALLY_UNREGISTERED with a reason."
    )


def test_registered_migrations_missing_from_disk_are_acknowledged():
    """The other direction: the registry should not list phantoms silently.

    Not a hard error for the runner — it skips absent files on purpose — but an
    unacknowledged entry means either a deleted file or a typo, and a typo'd
    entry silently does nothing.
    """
    on_disk = set(_on_disk())
    missing = [name for name in _registered() if name not in on_disk and name not in KNOWN_ABSENT]
    assert not missing, (
        f"api/main.py lists migrations with no file: {missing}. If the file was "
        "deleted on purpose, add it to KNOWN_ABSENT with a reason; if it is a "
        "typo, the entry is doing nothing at all."
    )


def test_pinterest_schema_migrations_are_registered_and_ordered():
    """Pin the specific fix so it cannot silently regress.

    003 creates pinterest_connections; 004 adds columns to it. Registered but
    out of order would fail on a fresh database.
    """
    registered = _registered()
    assert "003_pinterest_taste_profile.sql" in registered
    assert "004_mira_board.sql" in registered
    assert registered.index("003_pinterest_taste_profile.sql") < registered.index("004_mira_board.sql"), (
        "004 alters the table 003 creates, so it must run after it"
    )


def test_the_pinterest_tables_have_no_other_creator():
    """The reason registration matters rather than being tidiness.

    If schema.sql created these too, the unregistered migration would be
    harmless. It does not, so 003 is the only thing standing between a fresh
    database and a broken Pinterest integration. If that ever changes, this test
    should be revisited rather than deleted.
    """
    schema = (BACKEND / "services" / "storage" / "schema.sql").read_text(encoding="utf-8")
    for table in ("pinterest_connections", "pinterest_board_scans", "style_signals"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" not in schema, (
            f"schema.sql now creates {table}; the 003 registration may be redundant "
            "and this test's premise needs rechecking"
        )
        body = (MIGRATIONS_DIR / "003_pinterest_taste_profile.sql").read_text(encoding="utf-8")
        assert f"CREATE TABLE IF NOT EXISTS {table}" in body


def test_newly_registered_migrations_are_idempotent():
    """They will run against databases that already have the objects.

    Registering a non-idempotent migration would turn a no-op into an outage on
    the next deploy, so this checks the property rather than trusting the review.
    """
    for name in ("003_pinterest_taste_profile.sql", "004_mira_board.sql"):
        body = (MIGRATIONS_DIR / name).read_text(encoding="utf-8")
        creates = re.findall(r"CREATE\s+(TABLE|INDEX)\s+(?!IF\s+NOT\s+EXISTS)", body, re.IGNORECASE)
        assert not creates, f"{name} has a CREATE without IF NOT EXISTS: {creates}"
        adds = re.findall(r"ADD\s+COLUMN\s+(?!IF\s+NOT\s+EXISTS)", body, re.IGNORECASE)
        assert not adds, f"{name} has an ADD COLUMN without IF NOT EXISTS"


def test_user_foreign_keys_reference_the_real_primary_key():
    """A migration must target users.user_id, not a conventional-but-absent users.id."""
    invalid: list[str] = []
    for migration in MIGRATIONS_DIR.glob("*.sql"):
        body = migration.read_text(encoding="utf-8")
        if re.search(r"REFERENCES\s+users\s*\(\s*id\s*\)", body, re.IGNORECASE):
            invalid.append(migration.name)

    assert not invalid, f"user foreign keys must reference users(user_id), not users(id): {sorted(invalid)}"
