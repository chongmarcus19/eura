"""
Pinterest Integration API Routes — Milestone 1.

Handles Pinterest OAuth flow with persistent token storage:
- Connect Pinterest account (OAuth initiation)
- OAuth callback (token exchange + storage, NO background scan)
- List boards with fashion confidence (for user selection)
- Start onboarding scan (async, returns 202)
- Get onboarding status (for polling)
- Disconnect (clears connection + pinterest signals)

Key change from pre-Milestone 1:
    OLD: callback → discard token → immediate background sync
    NEW: callback → store token → redirect. Scan starts later via POST /onboard
"""

import base64
import hashlib
import hmac
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from api.auth import get_current_user
from api.models import (
    PinterestBoardScanModel,
    PinterestConnectionModel,
    StyleDNAModel,
    StyleSignalModel,
)
from services.pinterest import BoardFilter, PinterestClient, PinterestOAuth
from services.pinterest.client import PinterestAPIError
from services.pinterest.oauth import PinterestOAuthError
from services.pinterest.sync import manual_sync_background, onboarding_scan_background
from utils.config import PINTEREST_CONFIG, is_pinterest_configured

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/pinterest", tags=["Pinterest Integration"])


# =============================================================================
# Request/Response Models
# =============================================================================


class ConnectResponse(BaseModel):
    auth_url: str
    state: str


class OnboardRequest(BaseModel):
    board_ids: list[str]


class BoardInfo(BaseModel):
    id: str
    name: str
    pin_count: int
    is_fashion: bool
    fashion_confidence: float


class OnboardingStatusResponse(BaseModel):
    has_pinterest_data: bool
    onboarding_status: str | None = None  # pending | scanning | complete | failed
    onboarding_completed: bool = False
    pins_scanned_count: int = 0
    mira_board_id: str | None = None
    last_synced_at: str | None = None
    failure_reason: str | None = None  # insufficient_scopes | board_deleted | api_error


# =============================================================================
# Helper Functions
# =============================================================================


def require_pinterest_configured():
    if not is_pinterest_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Pinterest integration is not configured. Set PINTEREST_APP_ID, PINTEREST_APP_SECRET, and PINTEREST_REDIRECT_URI.",
        )


def get_pinterest_oauth() -> PinterestOAuth:
    return PinterestOAuth(
        client_id=PINTEREST_CONFIG["app_id"],
        client_secret=PINTEREST_CONFIG["app_secret"],
        redirect_uri=PINTEREST_CONFIG["redirect_uri"],
    )


# ---------------------------------------------------------------------------
# HMAC-signed OAuth state (stateless CSRF protection)
# ---------------------------------------------------------------------------
_STATE_MAX_AGE_SECONDS = 600  # 10 minutes


def _get_signing_key() -> bytes:
    """Return the signing key for OAuth state tokens."""
    from api.auth import JWT_SECRET_KEY

    if not JWT_SECRET_KEY:
        raise RuntimeError("JWT_SECRET_KEY is not set — cannot sign OAuth state tokens")
    return JWT_SECRET_KEY.encode()


