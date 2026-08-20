"""Upload harness run artifacts to Google Drive, and maintain the run index.

Design rule: **a Drive failure must never cost you the run.** The transcript is
already on EC2 disk by the time this is called. Every failure path here is
reported and swallowed by the caller rather than raised into the run, and the
local `runs.jsonl` is written regardless of whether Drive is reachable.

Auth: Eura's EXISTING production OAuth credentials, read from `backend/.env` —
see `auth.py` for why the harness must never mint a token of its own.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .auth import (
    DriveNotConfigured,
    DriveUploadError,
    drive_service,
    ensure_harness_folder,
    find_or_create_child,
    load_credentials,
)

LOCAL_INDEX = Path.home() / "eura-repo" / "harness" / "runs" / "runs.jsonl"

UPLOAD_FILES = ("transcript.md", "raw_turns.json", "persona_system_prompt.txt")

# The default set above is the SCENARIO set, and it is only right for scenarios:
# a coach run's verdict lives in scorecard.json, a mart run writes no transcript
# at all. Uploading this list against those dirs is not a partial upload, it is a
# silent one — the folder appears in `list_runs` holding nothing you wanted. The
# per-kind sets live in `harness.publish`, which passes them as `filenames`.

# Drive shows a file by the type it was uploaded as, and everything used to go up
# as JSON or markdown — which rendered .txt and .log as source text.
_MIME = {
    ".json": "application/json",
    ".md": "text/markdown",
    ".html": "text/html",
    ".log": "text/plain",
    ".txt": "text/plain",
}

# Kept as module-level names because the smoke test and the local MCP import them
# from here; the implementations live in auth.py so both machines share one copy.
_load_credentials = load_credentials

__all__ = [
    "DriveNotConfigured",
    "DriveUploadError",
    "UploadResult",
    "append_run_index",
    "ensure_harness_folder",
    "upload_run",
]


@dataclass
class UploadResult:
    folder_id: str
    folder_url: str
    uploaded: list[str]


def upload_run(
    run_dir: Path,
    scenario_id: str,
    parent_folder_id: str | None = None,
    filenames: tuple[str, ...] | None = None,
) -> UploadResult:
    """Upload a run's artifacts into eura-harness/transcripts/<run_dir name>/.

    Raises DriveNotConfigured if credentials are missing (caller should treat that
    as 'skip', not 'fail'), or DriveUploadError on a real API failure.

    `filenames` overrides which artifacts are uploaded; the default is the
    scenario set. Missing files are skipped rather than failing the upload — a
    run that errored halfway still has whatever it managed to write.

    The `eura-harness/` folder is resolved — and created through the API on first
    use — by `ensure_harness_folder`. Nothing here expects a folder id to have been
    configured by hand, because with the `drive.file` scope a hand-made folder is
    invisible to this credential anyway.
    """
    from googleapiclient.http import MediaFileUpload

    run_dir = Path(run_dir)
    creds = load_credentials()  # raises DriveNotConfigured -> orchestrator skips
    svc = drive_service(creds)

    try:
        parent_folder_id = ensure_harness_folder(svc, parent_folder_id)
        transcripts_id = find_or_create_child(svc, "transcripts", parent_folder_id)
        run_folder_id = find_or_create_child(svc, run_dir.name, transcripts_id)

        uploaded: list[str] = []
        for fname in (filenames or UPLOAD_FILES):
            f = run_dir / fname
            if not f.exists():
                continue
            mime = _MIME.get(f.suffix, "text/plain")
            media = MediaFileUpload(str(f), mimetype=mime, resumable=False)
            svc.files().create(
                body={"name": fname, "parents": [run_folder_id]},
                media_body=media,
                fields="id",
            ).execute()
            uploaded.append(fname)
    except Exception as e:  # noqa: BLE001 — surface as our own type, caller decides
        raise DriveUploadError(f"Drive upload failed: {type(e).__name__}: {e}") from e

    return UploadResult(
        folder_id=run_folder_id,
        folder_url=f"https://drive.google.com/drive/folders/{run_folder_id}",
        uploaded=uploaded,
    )


def append_run_index(
    run_dir: Path,
    scenario_id: str,
    drive_url: str | None,
    extra: dict | None = None,
    index_path: Path | None = None,
) -> Path:
    """Append one line to the local runs.jsonl index.

    Written even when Drive is unconfigured or failed, so the box always has a
    complete local record of what ran.
    """
    index_path = Path(index_path or LOCAL_INDEX)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "run_id": Path(run_dir).name,
        "scenario_id": scenario_id,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "local_path": str(run_dir),
        "drive_url": drive_url,
        **(extra or {}),
    }
    with index_path.open("a") as fh:
        fh.write(json.dumps(row, default=str) + "\n")
    return index_path
