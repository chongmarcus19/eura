"""Read the Visual QA labeled set (Sheet rows + Drive photos) for the offline instrument.

The Visual QA pipeline is WRITE-ONLY (it appends rows). This is the READ side the instrument
needs. It reuses the exact Google auth seams already in services/visual_qa_service.py:
  - Sheets via the service account (`_google_credentials`, spreadsheets scope reads).
  - Drive photos via the mira-account OAuth creds (`_drive_oauth_credentials`, drive.file scope —
    reads back files the pipeline itself created).

The Sheet has no session_id / turn_index (those are the artifact's persistence key), so we
synthesize a stable session_id per row and turn_index=0. If Google is not configured, callers
fall back to a local photo folder (iter_local_folder) — "don't block on volume" (kickoff).
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# Call-2 label columns (0-based) — from services/visual_qa_service.SHEET_COLUMNS. verbatim order.
_LABEL_COLUMNS: dict[str, int] = {
    "verdict": 8,
    "what_breaks": 9,
    "fix": 10,
    "execution_score": 11,
    "read_confidence": 12,
    "direction_read": 13,
    "whats_carrying_it": 14,
    "occasion_read": 15,
    "taste_directions": 16,
    "proportion_note": 17,
    # founder review S-W
    "founder_pre_verdict": 18,
    "founder_agree": 19,
    "founder_whats_wrong": 20,
    "founder_should_have_said": 21,
    "founder_fix_destination": 22,
}
_COL_DATE = 0
_COL_SENDER = 1
_COL_IMAGE = 2
_COL_SENDER_NOTE = 3

_DRIVE_FILE_ID = re.compile(r"/d/([^/]+)")


@dataclass
class LabeledRow:
    """One labeled photo: the input for a phase run + the founder labels to score against."""

    session_id: str
    turn_index: int
    image_ref: str | None  # Drive webViewLink or local path
    utterance: str | None  # the sender note (col D) — what the user said with the photo
    image_bytes: bytes | None = None
    labels: dict[str, str] = field(default_factory=dict)

    @property
    def occasion(self) -> str | None:
        # The sheet has no explicit occasion column; the founders' guidance is to put occasion
        # in the MMS text. We do not parse it heuristically here — leave None so B emits the
        # conditional floor map, and let a later step supply occasion if desired.
        return None


def _cell(row: list[str], idx: int) -> str:
    return row[idx].strip() if idx < len(row) and row[idx] is not None else ""


def _stable_session_id(row: list[str], rownum: int) -> str:
    link = _cell(row, _COL_IMAGE)
    m = _DRIVE_FILE_ID.search(link)
    if m:
        return f"vqa-{m.group(1)}"
    sender = _cell(row, _COL_SENDER) or "unknown"
    return f"vqa-row{rownum}-{sender}"


def _drive_service():
    from googleapiclient.discovery import build  # local import: script-only dep

    from services.visual_qa_service import _drive_oauth_credentials

    creds = _drive_oauth_credentials()
    if creds is None:
        raise RuntimeError(
            "Drive OAuth not configured (GOOGLE_OAUTH_CLIENT_ID/_SECRET/_REFRESH_TOKEN); "
            "cannot download Visual QA photos."
        )
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _download_image(drive, image_link: str) -> bytes | None:
    m = _DRIVE_FILE_ID.search(image_link or "")
    if not m:
        return None
    try:
        return drive.files().get_media(fileId=m.group(1)).execute()
    except Exception:
        logger.exception("visual_qa_read: failed to download %s", image_link)
        return None


def iter_sheet_rows(limit: int | None = None, download_images: bool = True) -> Iterator[LabeledRow]:
    """Yield LabeledRow per Visual QA sheet row (skips the header). Raises if Sheets unconfigured."""
    from googleapiclient.discovery import build

    from services.visual_qa_service import _google_credentials

    sheet_id = os.getenv("VISUAL_QA_SHEET_ID", "")
    if not sheet_id:
        raise RuntimeError("VISUAL_QA_SHEET_ID not set — cannot read the Visual QA sheet.")
    sheet_name = os.getenv("VISUAL_QA_SHEET_NAME", "Visual QA")

    creds = _google_credentials()
    service = build("sheets", "v4", credentials=creds, cache_discovery=False)
    resp = service.spreadsheets().values().get(spreadsheetId=sheet_id, range=f"{sheet_name}!A:W").execute()
    rows = resp.get("values", [])
    if not rows:
        return
    drive = _drive_service() if download_images else None

    # Rows are yielded in sheet order; `limit` caps how many we return (header is row 1).
    for count, (rownum, row) in enumerate(enumerate(rows[1:], start=2)):
        if limit is not None and count >= limit:
            break
        image_link = _cell(row, _COL_IMAGE)
        labels = {name: _cell(row, idx) for name, idx in _LABEL_COLUMNS.items()}
        image_bytes = _download_image(drive, image_link) if (drive and image_link) else None
        yield LabeledRow(
            session_id=_stable_session_id(row, rownum),
            turn_index=0,
            image_ref=image_link or None,
            utterance=_cell(row, _COL_SENDER_NOTE) or None,
            image_bytes=image_bytes,
            labels=labels,
        )


_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def iter_local_folder(folder: str, utterance: str | None = None) -> Iterator[LabeledRow]:
    """Yield LabeledRow per image in a local folder (no labels). The volume-agnostic fallback."""
    base = Path(folder)
    for path in sorted(base.iterdir()):
        if path.suffix.lower() not in _IMAGE_SUFFIXES:
            continue
        yield LabeledRow(
            session_id=f"local-{path.stem}",
            turn_index=0,
            image_ref=str(path),
            utterance=utterance,
            image_bytes=path.read_bytes(),
            labels={},
        )
