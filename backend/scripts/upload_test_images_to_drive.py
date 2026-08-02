#!/usr/bin/env python3
"""Upload the clothing_images test set to a Google Drive folder (board #459).

Creates a folder ("Eura Test Images") via the API and uploads every image in data/clothing_images/,
so CD can pull them via the Drive MCP for visual taste reads + harness grading. Uses the same
drive.file OAuth the Visual-QA pipeline uses (the token can only touch files/folders it created).
Makes the folder link-readable so it is accessible; prints the folder id + shareable link.

Usage (from backend/):
  python -m scripts.upload_test_images_to_drive --env <repo>/backend/.env
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
_FOLDER_NAME = "Eura Test Images"
_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def _load_env(path: str) -> None:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"env file not found: {path}")
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))


def _drive():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    cid = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    refresh = os.getenv("GOOGLE_OAUTH_REFRESH_TOKEN", "").strip()
    if not (cid and secret and refresh):
        raise SystemExit("missing GOOGLE_OAUTH_CLIENT_ID / _CLIENT_SECRET / _REFRESH_TOKEN in the env")
    creds = Credentials(
        token=None,
        refresh_token=refresh,
        client_id=cid,
        client_secret=secret,
        token_uri="https://oauth2.googleapis.com/token",
        scopes=SCOPES,
    )
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", default="data/clothing_images")
    ap.add_argument("--folder-name", default=_FOLDER_NAME)
    ap.add_argument("--env", default="../Mira/backend/.env")
    args = ap.parse_args()
    _load_env(args.env)

    imgs = sorted(f for f in Path(args.images).iterdir() if f.suffix.lower() in _MIME)
    if not imgs:
        raise SystemExit(f"no images under {args.images}")

    from googleapiclient.http import MediaFileUpload

    drive = _drive()
    folder = (
        drive.files()
        .create(
            body={"name": args.folder_name, "mimeType": "application/vnd.google-apps.folder"},
            fields="id,webViewLink",
        )
        .execute()
    )
    fid = folder["id"]
    print(f"created folder {args.folder_name!r} -> id={fid}")

    # link-readable so it is accessible without per-account sharing (Marcus confirms the location).
    drive.permissions().create(fileId=fid, body={"type": "anyone", "role": "reader"}).execute()

    for i, img in enumerate(imgs, 1):
        media = MediaFileUpload(str(img), mimetype=_MIME[img.suffix.lower()], resumable=False)
        drive.files().create(body={"name": img.name, "parents": [fid]}, media_body=media, fields="id").execute()
        print(f"  [{i}/{len(imgs)}] uploaded {img.name}")

    link = folder.get("webViewLink") or f"https://drive.google.com/drive/folders/{fid}"
    print(f"\nDONE — {len(imgs)} images in {args.folder_name!r}")
    print(f"folder id:   {fid}")
    print(f"folder link: {link}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