def _sign_oauth_state(user_id: str) -> str:
    """Build a signed, tamper-proof OAuth state token.

    Format: base64(user_id):nonce:timestamp:signature
    The signature = HMAC-SHA256(key, "base64(user_id):nonce:timestamp").
    """
    user_id_encoded = base64.urlsafe_b64encode(user_id.encode()).decode()
    nonce = secrets.token_urlsafe(24)
    ts = str(int(time.time()))
    payload = f"{user_id_encoded}:{nonce}:{ts}"
    sig = hmac.new(_get_signing_key(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def _verify_oauth_state(state: str) -> str | None:
    """Verify the HMAC signature and expiry of an OAuth state token.

    Returns the user_id on success, or None on failure.
    """
    parts = state.split(":")
    if len(parts) != 4:
        return None

    user_id_encoded, nonce, ts_str, sig = parts

    # Verify signature
    payload = f"{user_id_encoded}:{nonce}:{ts_str}"
    expected_sig = hmac.new(_get_signing_key(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        logger.warning("[Pinterest State] HMAC signature mismatch — possible forgery")
        return None

    # Check expiry
    try:
        ts = int(ts_str)
    except ValueError:
        return None
    if time.time() - ts > _STATE_MAX_AGE_SECONDS:
        logger.warning("[Pinterest State] State token expired")
        return None

    # Decode user_id
    try:
        user_id = base64.urlsafe_b64decode(user_id_encoded).decode()
    except Exception:
        return None

    return user_id


async def _get_valid_access_token(user_id: str) -> str:
    """
    Get a valid Pinterest access token for the user.
    Refreshes the token if it has expired.

    Raises HTTPException if no connection or refresh fails.
    """
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    conn_model = PinterestConnectionModel(db)
    connection = conn_model.get_connection(user_id)

    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Pinterest connection found. Please connect Pinterest first.",
        )

    access_token = connection["access_token"]
    expires_at = connection.get("token_expires_at")

    # Check if token is expired (or will expire in the next 5 minutes)
    if expires_at:
        try:
            try:
                exp = datetime.fromisoformat(expires_at) if isinstance(expires_at, str) else expires_at
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                needs_refresh = exp < datetime.now(timezone.utc) + timedelta(minutes=5)
            except (ValueError, TypeError, AttributeError) as e:
                logger.warning(f"[Pinterest] Malformed token_expires_at={expires_at!r}, forcing refresh: {e}")
                needs_refresh = True

            if needs_refresh:
                logger.info(f"[Pinterest] Token expired for user {user_id[:8]}, refreshing...")
                refresh_token = connection.get("refresh_token")
                if not refresh_token:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Pinterest token expired and no refresh token available. Please reconnect.",
                    )
                oauth = get_pinterest_oauth()
                new_tokens = await oauth.refresh_access_token(refresh_token)

                conn_model.update_token(
                    user_id=user_id,
                    access_token=new_tokens["access_token"],
                    refresh_token=new_tokens.get("refresh_token"),
                    token_expires_at=new_tokens.get("expires_at"),
                )
                access_token = new_tokens["access_token"]
                logger.info(f"[Pinterest] Token refreshed for user {user_id[:8]}")
        except PinterestOAuthError as e:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Failed to refresh Pinterest token: {e.message}. Please reconnect.",
            )

    return access_token


# =============================================================================
# Routes
# =============================================================================


@router.get("/status", response_model=OnboardingStatusResponse)
async def get_pinterest_status(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Get Pinterest onboarding status.

    Frontend polls this endpoint after POST /onboard to track scan progress.
    Also called on app mount to detect if onboarding completed while app was closed.
    """
    user_id = current_user["user_id"]

    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    conn_model = PinterestConnectionModel(db)
    connection = conn_model.get_connection(user_id)

    if not connection:
        return {
            "has_pinterest_data": False,
            "onboarding_status": None,
            "onboarding_completed": False,
            "pins_scanned_count": 0,
            "mira_board_id": None,
            "last_synced_at": None,
            "failure_reason": None,
        }

    return {
        "has_pinterest_data": True,
        "onboarding_status": connection.get("onboarding_status", "pending"),
        "onboarding_completed": connection.get("onboarding_completed", False),
        "pins_scanned_count": connection.get("pins_scanned_count", 0),
        "mira_board_id": connection.get("mira_board_id"),
        "last_synced_at": connection.get("last_synced_at"),
        "failure_reason": connection.get("last_sync_error"),
    }


@router.post("/connect")
async def connect_pinterest(
    current_user: dict = Depends(get_current_user),
    _: None = Depends(require_pinterest_configured),
) -> dict[str, Any]:
    """
    Initiate Pinterest OAuth flow.

    Returns an authorization URL that the frontend should open in a browser.
    After authorization, Pinterest redirects to /callback which stores the token.
    """
    try:
        user_id = current_user["user_id"]
        logger.info(f"[Pinterest Connect] Starting OAuth for user: {user_id}")

        oauth = get_pinterest_oauth()

        # Build HMAC-signed state token (stateless CSRF protection)
        signed_state = _sign_oauth_state(user_id)
        auth_url, state = oauth.get_authorization_url(state=signed_state)

        logger.info(f"[Pinterest Connect] Auth URL generated for user {user_id}")
        return {"success": True, "data": {"auth_url": auth_url, "state": state}, "error": None}

    except RuntimeError as e:
        logger.error(f"[Pinterest Connect] Config error: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Pinterest integration is misconfigured. Please contact support.",
        )
    except PinterestOAuthError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate authorization URL: {e.message}",
        )


@router.get("/callback", response_class=HTMLResponse)
async def pinterest_callback(
    request: Request,
    code: str = Query(..., description="Authorization code from Pinterest"),
    state: str = Query(..., description="State token with user_id"),
    error: str | None = Query(None),
    error_description: str | None = Query(None),
):
    """
    Pinterest OAuth callback — exchanges code for tokens and STORES them.

    This endpoint:
    1. Exchanges code for access + refresh tokens
    2. Stores tokens in pinterest_connections table
    3. Redirects to app via deep link (does NOT start background scan)
    4. Scan is triggered later by POST /pinterest/onboard after user picks boards
    """
    logger.info(f"[Pinterest Callback] Received — code: {code[:20]}..., state: {state}")

    if error:
        logger.error(f"[Pinterest Callback] OAuth error: {error} — {error_description}")
        return _callback_error_html(f"Pinterest authorization failed: {error_description or error}")

    try:
        # Verify HMAC-signed state token (CSRF protection)
        user_id = _verify_oauth_state(state)
        if not user_id:
            logger.error("[Pinterest Callback] State verification failed")
            return _callback_error_html("Invalid or expired state token — please try connecting again")

        logger.info(f"[Pinterest Callback] Verified user_id: {user_id}")

        # Exchange code for tokens
        oauth = get_pinterest_oauth()
        tokens = await oauth.exchange_code_direct(code)
        logger.info("[Pinterest Callback] Tokens received successfully")

        access_token = tokens["access_token"]
        refresh_token = tokens.get("refresh_token")
        expires_at = tokens.get("expires_at")

        # Optionally fetch Pinterest user info
        pinterest_user_id = None
        pinterest_username = None
        try:
            client = PinterestClient(access_token)
            user_info = await client.get_user_account()
            pinterest_user_id = user_info.get("id") or user_info.get("username")
            pinterest_username = user_info.get("username")
        except Exception as e:
            logger.warning(f"[Pinterest Callback] Could not fetch user info: {e}")

        # Store connection (upsert)
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()
        conn_model = PinterestConnectionModel(db)
        conn_model.upsert_connection(
            user_id=user_id,
            access_token=access_token,
            refresh_token=refresh_token,
            token_expires_at=expires_at,
            pinterest_user_id=pinterest_user_id,
            pinterest_username=pinterest_username,
        )
        logger.info(f"[Pinterest Callback] Connection stored for user {user_id}")

        # Stamp pinterest_connected_at so Profile "Complete Your Profile" hides
        try:
            with db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    UPDATE users SET pinterest_connected_at = NOW()
                    WHERE user_id = %s AND pinterest_connected_at IS NULL
                """,
                    (user_id,),
                )
        except Exception as e:
            logger.warning(f"[Pinterest Callback] Could not stamp pinterest_connected_at: {e}")

        # Redirect to app — scan has NOT started yet
        return _callback_success_html()

    except PinterestOAuthError as e:
        logger.error(f"[Pinterest Callback] OAuth exchange failed: {e.message}")
        return _callback_error_html("Connection failed — please try again.")
    except Exception:
        logger.exception("[Pinterest Callback] Unexpected error")
        return _callback_error_html("Something went wrong. Please try again.")


@router.get("/boards")
async def get_boards(
    current_user: dict = Depends(get_current_user),
    _: None = Depends(require_pinterest_configured),
) -> dict[str, Any]:
    """
    Get user's Pinterest boards with fashion confidence scores.

    Requires a stored Pinterest connection with a valid token.
    Returns boards sorted by fashion_confidence descending.
    Boards with confidence > 0.5 are recommended for selection.
    """
    user_id = current_user["user_id"]
    access_token = await _get_valid_access_token(user_id)

    try:
        client = PinterestClient(access_token)
        raw_boards = await client.get_boards()

        # Run through board filter for fashion scoring
        board_filter = BoardFilter()
        scored = board_filter.filter_fashion_boards(raw_boards, min_confidence=0.0)

        boards = []
        for board in scored:
            boards.append(
                {
                    "id": board.get("id"),
                    "name": board.get("name", "Untitled"),
                    "pin_count": board.get("pin_count", 0),
                    "is_fashion": board.get("is_fashion", False),
                    "fashion_confidence": round(board.get("fashion_confidence", 0.0), 2),
                    "cover_image_url": board.get("media", {}).get("image_cover_url"),
                }
            )

        # Sort by fashion confidence, highest first
        boards.sort(key=lambda b: b["fashion_confidence"], reverse=True)

        logger.info(f"[Pinterest Boards] Returned {len(boards)} boards for user {user_id[:8]}")
        return {"success": True, "data": {"boards": boards}, "error": None}

    except PinterestAPIError as e:
        logger.error(f"Pinterest API error: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to fetch data from Pinterest",
        )


@router.post("/onboard", status_code=status.HTTP_202_ACCEPTED)
async def start_onboarding(
    body: OnboardRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    _: None = Depends(require_pinterest_configured),
) -> dict[str, Any]:
    """
    Start asynchronous Pinterest onboarding scan.

    Accepts selected board_ids (max 5). Returns 202 immediately.
    The scan runs as a BackgroundTask — frontend polls GET /status.

    Pipeline (runs in background):
    1. Fetch pins from selected boards (up to 200 total)
    2. Download images in parallel
    3. FashionCLIP pre-filter (skip non-fashion pins)
    4. GPT-4V extraction per fashion pin → style_signals
    5. Compute taste profile
    6. Set onboarding_status = 'complete'
    """
    user_id = current_user["user_id"]
    board_ids = body.board_ids[:5]  # Cap at 5 boards

    if not board_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one board_id is required.",
        )

    access_token = await _get_valid_access_token(user_id)

    # Queue the background scan
    background_tasks.add_task(
        onboarding_scan_background,
        user_id=user_id,
        access_token=access_token,
        board_ids=board_ids,
    )
    logger.info(f"[Pinterest Onboard] Queued scan for user {user_id[:8]}, boards={board_ids}")

    return {"success": True, "data": {"message": "Onboarding scan started", "boards": len(board_ids)}, "error": None}


