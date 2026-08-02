"""Drive-backed test-image access for the board MCP viewer (board #516).

WHY: the viewer built at #464 reads backend/data/clothing_images off local disk, so it only works on
a machine holding the repo, and the image set can only be changed by committing files. Marcus wants a
SHARED LIBRARY — CD or either of his machines drops outfit photos into a Drive folder, and any of us
can pull specific ones relevant to a coaching scenario. That is calibration infrastructure, and after
#515 (THE READ returned zero breaks on 5/5 curated fixtures) it matters more than it did: a fixture
set nobody can add REAL outfits to cannot test discernment.

THE SCOPE TRAP, because it decides whether hand-seeding works:
  drive.file  — what the Visual-QA OAuth already grants. Reaches ONLY files/folders THIS APP CREATED.
                Images uploaded by scripts/upload_test_images_to_drive.py are visible. Images DRAGGED
                INTO DRIVE BY HAND ARE NOT — they belong to the user, not to the app.
  drive.readonly — reaches everything in the account, including hand-made folders. Requires re-minting
                the refresh token once with the wider scope.

This module works under EITHER. Under drive.file you see the app-uploaded set; re-mint with
drive.readonly and the same code sees hand-seeded folders too, with no change here. list_folders()
exists precisely so the failure is legible: if a folder you can see in the browser is missing from
that listing, the scope is the reason, not the code.
"""

from __future__ import annotations

import io
import os
import time
from typing import Any

_CACHE_TTL = 300  # seconds; a listing is cheap but not free, and calibration re-lists constantly
_cache: dict[str, tuple[float, Any]] = {}
_IMG_MIMES = ("image/jpeg", "image/png", "image/webp")


class DriveUnavailable(RuntimeError):
    """Drive could not be reached — missing creds, dead token, or a scope that cannot see the folder."""


def _client():
    """Build a Drive client from the SAME refresh-token credentials the Visual-QA pipeline uses.

    Deliberately not a service account: a service account cannot own Drive files (no storage quota),
    which is why the upload path authenticates AS the mira account. Reading rides the same token.
    """
    missing = [
        v
        for v in ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REFRESH_TOKEN")
        if not os.getenv(v)
    ]
    if missing:
        raise DriveUnavailable(f"missing Drive credentials: {', '.join(missing)}")
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as e:  # pragma: no cover - depends on deploy image
        raise DriveUnavailable(f"google api client not installed: {e}") from e

    creds = Credentials(
        token=None,
        refresh_token=os.environ["GOOGLE_OAUTH_REFRESH_TOKEN"],
        client_id=os.environ["GOOGLE_OAUTH_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_OAUTH_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
    )
    creds.refresh(Request())
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def list_folders() -> list[dict[str, str]]:
    """Folders this credential can SEE. Under drive.file that is only app-created ones — which is the
    single most useful diagnostic here, because a folder visible in the browser but absent from this
    list means the scope is too narrow, not that the folder is missing."""
    svc = _client()
    res = (
        svc.files()
        .list(
            q="mimeType='application/vnd.google-apps.folder' and trashed=false",
            fields="files(id,name)",
            pageSize=100,
        )
        .execute()
    )
    return [{"id": f["id"], "name": f["name"]} for f in res.get("files", [])]


def resolve_folder(folder: str | None = None) -> str:
    """Folder id from: an explicit id, a folder NAME, or EURA_TEST_IMAGES_FOLDER_ID. Names are
    resolved so callers can say "Eura Test Images" without carrying an opaque id around."""
    folder = folder or os.getenv("EURA_TEST_IMAGES_FOLDER_ID") or "Eura Test Images"
    if len(folder) > 25 and " " not in folder:
        return folder  # already an id
    for f in list_folders():
        if f["name"].lower() == folder.lower():
            return f["id"]
    raise DriveUnavailable(
        f"no folder named {folder!r} is visible to this credential. "
        "If it exists in the browser, the drive.file scope cannot see it — it only reaches "
        "app-created folders. Re-mint the token with drive.readonly to reach hand-made ones."
    )


def list_images(folder: str | None = None) -> list[dict[str, str]]:
    """Image files in the folder, newest first — so freshly seeded photos surface at the top."""
    key = f"list:{folder}"
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    svc = _client()
    fid = resolve_folder(folder)
    q = f"'{fid}' in parents and trashed=false and (" + " or ".join(f"mimeType='{m}'" for m in _IMG_MIMES) + ")"
    res = svc.files().list(q=q, fields="files(id,name,mimeType,modifiedTime)", orderBy="modifiedTime desc").execute()
    out = [
        {"id": f["id"], "name": f["name"], "mime": f["mimeType"], "modified": f.get("modifiedTime", "")}
        for f in res.get("files", [])
    ]
    _cache[key] = (time.time(), out)
    return out


def fetch_image(file_id: str) -> bytes:
    """Download one image. Cached by id — the same photo gets viewed repeatedly during calibration."""
    key = f"img:{file_id}"
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    from googleapiclient.http import MediaIoBaseDownload

    svc = _client()
    buf = io.BytesIO()
    dl = MediaIoBaseDownload(buf, svc.files().get_media(fileId=file_id))
    done = False
    while not done:
        _, done = dl.next_chunk()
    data = buf.getvalue()
    _cache[key] = (time.time(), data)
    return data
