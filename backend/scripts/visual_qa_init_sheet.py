"""Move the Visual QA sheet onto the current column schema — archive the old tab, start a clean one.

The sheet was rebuilt on 2026-08-03: "Score" and "Vision Read" (the prod scorer, being deleted) and
all ten Call 2 columns are gone; the five reasoner stages, the fork-narrated status, and per-row
model provenance are in. 26 columns, A-Z.

WHY ARCHIVE RATHER THAN OVERWRITE THE HEADER ROW. The existing rows carry the founder's own
judgments (Agree? / What's Wrong / Should Have Said) — the only human-labeled data there is, and the
thing the offline instrument scores against. Rewriting the header above them would leave every old
row silently mislabeled: column H would read "Observation" over Call-2 verdict text. Mislabeled
history is worse than no history, because it still reads as data.

So: the old tab is RENAMED (never deleted, nothing is dropped), and a fresh tab takes the name the
pipeline appends to. VISUAL_QA_SHEET_NAME needs no change and neither does any code.

DRY RUN BY DEFAULT. Prints the plan and exits; pass --confirm to execute.

  python -m scripts.visual_qa_init_sheet --env ../../Mira/backend/.env
  python -m scripts.visual_qa_init_sheet --env ../../Mira/backend/.env --confirm
"""

from __future__ import annotations

import argparse
import datetime
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env")
    ap.add_argument("--confirm", action="store_true", help="actually write; omit for a dry run")
    ap.add_argument("--archive-suffix", default=None, help="default: pre-<today>")
    args = ap.parse_args()

    if args.env:
        from dotenv import load_dotenv

        load_dotenv(args.env)

    from googleapiclient.discovery import build

    from services.visual_qa_service import SHEET_COLUMNS, _google_credentials

    sheet_id = os.getenv("VISUAL_QA_SHEET_ID", "")
    if not sheet_id:
        print("VISUAL_QA_SHEET_ID is not set — nothing to do.")
        return 1
    live_name = os.getenv("VISUAL_QA_SHEET_NAME", "Visual QA")
    suffix = args.archive_suffix or f"pre-{datetime.date.today().isoformat()}"
    archive_name = f"{live_name} ({suffix})"

    service = build("sheets", "v4", credentials=_google_credentials(), cache_discovery=False)
    meta = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
    tabs = {s["properties"]["title"]: s["properties"] for s in meta.get("sheets", [])}

    print(f"spreadsheet : {meta.get('properties', {}).get('title')!r}")
    print(f"tabs        : {', '.join(tabs) or '(none)'}")

    if archive_name in tabs:
        print(f"\nAlready archived to {archive_name!r} — refusing to run twice.")
        print("Pass --archive-suffix to pick a different name if you really mean to.")
        return 1

    existing = tabs.get(live_name)
    rows = existing.get("gridProperties", {}).get("rowCount", 0) if existing else 0

    print("\nPLAN")
    if existing:
        print(f"  1. rename {live_name!r} -> {archive_name!r}   ({rows} rows preserved, nothing deleted)")
        print(f"  2. create a fresh {live_name!r} tab")
    else:
        print(f"  1. (no {live_name!r} tab exists — nothing to archive)")
        print(f"  2. create {live_name!r}")
    print(f"  3. write {len(SHEET_COLUMNS)} headers (A-{chr(ord('A') + len(SHEET_COLUMNS) - 1)}) and freeze row 1")

    if not args.confirm:
        print("\nDRY RUN — nothing written. Re-run with --confirm to execute.")
        return 0

    requests: list[dict] = []
    if existing:
        requests.append(
            {
                "updateSheetProperties": {
                    "properties": {"sheetId": existing["sheetId"], "title": archive_name},
                    "fields": "title",
                }
            }
        )
    requests.append(
        {
            "addSheet": {
                "properties": {
                    "title": live_name,
                    "gridProperties": {"frozenRowCount": 1, "columnCount": max(len(SHEET_COLUMNS), 26)},
                }
            }
        }
    )
    service.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": requests}).execute()

    service.spreadsheets().values().update(
        spreadsheetId=sheet_id,
        range=f"{live_name}!A1",
        valueInputOption="RAW",  # never USER_ENTERED for headers: "Agree?" must stay text
        body={"values": [SHEET_COLUMNS]},
    ).execute()

    print(f"\nDONE. {live_name!r} is live with the new schema.")
    if existing:
        print(f"Old rows are intact in {archive_name!r}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