@router.post("/create-board", status_code=status.HTTP_202_ACCEPTED)
async def create_mira_board(
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    _: None = Depends(require_pinterest_configured),
) -> dict[str, Any]:
    """
    Create the Mira Style board if it doesn't exist.

    Called by frontend when user views TasteProfile and no board exists.
    Runs in background — frontend polls GET /status for mira_board_id.
    """
    user_id = current_user["user_id"]

    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    conn_model = PinterestConnectionModel(db)
    connection = conn_model.get_connection(user_id)

    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Pinterest connection found.",
        )

    if connection.get("mira_board_id"):
        return {
            "success": True,
            "data": {"message": "Board already exists", "mira_board_id": connection["mira_board_id"]},
            "error": None,
        }

    access_token = await _get_valid_access_token(user_id)

    from services.pinterest.sync import _create_and_seed_eura_board

    background_tasks.add_task(
        _create_and_seed_eura_board,
        user_id=user_id,
        access_token=access_token,
        db=db,
    )
    logger.info(f"[Pinterest] Queued Eura board creation for user {user_id[:8]}")

    return {"success": True, "data": {"message": "Board creation started"}, "error": None}


@router.post("/sync", status_code=status.HTTP_202_ACCEPTED)
async def trigger_sync(
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    _: None = Depends(require_pinterest_configured),
) -> dict[str, Any]:
    """
    Trigger manual sync of the Mira Style board.

    Diffs the Mira board's current pins against stored signals:
    - New pins on board → download, extract, store as signals
    - Removed pins → delete corresponding signals
    - Recomputes taste profile

    Returns 202 immediately. Frontend polls GET /status for progress.
    Returns 409 if a sync is already in progress.
    """
    user_id = current_user["user_id"]

    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    conn_model = PinterestConnectionModel(db)
    connection = conn_model.get_connection(user_id)

    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Pinterest connection found. Please connect Pinterest first.",
        )

    if not connection.get("onboarding_completed") and not connection.get("mira_board_id"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Complete onboarding before syncing.",
        )

    if connection.get("onboarding_status") == "scanning":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A sync is already in progress.",
        )

    access_token = await _get_valid_access_token(user_id)

    background_tasks.add_task(
        manual_sync_background,
        user_id=user_id,
        access_token=access_token,
    )
    logger.info(f"[Pinterest Sync] Queued manual sync for user {user_id[:8]}")

    return {"success": True, "data": {"message": "Sync started"}, "error": None}


