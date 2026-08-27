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

    python scripts/visual_qa_drive_auth.py --check     # no browser; needs GOOGLE_OAUTH_* in the env

--check answers the only question a re-mint is ever about: what does the token IN THE ENV
actually reach? It refreshes and prints the scopes Google says were granted, then lists the
folders that credential can see. Worth having because the failure it diagnoses is silent —
a too-narrow token authenticates perfectly and simply reports that a folder you are looking
at in the browser does not exist. Run it wherever the creds live (Railway shell, a machine
with backend/.env) before and after swapping a freshly minted token in.

Where the client-secret file comes from (mira account, console.cloud.google.com,
EURA project): APIs & Services -> Credentials -> Create Credentials ->
OAuth client ID -> Application type "Desktop app" -> download JSON.
Before that, the OAuth consent screen must exist AND be PUBLISHED ("In
production") — an app left in Testing mode expires its refresh tokens every
7 days, which would silently kill uploads weekly.
"""

import json
import os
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


def check() -> int:
    """What the live refresh token reaches, as Google reports it — no browser, no re-mint."""
    missing = [
        v
        for v in ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REFRESH_TOKEN")
        if not os.getenv(v)
    ]
    if missing:
        print(f"Not set in this environment: {', '.join(missing)}. Run this where the creds live.")
        return 1

    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    # No scopes named, for the same reason visual_qa_service._drive_oauth_credentials names none:
    # asking for scopes narrows the issued token, and the point here is to observe the grant.
    creds = Credentials(
        token=None,
        refresh_token=os.environ["GOOGLE_OAUTH_REFRESH_TOKEN"],
        client_id=os.environ["GOOGLE_OAUTH_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_OAUTH_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
    )
    request = Request()
    creds.refresh(request)

    # tokeninfo, NOT creds.granted_scopes. google-auth fills granted_scopes only inside a branch
    # guarded by `if scopes and "scope" in grant_response` — so a credential that names no scopes
    # (which is the whole point here) leaves it EMPTY, and an empty list reads exactly like "readonly
    # was not granted". That is the same silent-narrow failure this script is meant to detect, so the
    # detector cannot rely on it. tokeninfo asks Google what the access token actually carries.
    resp = request(
        url="https://oauth2.googleapis.com/tokeninfo?access_token=" + creds.token,
        method="GET",
    )
    if resp.status != 200:
        print(f"tokeninfo returned {resp.status} — cannot read the grant. Body: {resp.data[:200]!r}")
        return 1
    granted = sorted(json.loads(resp.data).get("scope", "").split())
    print("Granted scopes:")
    for s in granted:
        print(f"  {s}")

    readonly = "https://www.googleapis.com/auth/drive.readonly" in granted
    print(
        "\nHand-uploaded photos ARE reachable — drive.readonly is granted."
        if readonly
        else "\nHand-uploaded photos are NOT reachable: drive.readonly is missing, so this token sees\n"
        "only what the app itself created. Re-mint (run this script with the client-secret json)."
    )

    # The folder the board viewer actually wants, by name — not a dump of every visible folder. The
    # account holds hundreds of app-created coach-* run folders, so a listing is capped by paging and
    # proves nothing either way; asking for THIS one answers the question.
    target = os.getenv("EURA_TEST_IMAGES_FOLDER_ID") or "Eura Test Images"
    drive = build("drive", "v3", credentials=creds, cache_discovery=False)
    hits = (
        drive.files()
        .list(
            q=("mimeType='application/vnd.google-apps.folder' and trashed=false and name=" + json.dumps(target)),
            fields="files(id,name)",
            pageSize=10,
        )
        .execute()
        .get("files", [])
    )
    if hits:
        print(f"\n{target!r} is visible: " + ", ".join(f"{f['name']} ({f['id']})" for f in hits))
    else:
        print(
            f"\n{target!r} is NOT visible to this credential."
            + ("" if readonly else " Expected — the scope is too narrow. Re-mint.")
        )
    return 0 if readonly else 1


def main() -> int:
    if len(sys.argv) == 2 and sys.argv[1] == "--check":
        return check()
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
