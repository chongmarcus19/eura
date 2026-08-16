"""Google Drive upload for harness run artifacts (runs on EC2).

Credentials are Eura's existing production OAuth token, shared with the local MCP
read side — see `auth.py`. Nothing in this package mints or writes credentials.
"""

from .auth import DriveNotConfigured, DriveUploadError, ensure_harness_folder, load_credentials
from .uploader import append_run_index, upload_run

__all__ = [
    "upload_run",
    "append_run_index",
    "ensure_harness_folder",
    "load_credentials",
    "DriveNotConfigured",
    "DriveUploadError",
]
