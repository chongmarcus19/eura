"""Backfill `session_activity` from the sessions that predate migration 071.

WHY A SCRIPT AND NOT PART OF THE MIGRATION. The backfill has to GUESS `modality`:
nothing before 071 recorded it, and `raw_session_logs` cannot tell voice from text.
A migration that guesses is a migration that lies to whoever reads it later — the
schema history should say what was true, and a guess belongs somewhere a human ran
on purpose. It also means the guess can be revisited without a schema change.

WHAT IS DERIVED vs GUESSED:
  - session_id, user_id, started_at (MIN), last_turn_at (MAX), turn_count (COUNT)
    are DERIVED from raw_session_logs. These are facts.
  - modality is GUESSED as 'voice'. Prod traffic in this window was the Hume path;
    it is right for most rows and unverifiable for the rest. Any modality split
    covering weeks before 071 is therefore wrong, and docs/analytics/retention.sql
    says so. Cohort membership — the thing the metric actually needs — is unaffected.
  - ended_at is left NULL, which is honest: these sessions closed however they
    closed and nothing recorded it. Use last_turn_at for duration.

TWO INDEPENDENT HALVES, both idempotent (ON CONFLICT DO NOTHING), because they
became runnable at different times:

  --sessions    needs migration 071. Run now.
  --milestones  needs migration 073 (user_milestones), which lands with Tier 3.
                Seeds `first_real_turn` for existing users. Without it that
                milestone fires on each existing user's NEXT session after
                deployment and the funnel reads first_real_turn higher than the
                signups in that cohort — an artifact that looks like a funnel bug.
                Unlike modality this is a DERIVATION, not a guess: a row in
                raw_session_logs IS a real turn.

Neither half touches a row that already exists, so re-running is safe and reports 0.

Usage:
    cd backend && .venv311/bin/python scripts/backfill_session_activity.py --sessions
    cd backend && .venv311/bin/python scripts/backfill_session_activity.py --milestones
    cd backend && .venv311/bin/python scripts/backfill_session_activity.py --all --dry-run
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from services.storage.closet_db import ClosetDatabase


def _table_exists(cursor, name: str) -> bool:
    cursor.execute("SELECT to_regclass(%s) AS t", (f"public.{name}",))
    return cursor.fetchone()["t"] is not None


def backfill_sessions(dry_run: bool) -> int:
    """One session_activity row per distinct session in raw_session_logs."""
    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        if not _table_exists(cursor, "session_activity"):
            print("  session_activity does not exist — apply migration 071 first. Skipped.")
            return 0

        # Scoped to sessions whose user still exists: the FK would reject the rest,
        # and a deleted account's sessions are not ours to resurrect.
        select = """
            SELECT r.session_id,
                   r.user_id,
                   MIN(r.timestamp) AS started_at,
                   MAX(r.timestamp) AS last_turn_at,
                   COUNT(*)         AS turn_count
            FROM raw_session_logs r
            JOIN users u ON u.user_id = r.user_id
            WHERE r.session_id IS NOT NULL
            GROUP BY r.session_id, r.user_id
        """
        if dry_run:
            cursor.execute(f"""
                SELECT COUNT(*) AS n FROM ({select}) s
                WHERE NOT EXISTS (
                    SELECT 1 FROM session_activity a WHERE a.session_id = s.session_id
                )
            """)
            n = int(cursor.fetchone()["n"])
            print(f"  would insert {n} session_activity row(s)")
            return n

        cursor.execute(f"""
            INSERT INTO session_activity
                (session_id, user_id, modality, started_at, last_turn_at, turn_count)
            SELECT session_id, user_id, 'voice', started_at, last_turn_at, turn_count
            FROM ({select}) s
            ON CONFLICT (session_id) DO NOTHING
        """)
        wrote = cursor.rowcount or 0
        print(f"  inserted {wrote} session_activity row(s) (modality='voice' is a GUESS)")
        return wrote


def backfill_milestones(dry_run: bool) -> int:
    """Seed `first_real_turn` so the milestone isn't re-dated for existing users."""
    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        if not _table_exists(cursor, "user_milestones"):
            print("  user_milestones does not exist yet — lands with Tier 3 (migration 073). Skipped.")
            return 0

        select = """
            SELECT r.user_id, MIN(r.timestamp) AS first_at
            FROM raw_session_logs r
            JOIN users u ON u.user_id = r.user_id
            GROUP BY r.user_id
        """
        if dry_run:
            cursor.execute(f"""
                SELECT COUNT(*) AS n FROM ({select}) s
                WHERE NOT EXISTS (
                    SELECT 1 FROM user_milestones m
                    WHERE m.user_id = s.user_id AND m.milestone = 'first_real_turn'
                )
            """)
            n = int(cursor.fetchone()["n"])
            print(f"  would insert {n} first_real_turn milestone(s)")
            return n

        cursor.execute(f"""
            INSERT INTO user_milestones (user_id, milestone, first_at)
            SELECT user_id, 'first_real_turn', first_at FROM ({select}) s
            ON CONFLICT DO NOTHING
        """)
        wrote = cursor.rowcount or 0
        print(f"  inserted {wrote} first_real_turn milestone(s)")
        return wrote


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sessions", action="store_true", help="backfill session_activity (needs migration 071)")
    parser.add_argument("--milestones", action="store_true", help="seed first_real_turn (needs migration 073)")
    parser.add_argument("--all", action="store_true", help="both halves")
    parser.add_argument("--dry-run", action="store_true", help="count what would be written, write nothing")
    args = parser.parse_args()

    if not (args.sessions or args.milestones or args.all):
        parser.error("pick at least one of --sessions / --milestones / --all")

    if args.sessions or args.all:
        print("session_activity:")
        backfill_sessions(args.dry_run)
    if args.milestones or args.all:
        print("user_milestones:")
        backfill_milestones(args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