@router.delete("/disconnect")
async def disconnect_pinterest(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Disconnect Pinterest and clean up associated data.

    Deletes:
    - pinterest_connections row (tokens)
    - pinterest_board_scans for this user
    - style_signals with source='pinterest'

    Preserves:
    - style_signals with source='upload'
    - closet data
    - style DNA (existing scoring pipeline data)
    """
    user_id = current_user["user_id"]

    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()

    conn_model = PinterestConnectionModel(db)
    board_scan_model = PinterestBoardScanModel(db)
    signal_model = StyleSignalModel(db)

    connection = conn_model.get_connection(user_id)
    if not connection:
        return {"success": True, "data": {"message": "No Pinterest connection to remove"}, "error": None}

    # Delete in order: signals → board scans → connection
    signals_deleted = signal_model.delete_signals_by_source(user_id, "pinterest")
    scans_deleted = board_scan_model.delete_scans_for_user(user_id)
    conn_model.delete_connection(user_id)

    logger.info(
        f"[Pinterest Disconnect] user={user_id[:8]}: "
        f"connection deleted, {scans_deleted} board scans, {signals_deleted} signals removed"
    )

    return {
        "success": True,
        "data": {
            "message": "Pinterest disconnected",
            "signals_deleted": signals_deleted,
            "scans_deleted": scans_deleted,
        },
        "error": None,
    }


# =============================================================================
# Legacy / compatibility endpoints
# =============================================================================


@router.get("/style-dna")
async def get_style_dna(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Get user's current style DNA (legacy endpoint, kept for compatibility).
    """
    user_id = current_user["user_id"]
    style_dna_model = StyleDNAModel()
    style_dna = style_dna_model.get_style_dna(user_id)

    if not style_dna:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Style DNA not found.",
        )

    return {
        "success": True,
        "data": {
            "userId": style_dna["userId"],
            "hasEmbedding": style_dna.get("embedding") is not None,
            "stylePreferences": style_dna["stylePreferences"],
            "colorPreferences": style_dna["colorPreferences"],
            "source": style_dna["source"],
            "itemCount": style_dna["itemCount"],
            "clusterCount": style_dna["clusterCount"],
            "confidence": style_dna["confidence"],
            "lastSyncedAt": style_dna["lastSyncedAt"],
            "createdAt": style_dna["createdAt"],
            "updatedAt": style_dna["updatedAt"],
        },
        "error": None,
    }


