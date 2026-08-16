"""Drive credentials for the harness — REUSES Eura's existing production token.

There is no harness-specific OAuth flow, and there must never be one. The refresh
token in `backend/.env` (`GOOGLE_OAUTH_REFRESH_TOKEN`) is the SAME credential
serving live Visual-QA uploads in prod — see `backend/services/visual_qa_service.py`
(`_drive_oauth_credentials`) and `backend/board_mcp/drive_images.py` (`_client`),
which build the identical object from the identical three env vars.

Minting a second token is not additive. Google issues a refresh token only on the
FIRST approval, so a re-mint returns none and sends you to revoke the app at
myaccount.google.com — which kills prod uploads until the new token is deployed
everywhere (`backend/scripts/visual_qa_drive_auth.py`, lines 57-60). Hence: read
the existing values, refresh, use. Never write them, never widen them.

THE SCOPE TRAP, because it decides where the harness folder may come from:
  drive.file      — CREATE/UPLOAD, but reaches ONLY files and folders THIS APP
                    created. A folder made by hand in the browser is invisible to
                    every call in this package, which is why `ensure_harness_folder`
                    creates it through the API and caches the id it gets back.
  drive.readonly  — READ anything in the account, including hand-made folders.
                    Granted on the same token, and it makes the search in
                    `ensure_harness_folder` able to SEE a hand-made "eura-harness"
                    that it could not then WRITE into (writes would 403). If that
                    ever happens the smoke test is where it surfaces; the fix is to
                    trash the hand-made folder, not to widen anything.
"""

from __future__ import annotations

import os
from pathlib import Path

# harness/drive_uploader/auth.py -> repo root
REPO_ROOT = Path(__file__).resolve().parents[2]

FOLDER_NAME = "eura-harness"
FOLDER_MIME = "application/vnd.google-apps.folder"
FOLDER_ID_CACHE = Path.home() / ".eura-harness-folder-id"

_ENV_KEYS = ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REFRESH_TOKEN")


class DriveNotConfigured(RuntimeError):
    """Credentials are absent — the caller should SKIP the upload, not fail the run."""


class DriveUploadError(RuntimeError):
    """Drive was configured but the call failed (dead token, API error)."""


def _env_file_candidates():
    """Where the GOOGLE_OAUTH_* values may live, most authoritative first.

    `backend/.env` is the real home of these on both the EC2 box and a dev
    checkout — the harness is a second reader of the backend's credentials, not
    an owner of its own. The `.env.harness` fallbacks exist for the local MCP on
    a machine where only the harness half of the repo is configured.
    """
    override = os.getenv("EURA_HARNESS_ENV_FILE")
    if override:
        yield Path(override).expanduser()
    yield REPO_ROOT / "backend" / ".env"
    yield REPO_ROOT / ".env.harness"
    yield REPO_ROOT / "harness" / ".env"
    yield REPO_ROOT / ".env"


def _hydrate_env() -> None:
    """Pull ONLY the three OAuth vars out of the first env file that has them.

    Deliberately not `load_dotenv(backend/.env)`: that file also holds the prod DB
    password, the JWT secret and every API key, and a harness process has no
    business carrying those in its environment. Values already present in the real
    environment always win — nothing here overrides a deployment.
    """
    if all(os.getenv(k, "").strip() for k in _ENV_KEYS):
        return

    for path in _env_file_candidates():
        if not path.exists():
            continue
        try:
            from dotenv import dotenv_values

            values = dotenv_values(path)
        except ImportError:  # no python-dotenv on this box — parse the three lines by hand
            values = {}
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip('"').strip("'")

        found = False
        for key in _ENV_KEYS:
            val = (values.get(key) or "").strip()
            if val and not os.getenv(key, "").strip():
                os.environ[key] = val
                found = True
        if found:
            return


