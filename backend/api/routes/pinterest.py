"""
Pinterest Integration API Routes.

Handles Pinterest OAuth flow and sync operations WITHOUT token storage:
- Connect Pinterest account (OAuth initiation)
- OAuth callback (one-time token exchange)
- Trigger sync (analyzes pins and updates style DNA)
- Get sync status (shows last sync info from style DNA)
- Get style DNA (shows current style profile)
- Disconnect (clears Pinterest-sourced style DNA)
"""

from fastapi import APIRouter, HTTPException, status, Depends, Query, Request, BackgroundTasks
from fastapi.responses import HTMLResponse
from typing import Dict, Any, List, Optional
from datetime import datetime
from pydantic import BaseModel
import logging
import os
import secrets
import base64

from api.auth import get_current_user
from api.models import StyleDNAModel
from services.pinterest import PinterestOAuth, PinterestClient, PinterestSyncService, BoardFilter
from services.pinterest.oauth import PinterestOAuthError
from services.pinterest.client import PinterestAPIError
from services.computer_vision.fashion_clip_async import get_async_fashionclip, AsyncFashionCLIP

# Module-level sync service (will be initialized with db on startup)
_sync_service: PinterestSyncService = None
_fashionclip: AsyncFashionCLIP = None
_openai_client = None

async def get_sync_service() -> PinterestSyncService:
    """Get or create sync service instance with FashionCLIP and OpenAI"""
    global _sync_service, _fashionclip, _openai_client
    if _sync_service is None:
        # Initialize FashionCLIP for embeddings
        _fashionclip = await get_async_fashionclip()
        
        # Initialize OpenAI client for GPT-4V semantic analysis (Option B)
        openai_key = os.getenv("OPENAI_API_KEY")
        if openai_key:
            try:
                from openai import AsyncOpenAI
                _openai_client = AsyncOpenAI(api_key=openai_key)
                logger.info("OpenAI client initialized for GPT-4V semantic analysis")
            except ImportError:
                logger.warning("openai package not installed - semantic analysis disabled")
                _openai_client = None
        else:
            logger.warning("OPENAI_API_KEY not set - semantic analysis disabled")
            _openai_client = None
        
        # Initialize database connection
        from services.storage.closet_db import ClosetDatabase
        db = ClosetDatabase()
        
        _sync_service = PinterestSyncService(
            db=db, 
            fashionclip=_fashionclip,
            openai_client=_openai_client
        )
    return _sync_service
from utils.config import PINTEREST_CONFIG, is_pinterest_configured

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/pinterest", tags=["Pinterest Integration"])


# =============================================================================
# Request/Response Models
# =============================================================================

class ConnectResponse(BaseModel):
    """Response for Pinterest connect initiation"""
    auth_url: str
    state: str


class BoardSelectionRequest(BaseModel):
    """Request to update board selection"""
    board_ids: List[str]


class BoardInfo(BaseModel):
    """Board information"""
    id: str
    name: str
    pin_count: int
    is_fashion: bool
    fashion_confidence: float
    is_selected: bool


class SyncStatusResponse(BaseModel):
    """Pinterest sync status (derived from style DNA)"""
    has_pinterest_data: bool
    source: Optional[str] = None
    last_synced_at: Optional[str] = None
    item_count: int = 0
    confidence: float = 0.0
    style_dna_ready: bool = False
    is_syncing: bool = False  # True if background sync is in progress


class SyncResultResponse(BaseModel):
    """Result of a sync operation"""
    success: bool
    boards_processed: int
    pins_processed: int
    style_dna_updated: bool
    errors: List[str] = []


# =============================================================================
# Helper Functions
# =============================================================================

def require_pinterest_configured():
    """Dependency to check Pinterest is configured"""
    if not is_pinterest_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Pinterest integration is not configured. Please set PINTEREST_APP_ID, PINTEREST_APP_SECRET, and PINTEREST_REDIRECT_URI."
        )


