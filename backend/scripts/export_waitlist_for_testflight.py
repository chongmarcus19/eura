"""Export landing-page waitlist signups as an App Store Connect tester CSV.

External TestFlight testers are added by EMAIL (board #184), and the people we want are
the ones who already asked: everyone who submitted the form on eura.style, which POSTs to
/waitlist and lands in `waitlist_subscribers`.

App Store Connect's bulk import wants `First Name,Last Name,Email`. The waitlist only
captures an address, so the name columns are written empty — App Store Connect accepts
that and the tester fills their own name in on accept.

Two things this deliberately does NOT do:

  It does not print addresses to the terminal. Counts and a file path only. A waitlist is
  personal data and a scrollback buffer is a bad place for it.

  It does not write inside the repo. The default output is your home directory, because a
  CSV of real email addresses committed by accident is exactly the kind of thing that
  happens once and cannot be undone.

Usage:
    python scripts/export_waitlist_for_testflight.py                    # everything, minus test rows
    python scripts/export_waitlist_for_testflight.py --since 2026-08-27 # only new signups
    python scripts/export_waitlist_for_testflight.py --include-test     # keep example.com etc
    python scripts/export_waitlist_for_testflight.py -o /tmp/batch2.csv
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import psycopg2
from psycopg2.extras import RealDictCursor

from utils.config import DATABASE_URL

# Domains that are never a real tester. Kept as a tuple rather than a regex so that adding
# one is obvious and so the filter can be read at a glance in a review.
TEST_DOMAINS = ("@example.com", "@example.org", "@test.local", "@test.com", "@localhost")


def _is_test_address(email: str) -> bool:
    return any(email.lower().endswith(d) for d in TEST_DOMAINS)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", help="only signups created on or after this date (YYYY-MM-DD)")
    ap.add_argument("--include-test", action="store_true", help="do not filter obvious test addresses")
    ap.add_argument("-o", "--out", help="output path (default: ~/eura-testflight-testers.csv)")
    args = ap.parse_args()

    out = Path(args.out) if args.out else Path.home() / "eura-testflight-testers.csv"

    sql = "SELECT email, created_at FROM waitlist_subscribers"
    params: list = []
    if args.since:
        sql += " WHERE created_at >= %s"
        params.append(args.since)
    sql += " ORDER BY created_at ASC"

    with psycopg2.connect(DATABASE_URL) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(sql, params)
        rows = cur.fetchall()

    total = len(rows)
    seen: set[str] = set()
    keep: list[str] = []
    skipped_test = 0
    skipped_dupe = 0

    for r in rows:
        email = (r["email"] or "").strip()
        if not email:
            continue
        # Case-insensitive dedupe: the form does not normalise, so the same person can be
        # in here twice with different capitalisation, and App Store Connect would reject
        # the duplicate rather than skip it.
        key = email.lower()
        if key in seen:
            skipped_dupe += 1
            continue
        if not args.include_test and _is_test_address(email):
            skipped_test += 1
            continue
        seen.add(key)
        keep.append(email)

    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["First Name", "Last Name", "Email"])
        for email in keep:
            w.writerow(["", "", email])
    os.chmod(out, 0o600)

    print(f"waitlist rows read : {total}" + (f"  (since {args.since})" if args.since else ""))
    print(f"  skipped, test     : {skipped_test}")
    print(f"  skipped, duplicate: {skipped_dupe}")
    print(f"  WRITTEN           : {len(keep)}")
    print(f"\n-> {out}  (chmod 600, outside the repo)")
    print("\nApp Store Connect: TestFlight -> your external group -> Testers -> + -> Import from CSV")
    print("Addresses are not printed here on purpose. Open the file if you need to see them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
