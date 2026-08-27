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


# ---------------------------------------------------------------------------
# PHOTO FOLDERS — the read side of the A7 validation.
#
# A SECOND IMPLEMENTATION OF FOLDER LOOKUP, deliberately, and the same argument
# `coach_loop._link_status` makes for itself. `board_mcp/drive_images.py` owns the
# canonical one, but it lives in `backend/` and is reached only by spawning an MCP
# server with `cwd=backend` — on the EC2 box, at a path this laptop does not have. The
# whole point of validating here is that it happens BEFORE the box is started, so
# importing the canonical copy is not available at the moment the check has to run.
#
# What is NOT duplicated is the lesson (board #520, and again in aae4e0cc): the name
# goes to Drive as a server-side filter and unfiltered listings PAGE. This account holds
# hundreds of app-created `coach-*` run folders, so "Eura Test Images" fell off page one
# and every name lookup missed it — reported, wrongly, as a scope problem.
# ---------------------------------------------------------------------------

IMAGE_MIMES = ("image/jpeg", "image/png", "image/webp")
_MAX_FOLDER_PAGES = 20


class AmbiguousImageName(DriveError):
    """One name, two different files in the folder. See board A6 — resolution is by
    name, so picking one makes every result citing that photo unattributable."""


def _looks_like_id(folder: str) -> bool:
    """Drive ids are long and space-free; folder names people type are neither."""
    return len(folder) > 25 and " " not in folder


def _q(value: str) -> str:
    """Escape a value for a Drive query string. 'Eura Product page/ Screenshot' is fine,
    an apostrophe in a folder name would otherwise terminate the literal."""
    return value.replace("\\", "\\\\").replace("'", "\\'")


def resolve_photo_folder(name_or_id: str) -> str:
    """Folder id for a Drive folder NAME (or an id, taken at its word)."""
    token = (name_or_id or "").strip()
    if not token:
        raise DriveError("empty folder name")
    if _looks_like_id(token):
        return token
    svc = _service()
    q = (f"mimeType = '{FOLDER_MIME}' and trashed = false and name = '{_q(token)}'")
    page = None
    for _ in range(_MAX_FOLDER_PAGES):
        res = svc.files().list(
            q=q, fields="nextPageToken,files(id,name)", pageSize=100, pageToken=page
        ).execute()
        for f in res.get("files", []):
            if f["name"].lower() == token.lower():
                return f["id"]
        page = res.get("nextPageToken")
        if not page:
            break
    raise DriveError(
        f"no Drive folder named {name_or_id!r} is visible to this credential. If it exists "
        "in the browser, the drive.file scope only reaches app-created folders — "
        "backend/scripts/visual_qa_drive_auth.py --check reports what this token holds."
    )


def list_folder_images(name_or_id: str) -> list[dict[str, Any]]:
    """Every image in the folder. Pages, for the reason in the block comment above."""
    fid = resolve_photo_folder(name_or_id)
    svc = _service()
    q = (f"'{fid}' in parents and trashed = false and ("
         + " or ".join(f"mimeType = '{m}'" for m in IMAGE_MIMES) + ")")
    out: list[dict[str, Any]] = []
    page = None
    for _ in range(_MAX_FOLDER_PAGES):
        res = svc.files().list(
            q=q, fields="nextPageToken,files(id,name)", pageSize=100, pageToken=page
        ).execute()
        out.extend({"id": f["id"], "name": f["name"]} for f in res.get("files", []))
        page = res.get("nextPageToken")
        if not page:
            break
    return out


def resolve_photo(name: str, folder: str) -> dict[str, Any]:
    """The one image in `folder` matching `name`, by stem — or a loud failure.

    Mirrors `board_mcp.pipeline_inspect.load_image`'s matching rule (stem, case-folded)
    so the answer here and the answer on the box cannot disagree about which file a
    manifest names. Raises AmbiguousImageName on a collision, for the same reason it
    does there: the `Eura celebrity` folder held two different photos under one name.
    """
    stem = name.lower().rsplit(".", 1)[0]
    hits = [f for f in list_folder_images(folder) if f["name"].lower().rsplit(".", 1)[0] == stem]
    if not hits:
        raise DriveError(f"no image named {name!r} in Drive folder {folder!r}")
    if len(hits) > 1:
        listed = ", ".join(f"{h['name']} (id {h['id']})" for h in hits[:6])
        raise AmbiguousImageName(
            f"{len(hits)} different files resolve from {name!r} in {folder!r}: {listed}. "
            "Rename or remove the duplicate — a run that cites this photo would be "
            "unattributable, and reruns can disagree with each other."
        )
    return hits[0]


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