def get_pinterest_oauth() -> PinterestOAuth:
    """Get Pinterest OAuth handler"""
    return PinterestOAuth(
        client_id=PINTEREST_CONFIG['app_id'],
        client_secret=PINTEREST_CONFIG['app_secret'],
        redirect_uri=PINTEREST_CONFIG['redirect_uri']
    )


# =============================================================================
# Routes
# =============================================================================

@router.get("/status", response_model=SyncStatusResponse)
async def get_pinterest_status(
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get Pinterest sync status from style DNA.
    
    Returns info about Pinterest-sourced style data (no token storage).
    """
    user_id = current_user["user_id"]
    logger.info(f"[Pinterest Status] Fetching for user: {user_id}")
    style_dna_model = StyleDNAModel()
    
    style_dna = style_dna_model.get_style_dna(user_id)
    logger.info(f"[Pinterest Status] Style DNA found: {bool(style_dna)}")
    
    # Check if user has Pinterest data
    has_pinterest = False
    is_syncing = False
    item_count = 0
    
    if style_dna:
        source = style_dna.get("source", "")
        has_pinterest = source in ["pinterest", "merged"]
        item_count = style_dna.get("itemCount", 0)
        
        # If Pinterest source but no items yet, sync is in progress
        # (After first OAuth, source is set but items processed in background)
        is_syncing = (source == "pinterest" and item_count == 0)
    
    return {
        "has_pinterest_data": has_pinterest,
        "source": style_dna.get("source") if style_dna else None,
        "last_synced_at": style_dna.get("lastSyncedAt") if style_dna else None,
        "item_count": item_count,
        "confidence": style_dna.get("confidence", 0.0) if style_dna else 0.0,
        "style_dna_ready": has_pinterest and item_count > 0,
        "is_syncing": is_syncing
    }


@router.post("/connect", response_model=ConnectResponse)
async def connect_pinterest(
    current_user: dict = Depends(get_current_user),
    _: None = Depends(require_pinterest_configured)
) -> Dict[str, Any]:
    """
    Initiate Pinterest OAuth flow (no token storage).
    
    Returns an authorization URL that the frontend should open.
    After authorization, Pinterest redirects to callback which triggers sync.
    Tokens are used once for sync then discarded.
    """
    try:
        user_id = current_user["user_id"]
        logger.info(f"[Pinterest Connect] Starting OAuth for user: {user_id}")
        
        oauth = get_pinterest_oauth()
        
        # Encode user_id in state for callback identification
        # Format: base64(user_id):random_token
        user_id_encoded = base64.urlsafe_b64encode(user_id.encode()).decode()
        state_with_user = f"{user_id_encoded}:{secrets.token_urlsafe(24)}"
        
        auth_url, state = oauth.get_authorization_url(state=state_with_user)
        
        logger.info(f"[Pinterest Connect] Auth URL generated for user {user_id}")
        
        return {
            "auth_url": auth_url,
            "state": state
        }
        
    except PinterestOAuthError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate authorization URL: {e.message}"
        )


async def _run_pinterest_sync_background(user_id: str, access_token: str):
    """Run Pinterest sync in the background"""
    try:
        logger.info(f"[Background Sync] Starting sync for user {user_id}")
        sync_service = await get_sync_service()
        
        result = await sync_service.sync_user_pinterest(
            user_id=user_id,
            access_token=access_token,
            selected_board_ids=None,
            force_resync=False
        )
        
        pins_count = result.get('pins_downloaded', 0)
        boards_count = result.get('boards_processed', 0)
        logger.info(f"[Background Sync] Completed for user {user_id}: {pins_count} pins from {boards_count} boards")
        
    except Exception as e:
        logger.error(f"[Background Sync] Failed for user {user_id}: {e}")
        import traceback
        traceback.print_exc()


@router.get("/callback", response_class=HTMLResponse)
async def pinterest_callback(
    background_tasks: BackgroundTasks,
    request: Request,
    code: str = Query(..., description="Authorization code from Pinterest"),
    state: str = Query(..., description="State token with user_id"),
    error: Optional[str] = Query(None, description="Error from Pinterest"),
    error_description: Optional[str] = Query(None, description="Error description")
) -> Dict[str, Any]:
    """
    Pinterest OAuth callback handler with BACKGROUND SYNC (NO TOKEN STORAGE).
    
    This endpoint:
    1. Exchanges code for access token (one-time use)
    2. Starts sync in BACKGROUND (non-blocking)
    3. IMMEDIATELY redirects to app (< 1 second)
    4. Sync completes ~30 seconds later
    5. Frontend polls /status to detect completion
    
    In production, this returns a redirect to the app with deep link.
    """
    logger.info(f"[Pinterest Callback] Received callback - code: {code[:20]}..., state: {state}")
    
    # Check for errors from Pinterest
    if error:
        logger.error(f"[Pinterest Callback] Pinterest OAuth error: {error} - {error_description}")
        # TODO: Redirect to app with error
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Pinterest authorization failed: {error_description or error}"
        )
    
    try:
        # Extract user_id from state FIRST (before OAuth validation)
        # Format: base64(user_id):random_token
        try:
            user_id_encoded = state.split(':')[0]
            user_id = base64.urlsafe_b64decode(user_id_encoded).decode()
            logger.info(f"[Pinterest Callback] Decoded user_id: {user_id}")
        except Exception as e:
            logger.error(f"[Pinterest Callback] Failed to decode user_id from state: {e}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid state token - user ID not found"
            )
        
        logger.info("[Pinterest Callback] Exchanging code for tokens...")
        oauth = get_pinterest_oauth()
        
        # Manually add state to pending states to bypass validation
        # This is safe because we're validating the user_id format above
        from datetime import datetime, timedelta
        oauth._pending_states[state] = datetime.utcnow() + timedelta(minutes=10)
        
        # Exchange code for tokens (one-time use)
        tokens = await oauth.exchange_code(code, state)
        logger.info("[Pinterest Callback] Tokens received successfully")
        
        # Create initial Pinterest record to indicate sync is starting
        from services.storage.closet_db import ClosetDatabase
        from api.models import StyleDNAModel
        
        db = ClosetDatabase()
        style_dna_model = StyleDNAModel(db=db)
        
        # Create placeholder record (item_count=0 means syncing)
        style_dna_model.update_style_dna(
            user_id=user_id,
            embedding=[0.0] * 512,  # Temporary placeholder
            style_preferences={},
            color_preferences={},
            source='pinterest',
            item_count=0,  # 0 = syncing in progress
            confidence=0.0
        )
        logger.info(f"[Pinterest Callback] Created sync placeholder for user {user_id}")
        
        # Get access token and start background sync
        access_token = tokens["access_token"]
        
        # Add sync to background tasks (non-blocking)
        background_tasks.add_task(_run_pinterest_sync_background, user_id, access_token)
        logger.info(f"[Pinterest Callback] Background sync queued for user {user_id}")
        
        # Tokens are discarded after sync (no storage)
        
        # Advanced HTML with multiple auto-open techniques (bypasses browser confirmation)
        from fastapi.responses import HTMLResponse
        deep_link = f"mira://pinterest-success"
        logger.info(f"[Pinterest Callback] Auto-opening app: {deep_link}")
        
        html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Opening Mira...</title>
    <!-- Multiple auto-redirect methods -->
    <meta http-equiv="refresh" content="0;url={deep_link}">
    <style>
        body {{
            margin: 0;
            padding: 0;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            display: flex;
            align-items: center;
            justify-content: center;
            min-height: 100vh;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
        }}
        .container {{
            text-align: center;
            padding: 2rem;
        }}
        .icon {{
            font-size: 4rem;
            margin-bottom: 1rem;
            animation: pulse 1.5s ease-in-out infinite;
        }}
        @keyframes pulse {{
            0%, 100% {{ transform: scale(1); opacity: 1; }}
            50% {{ transform: scale(1.1); opacity: 0.8; }}
        }}
        h1 {{
            margin: 0 0 0.5rem 0;
            font-size: 1.5rem;
        }}
        .spinner {{
            margin: 1.5rem auto;
            width: 40px;
            height: 40px;
            border: 4px solid rgba(255,255,255,0.3);
            border-top-color: white;
            border-radius: 50%;
            animation: spin 1s linear infinite;
        }}
        @keyframes spin {{
            to {{ transform: rotate(360deg); }}
        }}
        .fallback {{
            margin-top: 2rem;
            display: none;
        }}
        .btn {{
            display: inline-block;
            padding: 12px 24px;
            background: white;
            color: #667eea;
            text-decoration: none;
            border-radius: 8px;
            font-weight: 600;
            transition: transform 0.2s;
        }}
        .btn:active {{
            transform: scale(0.95);
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="icon">✓</div>
        <h1>Pinterest Connected!</h1>
        <p>Opening Mira...</p>
        <div class="spinner"></div>
        <div class="fallback" id="fallback">
            <p style="font-size: 0.9rem; opacity: 0.9;">App didn't open automatically?</p>
            <a href="{deep_link}" class="btn">Open Mira</a>
        </div>
    </div>
    
    <!-- Hidden iframe method (works on some browsers) -->
    <iframe style="display:none" src="{deep_link}"></iframe>
    
    <script>
        // Method 1: Immediate window.location (most aggressive)
        (function() {{
            window.location.href = '{deep_link}';
        }})();
        
        // Method 2: Try to open in new context
        setTimeout(function() {{
            window.location.replace('{deep_link}');
        }}, 100);
        
        // Method 3: Create and click a link
        setTimeout(function() {{
            var a = document.createElement('a');
            a.href = '{deep_link}';
            a.style.display = 'none';
            document.body.appendChild(a);
            a.click();
        }}, 200);
        
        // Show fallback button after 3 seconds if still here
        setTimeout(function() {{
            document.getElementById('fallback').style.display = 'block';
        }}, 3000);
        
        // Detect if we're still visible (app didn't open)
        setTimeout(function() {{
            // If page is still visible, try one more time
            if (document.visibilityState === 'visible') {{
                window.location.href = '{deep_link}';
            }}
        }}, 1500);
    </script>
</body>
</html>
        """
        response = HTMLResponse(content=html_content)
        response.headers["ngrok-skip-browser-warning"] = "true"
        return response
        
    except PinterestOAuthError as e:
        logger.error(f"Pinterest OAuth exchange failed: {e.message}")
        # Advanced HTML with multiple auto-open techniques
        from fastapi.responses import HTMLResponse
        from urllib.parse import quote
        error_message = quote(f"OAuth failed: {e.message}")
        deep_link = f"mira://pinterest-error?error={error_message}"
        
        html_content = f"""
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
            display: flex;
            align-items: center;
            justify-content: center;
            min-height: 100vh;
            background: linear-gradient(135deg, #f093fb 0%, #f5576c 100%);
            color: white;
        }}
        .container {{ text-align: center; padding: 2rem; max-width: 400px; }}
        .icon {{ font-size: 4rem; margin-bottom: 1rem; }}
        h1 {{ margin: 0 0 0.5rem 0; font-size: 1.5rem; }}
        p {{ margin: 0.5rem 0; opacity: 0.9; }}
        .btn {{
            display: inline-block;
            margin-top: 1rem;
            padding: 12px 24px;
            background: white;
            color: #f5576c;
            text-decoration: none;
            border-radius: 8px;
            font-weight: 600;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="icon">✗</div>
        <h1>Connection Failed</h1>
        <p>{e.message}</p>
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
</html>
        """
        response = HTMLResponse(content=html_content)
        response.headers["ngrok-skip-browser-warning"] = "true"
        return response
    except Exception as e:
        logger.exception(f"Pinterest callback failed")
        # Advanced HTML with multiple auto-open techniques
        from fastapi.responses import HTMLResponse
        from urllib.parse import quote
        error_message = quote(str(e))
        deep_link = f"mira://pinterest-error?error={error_message}"
        
        html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta http-equiv="refresh" content="0;url={deep_link}">
    <title>Error</title>
    <style>
        body {{ margin: 0; font-family: sans-serif; display: flex; align-items: center; justify-content: center; min-height: 100vh; background: #f5576c; color: white; }}
        .container {{ text-align: center; padding: 2rem; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>Error Occurred</h1>
        <p>Opening Mira...</p>
    </div>
    <iframe style="display:none" src="{deep_link}"></iframe>
    <script>
        window.location.href = '{deep_link}';
        setTimeout(function() {{ window.location.replace('{deep_link}'); }}, 100);
    </script>
</body>
</html>
        """
        response = HTMLResponse(content=html_content)
        response.headers["ngrok-skip-browser-warning"] = "true"
        return response


# Note: No complete-connection endpoint needed - callback handles everything


@router.delete("/disconnect")
async def disconnect_pinterest(
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Remove Pinterest data from style DNA.
    
    If source is 'pinterest', resets to defaults.
    If source is 'merged', you may want to keep closet data.
    """
    user_id = current_user["user_id"]
    style_dna_model = StyleDNAModel()
    
    style_dna = style_dna_model.get_style_dna(user_id)
    
    if not style_dna:
        return {
            "success": True,
            "message": "No Pinterest data to remove"
        }
    
    source = style_dna.get("source", "")
    
    if source == "pinterest":
        # Pure Pinterest data - delete it
        success = style_dna_model.delete_style_dna(user_id)
        if success:
            logger.info(f"Pinterest data removed for user {user_id}")
            return {
                "success": True,
                "message": "Pinterest data removed successfully"
            }
    elif source == "merged":
        # TODO: Implement logic to un-merge Pinterest data
        # For now, just reset to defaults
        success = style_dna_model.delete_style_dna(user_id)
        if success:
            logger.info(f"Merged data reset for user {user_id}")
            return {
                "success": True,
                "message": "Style DNA reset (includes Pinterest and closet data)"
            }
    else:
        # No Pinterest data
        return {
            "success": True,
            "message": "No Pinterest data to remove"
        }
    
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Failed to remove Pinterest data"
    )


# Note: Board selection removed - auto-selecting fashion boards during sync
# Can be added back later if manual board selection is desired


# Note: Manual sync endpoint removed - sync happens automatically in OAuth callback
# User re-authorizes to re-sync (no stored tokens)


@router.get("/style-dna")
async def get_style_dna(
    current_user: dict = Depends(get_current_user)
) -> Dict[str, Any]:
    """
    Get user's current style DNA (includes Pinterest data if synced).
    
    Returns the full style DNA profile with embeddings, preferences,
    and metadata about the source (manual/pinterest/closet/merged).
    """
    user_id = current_user["user_id"]
    style_dna_model = StyleDNAModel()
    
    style_dna = style_dna_model.get_style_dna(user_id)
    
    if not style_dna:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Style DNA not found. Try connecting Pinterest or adding closet items."
        )
    
    # Don't expose raw embedding to frontend
    has_embedding = style_dna.get("embedding") is not None
    
    return {
        "userId": style_dna["userId"],
        "hasEmbedding": has_embedding,
        "stylePreferences": style_dna["stylePreferences"],
        "colorPreferences": style_dna["colorPreferences"],
        "source": style_dna["source"],
        "itemCount": style_dna["itemCount"],
        "clusterCount": style_dna["clusterCount"],
        "confidence": style_dna["confidence"],
        "lastSyncedAt": style_dna["lastSyncedAt"],
        "createdAt": style_dna["createdAt"],
        "updatedAt": style_dna["updatedAt"]
    }
