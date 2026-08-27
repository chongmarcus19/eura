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
drive.readonly and the same code sees hand-seeded folders too, with no change here.

AND THE SCOPE IS NOT ALWAYS THE ANSWER — that framing cost a week (board #520). "This folder is not
visible" was written as though the scope were the only way to produce it, so when list_drive_images()
said the Eura Test Images folder was invisible, everyone read the message and went to re-mint a token
that had ALREADY carried drive.readonly since #516. The real cause was paging: name lookups scanned
one 100-folder page of an account holding hundreds of `coach-*` run folders. Both causes are live,
they are indistinguishable from the outside, and only one of them is the one in the error string —
so before believing a scope diagnosis, run `python scripts/visual_qa_drive_auth.py --check`, which
asks Google what the token actually holds instead of inferring it from a failure.

WRITING (board #696): save_file() puts TEXT artifacts — audit reports and the shared state manifest
— into Drive on the same credential. It is here rather than in its own module because the auth, the
folder resolution and the scope trap are all the same ones; a separate module would import all three
from this one anyway.
"""

from __future__ import annotations

import io
import mimetypes
import os
import time
from pathlib import Path, PurePosixPath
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


_MAX_FOLDER_PAGES = 20  # 100/page; a listing this long is a diagnostic, not a hot path


def list_folders(svc: Any = None, name: str | None = None) -> list[dict[str, str]]:
    """Folders this credential can SEE. Under drive.file that is only app-created ones — which is the
    single most useful diagnostic here, because a folder visible in the browser but absent from this
    list means the scope is too narrow, not that the folder is missing.

    PASS `name` WHENEVER YOU ARE LOOKING FOR ONE FOLDER. It filters SERVER-SIDE, and that is not an
    optimization — it is the fix for board #520. This asked for a single page of 100 folders and let
    callers scan it, which reads as "everything visible" only while the account is small. The mira
    account now holds hundreds of app-created `coach-*` run folders, so "Eura Test Images" simply
    fell off page one and every name lookup missed it: list_drive_images() reported the folder as
    invisible and blamed the scope, on a token that had held drive.readonly since #516. The write
    path failed worse — ensure_folder() would have CREATED a duplicate of a folder that already
    existed. Unfiltered calls now page through (capped), so the diagnostic stops lying too.

    `svc` lets a caller that already built a client hand it in. Every _client() call REFRESHES THE
    TOKEN over the network, so a write that resolved its folder the naive way paid three round trips
    to Google's token endpoint before it sent a byte of the file."""
    svc = svc or _client()
    q = "mimeType='application/vnd.google-apps.folder' and trashed=false"
    if name:
        q += f" and name = '{_q(name)}'"
    out: list[dict[str, str]] = []
    token = None
    for _ in range(_MAX_FOLDER_PAGES):
        res = svc.files().list(q=q, fields="nextPageToken,files(id,name)", pageSize=100, pageToken=token).execute()
        out.extend({"id": f["id"], "name": f["name"]} for f in res.get("files", []))
        token = res.get("nextPageToken")
        if not token:
            break
    return out


def _looks_like_id(folder: str) -> bool:
    """Drive ids are long and space-free; folder names people type are neither."""
    return len(folder) > 25 and " " not in folder


def resolve_folder(folder: str | None = None, svc: Any = None) -> str:
    """Folder id from: an explicit id, a folder NAME, or EURA_TEST_IMAGES_FOLDER_ID. Names are
    resolved so callers can say "Eura Test Images" without carrying an opaque id around.

    The name goes to Drive as a filter rather than being matched against a page of folders here —
    see list_folders() for why that distinction had teeth. The client-side comparison below stays,
    because Drive's `name =` is not reliably case-sensitive and the caller's spelling is."""
    folder = folder or os.getenv("EURA_TEST_IMAGES_FOLDER_ID") or "Eura Test Images"
    if _looks_like_id(folder):
        return folder  # already an id
    for f in list_folders(svc, name=folder):
        if f["name"].lower() == folder.lower():
            return f["id"]
    raise DriveUnavailable(
        f"no folder named {folder!r} is visible to this credential. "
        "If it exists in the browser, the drive.file scope cannot see it — it only reaches "
        "app-created folders. Re-mint the token with drive.readonly to reach hand-made ones "
        "(scripts/visual_qa_drive_auth.py --check reports which scopes this token actually holds)."
    )


def list_images(folder: str | None = None) -> list[dict[str, str]]:
    """Image files in the folder, newest first — so freshly seeded photos surface at the top."""
    key = f"list:{folder}"
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    svc = _client()
    fid = resolve_folder(folder, svc)  # same client: resolving used to refresh the token a second time
    q = f"'{fid}' in parents and trashed=false and (" + " or ".join(f"mimeType='{m}'" for m in _IMG_MIMES) + ")"
    # webViewLink is Drive's OWN canonical view URL — the one its web UI opens a file with — so the
    # caller never constructs drive.google.com/file/d/{id}/view by hand and never has to know that
    # shape. Deliberately NOT webContentLink, which is the DOWNLOAD url: clicking a photo in an audit
    # report should preview it, not put a jpg in your downloads folder (board #719).
    res = (
        svc.files()
        .list(q=q, fields="files(id,name,mimeType,modifiedTime,webViewLink)", orderBy="modifiedTime desc")
        .execute()
    )
    out = [
        {
            "id": f["id"],
            "name": f["name"],
            "mime": f["mimeType"],
            "modified": f.get("modifiedTime", ""),
            "link": f.get("webViewLink", ""),
        }
        for f in res.get("files", [])
    ]
    _cache[key] = (time.time(), out)
    return out


_TEXT_MIMES = {
    ".html": "text/html",
    ".htm": "text/html",
    ".json": "application/json",
    ".csv": "text/csv",
    ".md": "text/markdown",
    ".txt": "text/plain",
}
_BINARY_FALLBACK = "application/octet-stream"


def _q(value: str) -> str:
    """Escape a string literal for a Drive `q` query. A filename with an apostrophe in it would
    otherwise terminate the literal early and the lookup would silently match nothing — which here
    means silently writing a DUPLICATE instead of overwriting."""
    return value.replace("\\", "\\\\").replace("'", "\\'")


def ensure_folder(folder: str, svc: Any = None) -> tuple[str, bool]:
    """Folder id for a name or an id, CREATING the folder if that name is not already visible.

    Returns (folder_id, created).

    THE SCOPE TRAP AGAIN, and it bites differently on the write path: under drive.file a folder
    somebody made BY HAND in the browser is invisible to this credential, so a name that already
    exists in Drive still misses here and we create a SECOND folder with the same name. That is the
    correct outcome for this tool — the app can only read back what it created, so writing into a
    folder we cannot see would strand the file — but two same-named folders in the browser is a
    confusing sight, which is why `created` comes back to the caller rather than staying silent.
    """
    if _looks_like_id(folder):
        return folder, False  # an explicit id is taken at its word, same as resolve_folder
    svc = svc or _client()
    for f in list_folders(svc, name=folder):
        if f["name"].lower() == folder.lower():
            return f["id"], False
    made = (
        svc.files()
        .create(body={"name": folder, "mimeType": "application/vnd.google-apps.folder"}, fields="id")
        .execute()
    )
    fid = made["id"]
    # Link-readable, matching scripts/upload_test_images_to_drive.py: these files are OWNED by the
    # mira account, so without this a founder signed in as themselves cannot open the report we just
    # told them to go read. Only ever applied to a folder WE created — an existing folder's sharing
    # is the founders' call, not a side effect of a save.
    svc.permissions().create(fileId=fid, body={"type": "anyone", "role": "reader"}).execute()
    return fid, True


def _clean_name(filename: str) -> str:
    """A bare filename, or a loud error. Drive has no directories: "reports/audit.html" would become
    a file whose NAME contains a slash, sitting in the folder you passed — a silent wrong answer."""
    name = filename.strip()
    if not name:
        raise ValueError("filename is required")
    if "/" in name or "\\" in name:
        raise ValueError(f"filename must be a bare filename, not a path: {filename!r}")
    return name


def _put(svc, folder: str, name: str, media, mime: str, size: int) -> dict[str, Any]:
    """The shared write: resolve the folder, overwrite by name if it is there, else create.

    ONE implementation on purpose. save_file and save_local_file differ ONLY in where the bytes come
    from, and #698 asked for their behaviour to match exactly — the cheapest way to guarantee that is
    for there to be nothing to keep in sync.

    Overwrite is by NAME WITHIN THE FOLDER and is deliberate: Drive happily holds ten files called
    audit_state.json in one folder, and a state manifest that forks into ten copies is worse than no
    manifest at all. Reports carry a date in the name, so they accumulate; the manifest does not, so
    it is replaced. Overwriting keeps the file id stable, so a link to a report stays a link.
    """
    fid, folder_created = ensure_folder(folder, svc)
    existing = (
        svc.files()
        .list(
            q=f"'{_q(fid)}' in parents and name = '{_q(name)}' and trashed = false",
            fields="files(id,name)",
            orderBy="modifiedTime desc",
            pageSize=10,
        )
        .execute()
        .get("files", [])
    )

    if existing:
        # Newest first, so a folder that somehow already holds duplicates gets the live one updated
        # rather than an abandoned older copy. `duplicates` surfaces that state instead of hiding it.
        f = svc.files().update(fileId=existing[0]["id"], media_body=media, fields="id,name,webViewLink").execute()
        action = "overwrote"
    else:
        f = (
            svc.files()
            .create(body={"name": name, "parents": [fid]}, media_body=media, fields="id,name,webViewLink")
            .execute()
        )
        action = "created"

    return {
        "action": action,
        "id": f["id"],
        "name": f.get("name", name),
        "mime": mime,
        "bytes": size,
        "folder": folder,
        "folder_id": fid,
        "folder_created": folder_created,
        "duplicates": len(existing) - 1 if existing else 0,
        "link": f.get("webViewLink", ""),
    }


def save_file(filename: str, content: str, folder: str) -> dict[str, Any]:
    """Write TEXT the caller already holds in memory (the JSON state manifest) into a Drive folder.

    For a file that already exists ON DISK, use save_local_file instead — routing it through here
    means the bytes travel through the agent's context to get to Drive.
    """
    from googleapiclient.http import MediaIoBaseUpload

    name = _clean_name(filename)
    svc = _client()
    mime = _TEXT_MIMES.get(PurePosixPath(name).suffix.lower(), "text/plain")
    data = content.encode("utf-8")
    media = MediaIoBaseUpload(io.BytesIO(data), mimetype=mime, resumable=False)
    return _put(svc, folder, name, media, mime, len(data))


def save_local_file(path: str, folder: str, filename: str | None = None) -> dict[str, Any]:
    """Upload a file FROM DISK, so its bytes never pass through the agent (board #698).

    THE MEASUREMENT THAT MOTIVATED THIS: a one-photo audit report cost ~5k tokens to move through
    save_file, and a ten-photo report ~25k — spent entirely on relaying a file that the MCP server,
    running on the same machine as the script that wrote it, can simply open. On a long run that is
    what exhausts the context the run's own checkpointing depends on.

    Identical to save_file in every other respect: it goes through the same _put, so overwrite,
    folder creation, sharing and return shape cannot drift apart.
    """
    from googleapiclient.http import MediaFileUpload

    src = Path(path).expanduser()
    if not src.exists():
        raise FileNotFoundError(f"no such file: {src}")
    if not src.is_file():
        raise ValueError(f"not a file: {src}")

    name = _clean_name(filename or src.name)
    # MIME by extension as for save_file, but a file on disk can legitimately be binary (a chart PNG
    # beside a report), so unknown extensions fall to mimetypes and finally to octet-stream rather
    # than to text/plain — claiming an image is text is what stops Drive previewing it.
    mime = _TEXT_MIMES.get(PurePosixPath(name).suffix.lower()) or mimetypes.guess_type(name)[0] or _BINARY_FALLBACK
    svc = _client()
    media = MediaFileUpload(str(src), mimetype=mime, resumable=False)
    out = _put(svc, folder, name, media, mime, src.stat().st_size)
    return {**out, "path": str(src)}


# Small on purpose. This content is returned THROUGH AN MCP TOOL RESULT and lands in a model's
# context: 256KB of HTML is already ~60k tokens, and a megabyte would evict the conversation that
# asked for it. The tool exists to read the STATE MANIFEST, which is small; a full report is meant
# to be opened in a browser via its link, not inlined.
_MAX_READ_BYTES = 256_000


def read_file(filename: str, folder: str) -> dict[str, Any]:
    """Read a TEXT file back out of a Drive folder by name. The other half of save_file().

    NOT CACHED, deliberately, unlike the image reads above. The whole point of the manifest is that
    two machines take turns writing it; a 5-minute cache would hand the second machine the state it
    had before the first machine's run and quietly duplicate the work. A photo does not change once
    uploaded — state does, and that is the difference.

    A MISSING FILE IS NOT AN ERROR — `found: False` comes back, and so does a missing folder. First
    run has no manifest yet, and the caller should not have to tell "nothing written yet" apart from
    "Drive is broken" by parsing an exception string. Broken credentials still raise.
    """
    svc = _client()  # first, so a credentials failure raises instead of reading as "not found"

    fid = folder if _looks_like_id(folder) else None
    if fid is None:
        match = [f for f in list_folders(svc, name=folder) if f["name"].lower() == folder.lower()]
        if not match:
            return {
                "found": False,
                "reason": f"no folder named {folder!r} is visible to this credential",
                "folder": folder,
            }
        fid = match[0]["id"]

    files = (
        svc.files()
        .list(
            q=f"'{_q(fid)}' in parents and name = '{_q(filename.strip())}' and trashed = false",
            fields="files(id,name,mimeType,size,webViewLink)",
            orderBy="modifiedTime desc",
            pageSize=10,
        )
        .execute()
        .get("files", [])
    )
    if not files:
        return {"found": False, "reason": "no such file in that folder", "folder": folder, "folder_id": fid}

    f = files[0]  # newest, matching save_file's overwrite target — read what a save would replace
    meta = {
        "found": True,
        "id": f["id"],
        "name": f["name"],
        "mime": f.get("mimeType", ""),
        "folder": folder,
        "folder_id": fid,
        "duplicates": len(files) - 1,
        "link": f.get("webViewLink", ""),
    }

    size = int(f.get("size") or 0)
    if size > _MAX_READ_BYTES:
        # No silent truncation: half a JSON manifest parses as corruption, and half a report reads
        # as a finished one. Report the size and hand back the link instead.
        return {
            **meta,
            "content": "",
            "bytes": size,
            "oversize": True,
            "reason": f"{size} bytes is over the {_MAX_READ_BYTES}-byte read cap — open `link` in a browser instead",
        }

    from googleapiclient.http import MediaIoBaseDownload

    buf = io.BytesIO()
    dl = MediaIoBaseDownload(buf, svc.files().get_media(fileId=f["id"]))
    done = False
    while not done:
        _, done = dl.next_chunk()
    raw = buf.getvalue()

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {
            **meta,
            "content": "",
            "bytes": len(raw),
            "error": "not a UTF-8 text file — for photos use view_drive_images",
        }
    return {**meta, "content": text, "bytes": len(raw)}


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
