"""One-time OAuth mint for the visual-QA Drive uploader. Run LOCALLY, once.

Why this exists: a Google service account cannot own Drive files (zero storage
quota), so the pipeline uploads AS the mira Google account instead. This script
does the one-time handshake: opens a browser, you log in as the mira account and
approve, and it prints the four env values Railway needs. It also CREATES the QA
folder via the API — required, because the drive.file scope only reaches
folders/files this app itself created (a hand-made Drive folder is invisible to it).

Usage:
    pip install google-auth-oauthlib        # script-only dep, not needed on Railway
    cd backend
    python scripts/visual_qa_drive_auth.py path/to/oauth_client_secret.json

Where the client-secret file comes from (mira account, console.cloud.google.com,
EURA project): APIs & Services -> Credentials -> Create Credentials ->
OAuth client ID -> Application type "Desktop app" -> download JSON.
Before that, the OAuth consent screen must exist AND be PUBLISHED ("In
production") — an app left in Testing mode expires its refresh tokens every
7 days, which would silently kill uploads weekly.
"""

import json
import sys

# BOTH scopes, and the pairing is load-bearing (board #516):
#   drive.file     — CREATE and UPLOAD. The Visual-QA pipeline uploads outfit photos with THIS TOKEN
#                    (visual_qa_service._drive_creds), so dropping it would silently kill those
#                    uploads: the token would still authenticate and every write would 403.
#   drive.readonly — READ anything in the account, including folders MADE BY HAND in the browser.
#                    drive.file alone reaches only app-created files, which is why photos dragged
#                    into Drive were invisible to the board viewer.
# Re-minting with readonly ALONE would trade one capability for the other. Ask for both.
SCOPES = [
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/drive.readonly",
]
FOLDER_NAME = "Eura Visual QA (pipeline)"


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    client_secret_path = sys.argv[1]

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("Missing script dependency. Run:  pip install google-auth-oauthlib")
        return 1
    from googleapiclient.discovery import build

    print("A browser will open — LOG IN AS THE MIRA ACCOUNT and approve.")
    print('(If Google warns the app is unverified: Advanced -> "Go to ... (unsafe)" -> Allow.)')
    flow = InstalledAppFlow.from_client_secrets_file(client_secret_path, SCOPES)
    # prompt="consent" FORCES a new refresh token (board #516). Google issues one only on the FIRST
    # approval otherwise, so RE-MINTING to widen scopes returns none and sends you to revoke the app
    # at myaccount.google.com — which breaks the live pipeline until you finish. With this, a re-mint
    # is safe and repeatable: the old token keeps working until you swap it in.
    creds = flow.run_local_server(port=0, prompt="consent")

    if not creds.refresh_token:
        print(
            "\nNo refresh token returned — Google only issues one on the FIRST approval.\n"
            "Revoke the app at https://myaccount.google.com/permissions and run this again."
        )
        return 1

    drive = build("drive", "v3", credentials=creds, cache_discovery=False)
    # REUSE the folder if it exists (board #516). This created one unconditionally, so re-running —
    # which widening scopes requires — left a DUPLICATE "Eura Visual QA (pipeline)" in Drive and
    # printed a new id. Pasting that id into VISUAL_QA_DRIVE_FOLDER_ID would point the pipeline at an
    # empty folder and orphan every photo already uploaded. Idempotent now.
    existing = (
        drive.files()
        .list(
            q=(f"mimeType='application/vnd.google-apps.folder' and trashed=false and name='{FOLDER_NAME}'"),
            fields="files(id,webViewLink)",
            pageSize=1,
        )
        .execute()
        .get("files", [])
    )
    if existing:
        folder = existing[0]
        print(f"Reusing the existing {FOLDER_NAME!r} folder - id unchanged, nothing orphaned.")
    else:
        folder = (
            drive.files()
            .create(
                body={"name": FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"},
                fields="id,webViewLink",
            )
            .execute()
        )
    # Anyone-with-link viewer on the folder: cofounder + Sheet previews work without
    # per-file permission calls (files inherit).
    drive.permissions().create(fileId=folder["id"], body={"type": "anyone", "role": "reader"}).execute()

    with open(client_secret_path, encoding="utf-8") as f:
        client_config = next(iter(json.load(f).values()))

    print("\n=== Paste these into Railway -> Variables ===\n")
    print(f"GOOGLE_OAUTH_CLIENT_ID={client_config['client_id']}")
    print(f"GOOGLE_OAUTH_CLIENT_SECRET={client_config['client_secret']}")
    print(f"GOOGLE_OAUTH_REFRESH_TOKEN={creds.refresh_token}")
    print(f"VISUAL_QA_DRIVE_FOLDER_ID={folder['id']}")
    print(f"\nFolder (bookmark it): {folder.get('webViewLink', '')}")
    print("The old hand-made Drive folder is unused now — delete it or ignore it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
