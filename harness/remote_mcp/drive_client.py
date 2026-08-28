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


#: Where the shared report builder lives. ONE source, both surfaces — `pipeline_audit/run.py`
#: shells out to this same script, and a second copy under that directory once drifted a
#: whole enhancement round behind while every EC2 batch ran the stale one.
_BUILD_REPORT = (
    Path(__file__).resolve().parents[2] / "skills" / "eura-pipeline-audit" / "scripts" / "build_report.py"
)


def _audit_folder_id(svc) -> str:
    q = (f"name = '{AUDIT_FOLDER}' and mimeType = '{FOLDER_MIME}' and trashed = false")
    hits = svc.files().list(q=q, fields="files(id)", pageSize=1).execute().get("files", [])
    if not hits:
        raise DriveError(f"Drive folder {AUDIT_FOLDER!r} not found")
    return hits[0]["id"]


def _download(svc, file_id: str) -> bytes:
    import io as _io

    from googleapiclient.http import MediaIoBaseDownload

    buf = _io.BytesIO()
    dl = MediaIoBaseDownload(buf, svc.files().get_media(fileId=file_id))
    done = False
    while not done:
        _, done = dl.next_chunk()
    return buf.getvalue()


def get_audit_report(filename: str | None = None, fmt: str = "html",
                     family: str | None = None) -> str | dict:
    """Fetch an audit report from the 'Eura Coaching Audit' Drive folder.

    filename: e.g. "audit_2026-08-16.html". Omit for the newest report.
    fmt:
      "html"   (default) the document, falling back to the pointer above
               _MAX_INLINE — right when the reader is going to open the link.
      "url"    never downloads the body; returns
               {url, drive_file_id, filename, size_bytes}.
      "inline" the document ALWAYS, whatever the size.
      "family" ONE photo family's cells, rebuilt from the run doc. Requires `family`.

    "inline" exists because the Drive link is not viewable. Drive previews an
    .html file as SOURCE TEXT, not as a page, so the pointer answers "which
    report is this" but never "what does it say". The caller that wants to
    RENDER the report — to put it in front of someone as a page — has to hold
    the body, and before this there was no way to ask for it.

    WHY "family" EXISTS (board CAMERA-AND-IMAGE-TESTING-2026-08-26, A5). The 27-photo audit
    is 655 KB across seven photo families, and every finding the round holds came from the
    one family of clean outfit-on-body photos. Flat garments, single items held up, product
    screenshots, celebrity photos, junk with no clothing and degraded captures are all
    untested territory — and a 655 KB report is unreadable through any chat interface, so
    "read the audit" was blocked on being able to pull one family at a time.

    IT REBUILDS FROM `run_<date>.json`, IT DOES NOT SLICE THE HTML. Three reasons, and the
    third is the one that settles it:

      1. `build_report.py` has no concept of families, so slicing its output would mean
         parsing 655 KB of generated markup back into cells.
      2. The run doc has carried `family` and `folder` on every photo since the families
         landed, and it is uploaded to Drive beside the report — it is structured input
         that already says exactly what this needs.
      3. It reuses the VERBATIM builder rather than growing a second one. A second report
         builder under pipeline_audit/ once drifted a whole round behind and every EC2
         batch ran the stale one; that is the mistake this must not repeat.
    """
    if fmt not in ("html", "url", "inline", "family"):
        raise DriveError(f"fmt must be 'html', 'url', 'inline' or 'family', got {fmt!r}")
    if fmt == "family" and not family:
        raise DriveError("fmt='family' needs a family — e.g. family='flat_garment'")
    if family and fmt != "family":
        raise DriveError(f"family={family!r} only applies to fmt='family', got fmt={fmt!r}")
    svc = _service()
    if fmt == "family":
        return _family_report(svc, family, filename)
    folder_id = _audit_folder_id(svc)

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

    return _download(svc, f["id"]).decode("utf-8", errors="replace")


def _newest(svc, folder_id: str, name: str | None, contains: tuple[str, ...]) -> dict:
    """Newest matching file in the audit folder, or the one named."""
    if name:
        q = f"name = '{_q(name)}' and '{folder_id}' in parents and trashed = false"
    else:
        q = f"'{folder_id}' in parents and trashed = false" + "".join(
            f" and name contains '{_q(c)}'" for c in contains
        )
    files = svc.files().list(
        q=q, fields="files(id,name,size,createdTime,webViewLink)",
        orderBy="createdTime desc", pageSize=1).execute().get("files", [])
    if not files:
        raise DriveError(f"no file found{f' named {name!r}' if name else f' matching {contains}'}")
    return files[0]