def load_credentials():
    """Build refreshed OAuth credentials from the existing prod refresh token.

    Raises DriveNotConfigured when the vars are absent (skip, don't fail) and
    DriveUploadError when they are present but Google refuses them (revoked token).
    """
    _hydrate_env()
    missing = [k for k in _ENV_KEYS if not os.getenv(k, "").strip()]
    if missing:
        raise DriveNotConfigured(
            f"missing Drive credentials: {', '.join(missing)}. They live in backend/.env "
            "(the same values the Visual-QA pipeline uses) — do NOT mint a new token."
        )

    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
    except ImportError as e:  # pragma: no cover - depends on the venv
        raise DriveNotConfigured(f"google auth libraries not installed: {e}") from e

    creds = Credentials(
        token=None,
        refresh_token=os.environ["GOOGLE_OAUTH_REFRESH_TOKEN"].strip(),
        client_id=os.environ["GOOGLE_OAUTH_CLIENT_ID"].strip(),
        client_secret=os.environ["GOOGLE_OAUTH_CLIENT_SECRET"].strip(),
        token_uri="https://oauth2.googleapis.com/token",
        # `scopes=` is deliberately omitted, matching board_mcp/drive_images._client().
        # The grant lives on the token, not on this object; naming a scope list that
        # differs from what was granted makes the refresh fail with "Scope has changed"
        # instead of simply working.
    )
    try:
        creds.refresh(Request())
    except Exception as e:  # noqa: BLE001 — surface as our own type, caller decides
        raise DriveUploadError(
            f"Drive token refresh failed: {type(e).__name__}: {e}. The refresh token may have "
            "been revoked — check with the founder BEFORE re-minting; that same token serves "
            "the live Visual-QA pipeline."
        ) from e
    return creds


def drive_service(creds=None):
    from googleapiclient.discovery import build

    return build("drive", "v3", credentials=creds or load_credentials(), cache_discovery=False)


def _cached_folder_id() -> str | None:
    try:
        return FOLDER_ID_CACHE.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def ensure_harness_folder(svc, folder_id: str | None = None) -> str:
    """Return the `eura-harness/` Drive folder id, creating it via the API if needed.

    Resolution order — explicit arg, EURA_HARNESS_DRIVE_FOLDER_ID, the local cache
    file, a search by name, and only then a create.

    The search before the create is not redundant: `visual_qa_drive_auth.py` created
    its folder unconditionally, and a second run left a DUPLICATE folder in Drive
    whose id pointed at nothing (board #516). Losing this cache file must not orphan
    every transcript already uploaded.
    """
    fid = folder_id or os.getenv("EURA_HARNESS_DRIVE_FOLDER_ID", "").strip() or _cached_folder_id()
    if fid:
        return fid

    q = f"name = '{FOLDER_NAME}' and mimeType = '{FOLDER_MIME}' and trashed = false"
    found = svc.files().list(q=q, spaces="drive", fields="files(id)", pageSize=1).execute().get("files", [])
    if found:
        fid = found[0]["id"]
    else:
        meta = {"name": FOLDER_NAME, "mimeType": FOLDER_MIME}
        fid = svc.files().create(body=meta, fields="id").execute()["id"]

    try:
        FOLDER_ID_CACHE.write_text(fid, encoding="utf-8")
        FOLDER_ID_CACHE.chmod(0o600)
    except OSError:
        pass  # a cache we cannot write is a slower lookup, not a failed run
    return fid


def find_or_create_child(svc, name: str, parent_id: str) -> str:
    """Idempotent child folder — `transcripts/` and the per-run folders both use it."""
    q = f"name = '{name}' and mimeType = '{FOLDER_MIME}' and '{parent_id}' in parents and trashed = false"
    found = svc.files().list(q=q, spaces="drive", fields="files(id)", pageSize=1).execute().get("files", [])
    if found:
        return found[0]["id"]
    meta = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]}
    return svc.files().create(body=meta, fields="id").execute()["id"]
