"""Remove synthetic @test.local accounts from whatever DATABASE_URL points at.

WHY THIS EXISTS. eura_mcp/profiles.py:_upsert_user_row seeds test personas as
"{slug}@test.local", and no MCP server in .mcp.json sets its own DATABASE_URL —
so they inherit backend/.env, which points at the production database. Every sim,
sandbox and profile-injection run therefore writes test users into prod. As of
2026-08-26 that was 705 of 788 users.

This is a mop, not a fix. The fix is a separate database for sim/MCP, and then a
guard in _upsert_user_row that refuses to seed against production. Until both of
those land, this will need running again.

SAFETY, in the order it matters:
  - Dry run by default. --execute is required to delete anything.
  - Only ever touches email LIKE '%@test.local'. Never a real address, never a
    NULL email, never example.com or test.com (which are ambiguous — one of the
    real accounts is "gnail.com", plainly a typo of gmail by a human).
  - Skips anything created in the last --min-age-minutes (default 60): a sim may
    be mid-run, and pulling its user out from under it fails the run.
  - Batched, so no single statement holds a long lock on a live database.
  - Prints an orphan check afterwards.

S3: verified on 2026-08-26 that zero test-owned closet_items carry an image_url,
so there are no crops to sweep. If that ever changes, this must call
services.storage.s3_storage.delete_user_objects per user BEFORE the cascade —
see audit F6 for why that ordering is load-bearing.

Usage:
    python scripts/cleanup_test_users.py                # dry run
    python scripts/cleanup_test_users.py --execute      # actually delete
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.storage.closet_db import ClosetDatabase

TEST_EMAIL_PATTERN = "%@test.local"


def _counts(cursor) -> tuple[int, int]:
    cursor.execute("SELECT COUNT(*) AS n FROM users")
    total = cursor.fetchone()["n"]
    cursor.execute("SELECT COUNT(*) AS n FROM users WHERE email LIKE %s", (TEST_EMAIL_PATTERN,))
    return total, cursor.fetchone()["n"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true", help="actually delete (default is a dry run)")
    ap.add_argument("--min-age-minutes", type=int, default=60, help="leave rows younger than this alone")
    ap.add_argument("--batch", type=int, default=100)
    args = ap.parse_args()

    db = ClosetDatabase()

    # SAFETY: print WHICH database we are about to operate on. This is a bulk
    # destructive script and the dry-run counts alone (e.g. "788 users") can look
    # right against dev, prod, or a founder laptop. Read the host/db from
    # DATABASE_URL directly rather than trusting the pool's cached string.
    import os
    from urllib.parse import urlparse

    _url = os.getenv("DATABASE_URL", "")
    if _url:
        _parsed = urlparse(_url)
        _target = f"{_parsed.hostname or '?'}:{_parsed.port or '?'}/{(_parsed.path or '').lstrip('/') or '?'}"
    else:
        _target = f"DB_HOST={os.getenv('DB_HOST', '?')} DB_NAME={os.getenv('DB_NAME', '?')}"
    print(f"target ............... {_target}")

    with db.get_connection() as conn:
        c = conn.cursor()
        total, test_users = _counts(c)
        c.execute(
            "SELECT COUNT(*) AS n FROM users WHERE email LIKE %s AND created_at <= NOW() - (%s * INTERVAL '1 minute')",
            (TEST_EMAIL_PATTERN, args.min_age_minutes),
        )
        eligible = c.fetchone()["n"]

        # Derived from the schema rather than hardcoded, so a new table with a
        # user FK cannot silently fall outside the manifest.
        c.execute(
            """
            SELECT tc.table_name, kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name
            JOIN information_schema.constraint_column_usage ccu ON tc.constraint_name = ccu.constraint_name
            WHERE tc.constraint_type = 'FOREIGN KEY' AND ccu.table_name = 'users'
            ORDER BY tc.table_name
            """
        )
        fks = c.fetchall()

    print(f"users total ......... {total}")
    print(f"  @test.local ....... {test_users}")
    print(f"  eligible .......... {eligible}  (older than {args.min_age_minutes}m)")
    print(f"  kept (too recent) . {test_users - eligible}")

    dependents = 0
    for fk in fks:
        table, col = fk["table_name"], fk["column_name"]
        with db.get_connection() as conn:
            c = conn.cursor()
            try:
                c.execute(
                    f"SELECT COUNT(*) AS n FROM {table} x JOIN users u ON u.user_id = x.{col} WHERE u.email LIKE %s",
                    (TEST_EMAIL_PATTERN,),
                )
                n = c.fetchone()["n"]
            except Exception as e:  # a table the pool user cannot read
                print(f"  {table}.{col}: skipped ({str(e)[:50]})")
                continue
        dependents += n
        if n:
            print(f"  cascades: {table}.{col} ".ljust(46, ".") + f" {n}")
    print(f"  dependent rows .... {dependents}  (direct FKs; CASCADE will chain further)")

    if not args.execute:
        print("\nDRY RUN — nothing deleted. Re-run with --execute to proceed.")
        return 0

    print("\nDELETING...")
    deleted = 0
    while True:
        with db.get_connection() as conn:
            c = conn.cursor()
            c.execute(
                """
                DELETE FROM users WHERE user_id IN (
                    SELECT user_id FROM users
                    WHERE email LIKE %s AND created_at <= NOW() - (%s * INTERVAL '1 minute')
                    LIMIT %s
                )
                """,
                (TEST_EMAIL_PATTERN, args.min_age_minutes, args.batch),
            )
            n = c.rowcount
        if n == 0:
            break
        deleted += n
        print(f"  {deleted}/{eligible}")

    with db.get_connection() as conn:
        c = conn.cursor()
        after_total, after_test = _counts(c)
        c.execute(
            "SELECT COUNT(*) AS n FROM closet_items ci "
            "LEFT JOIN users u ON u.user_id = ci.user_id WHERE u.user_id IS NULL"
        )
        orphans = c.fetchone()["n"]

    print(f"\nremoved {total - after_total} users")
    print(f"users now ........... {after_total}  (@test.local remaining: {after_test})")
    print(f"orphaned closet rows  {orphans}  (should be 0)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
