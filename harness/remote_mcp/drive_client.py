"""Read-side Drive access for the local MCP.

Lets `list_runs` / `get_transcript` work while EC2 is stopped — which is the
point of putting transcripts in Drive at all.

Auth is the SAME path the uploader uses (`harness/drive_uploader/auth.py`): Eura's
existing production OAuth refresh token, read from `backend/.env`. There is no
separate local token file and no local OAuth flow — this machine and the EC2 box
authenticate as the one Google account, so a transcript written by one is readable
by the other.
"""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path
from typing import Any

try:
    from ..drive_uploader.auth import (
        DriveNotConfigured,
        DriveUploadError,
        drive_service,
        ensure_harness_folder,
    )
except ImportError:  # run as a loose script rather than inside the harness package
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from harness.drive_uploader.auth import (  # type: ignore[no-redef]
        DriveNotConfigured,
        DriveUploadError,
        drive_service,
        ensure_harness_folder,
    )

FOLDER_MIME = "application/vnd.google-apps.folder"


class DriveError(RuntimeError):
    pass


def _service():
    """Drive client on the shared credentials.

    Both credential failures are re-raised as DriveError so the MCP tools keep
    reporting one error type to the caller.
    """
    try:
        return drive_service()
    except (DriveNotConfigured, DriveUploadError) as e:
        raise DriveError(str(e)) from e


def _harness_folder(svc) -> str:
    folder_id = os.getenv("EURA_HARNESS_DRIVE_FOLDER_ID", "").strip()
    if folder_id:
        return folder_id
    # Falls through to the cache file, then a search — and creates the folder only
    # if it genuinely does not exist yet, which on the read side just means no run
    # has been uploaded so far.
    return ensure_harness_folder(svc)


def _child_folder(svc, name: str, parent_id: str) -> str | None:
    q = (f"name = '{name}' and mimeType = '{FOLDER_MIME}' "
         f"and '{parent_id}' in parents and trashed = false")
    f = svc.files().list(q=q, fields="files(id)", pageSize=1).execute().get("files", [])
    return f[0]["id"] if f else None


def list_runs(limit: int = 20, folder_id: str | None = None) -> list[dict[str, Any]]:
    svc = _service()
    folder_id = folder_id or _harness_folder(svc)
    transcripts = _child_folder(svc, "transcripts", folder_id)
    if not transcripts:
        return []
    res = svc.files().list(
        q=f"'{transcripts}' in parents and mimeType = '{FOLDER_MIME}' and trashed = false",
        fields="files(id,name,createdTime)",
        orderBy="createdTime desc",
        pageSize=max(1, min(limit, 100)),
    ).execute()
    return [
        {
            "run_id": f["name"],
            "created": f.get("createdTime"),
            "folder_id": f["id"],
            "url": f"https://drive.google.com/drive/folders/{f['id']}",
        }
        for f in res.get("files", [])
    ]


def get_file_text(run_id: str, filename: str = "transcript.md",
                  folder_id: str | None = None) -> str:
    from googleapiclient.http import MediaIoBaseDownload

    svc = _service()
    folder_id = folder_id or _harness_folder(svc)

    transcripts = _child_folder(svc, "transcripts", folder_id)
    if not transcripts:
        raise DriveError("no 'transcripts' folder in the harness Drive folder yet")
    run_folder = _child_folder(svc, run_id, transcripts)
    if not run_folder:
        raise DriveError(f"run {run_id!r} not found in Drive")

    q = f"name = '{filename}' and '{run_folder}' in parents and trashed = false"
    files = svc.files().list(q=q, fields="files(id)", pageSize=1).execute().get("files", [])
    if not files:
        raise DriveError(f"{filename!r} not found in run {run_id!r}")

    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, svc.files().get_media(fileId=files[0]["id"]))
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return buf.getvalue().decode("utf-8", errors="replace")


AUDIT_FOLDER = "Eura Coaching Audit"

# Beyond this, return a pointer instead of the document.
#
# Was 200_000, which no report has ever reached — a 3-photo run is 55-75KB — so
# the "very large reports return a pointer" behaviour the tool description has
# always promised never once fired, and every call paid ~15-18K tokens to route
# HTML through a chat context that was going to open the Drive link anyway.
# 30_000 puts anything past a 1-2 photo run on the pointer path by default.
_MAX_INLINE = 30_000


def get_audit_report(filename: str | None = None, fmt: str = "html") -> str | dict:
    """Fetch an audit report from the 'Eura Coaching Audit' Drive folder.

    filename: e.g. "audit_2026-08-16.html". Omit for the newest report.
    fmt:
      "html"   (default) the document, falling back to the pointer above
               _MAX_INLINE — right when the reader is going to open the link.
      "url"    never downloads the body; returns
               {url, drive_file_id, filename, size_bytes}.
      "inline" the document ALWAYS, whatever the size.

    "inline" exists because the Drive link is not viewable. Drive previews an
    .html file as SOURCE TEXT, not as a page, so the pointer answers "which
    report is this" but never "what does it say". The caller that wants to
    RENDER the report — to put it in front of someone as a page — has to hold
    the body, and before this there was no way to ask for it.
    """
    if fmt not in ("html", "url", "inline"):
        raise DriveError(f"fmt must be 'html', 'url' or 'inline', got {fmt!r}")
    svc = _service()
    q = (f"name = '{AUDIT_FOLDER}' and mimeType = '{FOLDER_MIME}' and trashed = false")
    hits = svc.files().list(q=q, fields="files(id)", pageSize=1).execute().get("files", [])
    if not hits:
        raise DriveError(f"Drive folder {AUDIT_FOLDER!r} not found")
    folder_id = hits[0]["id"]

    if filename:
        fq = f"name = '{filename}' and '{folder_id}' in parents and trashed = false"
    else:
        fq = (f"'{folder_id}' in parents and trashed = false "
              f"and name contains 'audit_' and name contains '.html'")
    files = svc.files().list(
        q=fq, fields="files(id,name,size,createdTime,webViewLink)",
        orderBy="createdTime desc", pageSize=1).execute().get("files", [])
    if not files:
        raise DriveError(f"no audit report found{f' named {filename!r}' if filename else ''}")

    f = files[0]
    size = int(f.get("size") or 0)
    # webViewLink is Drive's OWN canonical view URL. The previous version built
    # drive.google.com/file/d/{id}/view by hand, which is the exact thing
    # board_mcp/drive_images.py warns against — a hand-built URL is a guess about
    # Drive's routing, and this one has to be clickable straight from chat.
    url = f.get("webViewLink") or f"https://drive.google.com/file/d/{f['id']}/view"
    pointer = {
        "url": url,
        "drive_file_id": f["id"],
        "filename": f["name"],
        "size_bytes": size,
    }
    if fmt == "url":
        return pointer
    if fmt != "inline" and size > _MAX_INLINE:
        return {**pointer,
                "note": (f"{size:,} bytes exceeds the {_MAX_INLINE:,}-byte inline limit — "
                         "returning a pointer. Pass fmt='html' on a smaller report, or open the url.")}

    import io as _io
    from googleapiclient.http import MediaIoBaseDownload
    buf = _io.BytesIO()
    dl = MediaIoBaseDownload(buf, svc.files().get_media(fileId=f["id"]))
    done = False
    while not done:
        _, done = dl.next_chunk()
    return buf.getvalue().decode("utf-8", errors="replace")