# =============================================================================
# Callback HTML Templates
# =============================================================================


def _callback_success_html() -> HTMLResponse:
    """HTML page shown after successful OAuth — redirects to app via deep link."""
    deep_link = "mira://pinterest-success"
    html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Opening Mira...</title>
    <meta http-equiv="refresh" content="0;url={deep_link}">
    <style>
        body {{
            margin: 0; padding: 0;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            display: flex; align-items: center; justify-content: center;
            min-height: 100vh;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
        }}
        .container {{ text-align: center; padding: 2rem; }}
        .icon {{ font-size: 4rem; margin-bottom: 1rem; animation: pulse 1.5s ease-in-out infinite; }}
        @keyframes pulse {{ 0%, 100% {{ transform: scale(1); opacity: 1; }} 50% {{ transform: scale(1.1); opacity: 0.8; }} }}
        h1 {{ margin: 0 0 0.5rem 0; font-size: 1.5rem; }}
        .spinner {{
            margin: 1.5rem auto; width: 40px; height: 40px;
            border: 4px solid rgba(255,255,255,0.3); border-top-color: white;
            border-radius: 50%; animation: spin 1s linear infinite;
        }}
        @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
        .fallback {{ margin-top: 2rem; display: none; }}
        .btn {{
            display: inline-block; padding: 12px 24px;
            background: white; color: #667eea;
            text-decoration: none; border-radius: 8px; font-weight: 600;
            transition: transform 0.2s;
        }}
        .btn:active {{ transform: scale(0.95); }}
    </style>