def get_trial_report(run_id: str | None = None, trial: str | None = None) -> dict:
    """An A3 or A4 result, by the run_id the trigger returned.

    BOARD #20'S ACCEPTANCE TEST, and it is not "the file uploads". A3 uploaded successfully
    and was unretrievable by every discovery path CD had: `get_audit_report` matches
    `audit_*.html` and `run_*.json`, and the trials wrote `latency_trial_<epoch>.json`, which
    nothing looked for. Uploading and being findable are different properties and only one of
    them was ever tested.

    The run_id is now the filename, so this is a direct lookup. `trial` finds the newest of a
    kind for the case where the id has been lost — which is how CD was left with a Drive file
    id and no way to ask for it by name.

    Returns the parsed document, not a pointer: these are results to read, and a pointer is
    what made the last one unreadable.
    """
    svc = _service()
    folder_id = _audit_folder_id(svc)
    if run_id:
        name = run_id if run_id.endswith(".json") else f"{run_id}.json"
        q = f"name = '{_q(name)}' and '{folder_id}' in parents and trashed = false"
    else:
        kind = {"latency": "trial-latency", "crossed": "trial-crossed"}.get(trial or "", "trial-")
        q = (
            f"'{folder_id}' in parents and trashed = false "
            f"and name contains '{_q(kind)}' and name contains '.json'"
        )
    files = svc.files().list(
        q=q, fields="files(id,name,size,createdTime,webViewLink)",
        orderBy="createdTime desc", pageSize=1).execute().get("files", [])
    if not files:
        raise DriveError(
            f"no trial report found for {run_id or trial or 'any trial'!r}. Runs before the "
            "run_id became the filename uploaded under `latency_trial_<epoch>.json` and are "
            "findable only by listing the folder."
        )
    f = files[0]
    import json as _json

    try:
        doc = _json.loads(_download(svc, f["id"]).decode("utf-8", errors="replace"))
    except _json.JSONDecodeError as e:
        raise DriveError(f"{f['name']} is not valid JSON: {e}") from e

    cells = doc.get("cells")
    n = len(cells) if isinstance(cells, list) else sum(
        len(v) for v in (cells or {}).values() if isinstance(v, list)
    )
    return {
        "run_id": f["name"].removesuffix(".json"),
        "filename": f["name"],
        "created": f.get("createdTime"),
        "url": f.get("webViewLink"),
        "trial": doc.get("trial"),
        "cells": n,
        "aborted": doc.get("aborted"),
        "abort_reason": doc.get("abort_reason"),
        "summary": doc.get("summary"),
        "notes": doc.get("notes"),
    }


def _family_report(svc, family: str, filename: str | None = None) -> dict:
    """ONE photo family's cells, rebuilt from the run doc with the verbatim builder.

    `filename` names the RUN DOC (`run_2026-08-27.json`), not the HTML — this path never
    reads the report. Omitted, it takes the newest.

    THE FAMILY NAME IS RESOLVED THROUGH THE REGISTRY, not matched as a string. `resolve`
    accepts a family id, a Drive folder name or a folder id and RAISES on anything it does
    not know — it never falls back to the control arm. A typo that silently returned the
    outfit photos would be the worst possible answer here: it is the one family we have
    already read, so it would look plausible and say nothing new.
    """
    import json
    import subprocess
    import tempfile

    try:
        from ..pipeline_audit import families as families_mod
    except ImportError:  # loose-script path, same fallback as the auth import above
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from harness.pipeline_audit import families as families_mod  # type: ignore[no-redef]

    try:
        fam_id = families_mod.resolve(family)
    except families_mod.FamilyError as e:
        raise DriveError(f"{e} — known families: {', '.join(families_mod.ALL)}") from e

    doc_meta = _newest(svc, _audit_folder_id(svc), filename, ("run_", ".json"))
    try:
        run_doc = json.loads(_download(svc, doc_meta["id"]).decode("utf-8", errors="replace"))
    except json.JSONDecodeError as e:
        raise DriveError(f"{doc_meta['name']} is not valid JSON: {e}") from e

    photos = [p for p in (run_doc.get("photos") or []) if p.get("family") == fam_id]
    if not photos:
        seen = sorted({str(p.get("family") or "?") for p in (run_doc.get("photos") or [])})
        raise DriveError(
            f"{doc_meta['name']} holds no photos for family {fam_id!r}. It carries: "
            f"{', '.join(seen) or 'nothing'}. A run predating the families registry has no "
            "`family` key at all, and slicing one would silently return zero cells."
        )

    sliced = {**run_doc, "photos": photos, "families": [fam_id]}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        run_path = td / "run.json"
        out_html = td / f"{fam_id}.html"
        run_path.write_text(json.dumps(sliced, default=str), encoding="utf-8")
        r = subprocess.run(
            [sys.executable, str(_BUILD_REPORT), "--run", str(run_path), "--out", str(out_html)],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            raise DriveError(f"build_report.py failed ({r.returncode}): {r.stderr[:600]}")
        html = out_html.read_text(encoding="utf-8") if out_html.exists() else ""

    cells = sum(len(p.get("scenarios") or []) for p in photos)
    return {
        "family": fam_id,
        "folder": families_mod.folder_of(fam_id),
        "what": families_mod.FAMILIES[fam_id].get("what", ""),
        "photos": len(photos),
        "cells": cells,
        "source": doc_meta["name"],
        "size_bytes": len(html.encode("utf-8")),
        # THE BODY, ALWAYS. The whole reason this exists is that the full report is too big
        # to read through a chat interface; returning a pointer to a slice would reproduce
        # the problem it was built to solve. One family is a fraction of 655 KB.
        "html": html,
    }

