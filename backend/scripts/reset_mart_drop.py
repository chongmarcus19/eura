"""Clear a user's persisted Mart drop so their next app-open rebuilds it.

The feed is a STABLE DROP: once built it is served verbatim from `users.mart_state` and never
rebuilds per open (CD #294). There is no regen endpoint until Slice 2, so after changing the
look set / engine config you need this to see a fresh drop on the phone.

Clears ONLY `users.mart_state` (the drop + the feedback ledger). Nothing else is touched.
The next `GET /mart/feed` returns `building: true` and rebuilds in the background (~60s).

    cd backend && source venv/bin/activate
    python scripts/reset_mart_drop.py --email you@example.com
    python scripts/reset_mart_drop.py --user-id <uuid>
    python scripts/reset_mart_drop.py --email you@example.com --dry-run
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

from services.storage.closet_db import ClosetDatabase  # noqa: E402  (env must load first)


def main() -> int:
    ap = argparse.ArgumentParser(description="Clear users.mart_state so the next open rebuilds the drop.")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--email", help="look the user up by email")
    g.add_argument("--user-id", help="the user's UUID")
    ap.add_argument("--dry-run", action="store_true", help="report what would change, write nothing")
    args = ap.parse_args()

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cur = conn.cursor()
        if args.email:
            cur.execute("SELECT user_id, email FROM users WHERE email = %s", (args.email,))
        else:
            cur.execute("SELECT user_id, email FROM users WHERE user_id = %s", (args.user_id,))
        row = cur.fetchone()
        if not row:
            print("No such user.")
            return 1

        user_id = str(row["user_id"])
        cur.execute("SELECT mart_state IS NOT NULL AS has_drop FROM users WHERE user_id = %s", (user_id,))
        has_drop = bool((cur.fetchone() or {}).get("has_drop"))
        print(f"user={user_id[:8]}… email={row.get('email')} stored_drop={has_drop}")

        if not has_drop:
            print("Nothing to clear — the next open would build a drop anyway.")
            return 0
        if args.dry_run:
            print("[dry-run] would set users.mart_state = NULL")
            return 0

        cur.execute("UPDATE users SET mart_state = NULL WHERE user_id = %s", (user_id,))
        if cur.rowcount == 0:
            print("UPDATE matched no row — nothing cleared.")
            return 1

    print("Cleared. Next GET /mart/feed returns building:true and rebuilds (~60s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