</head>
<body>
    <div class="container">
        <div class="icon">&#10003;</div>
        <h1>Pinterest Connected!</h1>
        <p>Opening Mira...</p>
        <div class="spinner"></div>
        <div class="fallback" id="fallback">
            <p style="font-size: 0.9rem; opacity: 0.9;">App didn't open automatically?</p>
            <a href="{deep_link}" class="btn">Open Mira</a>
        </div>
    </div>
    <iframe style="display:none" src="{deep_link}"></iframe>
    <script>
        (function() {{ window.location.href = '{deep_link}'; }})();
        setTimeout(function() {{ window.location.replace('{deep_link}'); }}, 100);
        setTimeout(function() {{
            var a = document.createElement('a');
            a.href = '{deep_link}'; a.style.display = 'none';
            document.body.appendChild(a); a.click();
        }}, 200);
        setTimeout(function() {{ document.getElementById('fallback').style.display = 'block'; }}, 3000);
        setTimeout(function() {{
            if (document.visibilityState === 'visible') window.location.href = '{deep_link}';
        }}, 1500);
    </script>
</body>
</html>"""
    response = HTMLResponse(content=html)
    response.headers["ngrok-skip-browser-warning"] = "true"
    return response


def _callback_error_html(message: str) -> HTMLResponse:
    """HTML page shown after failed OAuth — redirects to app with error."""
    from urllib.parse import quote

    error_encoded = quote(message)
    deep_link = f"mira://pinterest-error?error={error_encoded}"
    html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Connection Failed</title>
    <meta http-equiv="refresh" content="0;url={deep_link}">
    <style>
        body {{
            margin: 0;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            display: flex; align-items: center; justify-content: center;
            min-height: 100vh;
            background: linear-gradient(135deg, #f093fb 0%, #f5576c 100%);
            color: white;
        }}
        .container {{ text-align: center; padding: 2rem; max-width: 400px; }}
        .icon {{ font-size: 4rem; margin-bottom: 1rem; }}
        h1 {{ margin: 0 0 0.5rem 0; font-size: 1.5rem; }}
        p {{ margin: 0.5rem 0; opacity: 0.9; }}
        .btn {{
            display: inline-block; margin-top: 1rem; padding: 12px 24px;
            background: white; color: #f5576c;
            text-decoration: none; border-radius: 8px; font-weight: 600;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="icon">&#10007;</div>
        <h1>Connection Failed</h1>
        <p>{message}</p>
        <p><small>Opening Mira...</small></p>
        <a href="{deep_link}" class="btn" style="display:none" id="fallback">Open Mira</a>
    </div>
    <iframe style="display:none" src="{deep_link}"></iframe>
    <script>
        window.location.href = '{deep_link}';
        setTimeout(function() {{ window.location.replace('{deep_link}'); }}, 100);
        setTimeout(function() {{ document.getElementById('fallback').style.display = 'inline-block'; }}, 2000);
    </script>
</body>
</html>"""
    response = HTMLResponse(content=html)
    response.headers["ngrok-skip-browser-warning"] = "true"
    return response
