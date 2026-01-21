#!/usr/bin/env python3
"""
FastAPI Token Server for MIRA LiveKit Integration
Generates ephemeral JWT tokens for clients to join LiveKit rooms
Also serves static HTML client files
"""

import os
import logging
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from livekit import api
from dotenv import load_dotenv

# Load environment variables from .env
load_dotenv()

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Initialize FastAPI app
app = FastAPI(
    title="MIRA LiveKit Token Server",
    description="Generate ephemeral JWT tokens for LiveKit room access",
    version="1.0.0"
)

# Enable CORS for web clients
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Adjust in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Load LiveKit credentials from environment
LIVEKIT_URL = os.getenv("LIVEKIT_URL")
LIVEKIT_API_KEY = os.getenv("LIVEKIT_API_KEY")
LIVEKIT_API_SECRET = os.getenv("LIVEKIT_API_SECRET")
LIVEKIT_ROOM_PREFIX = os.getenv("LIVEKIT_ROOM_PREFIX", "")

# Validate credentials on startup
if not all([LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET]):
    raise ValueError(
        "Missing LiveKit credentials. Ensure LIVEKIT_URL, LIVEKIT_API_KEY, "
        "and LIVEKIT_API_SECRET are set in .env file"
    )

logger.info(f"Token server initialized with LiveKit URL: {LIVEKIT_URL}")
if LIVEKIT_ROOM_PREFIX:
    logger.info(f"Room prefix configured: {LIVEKIT_ROOM_PREFIX}")


class TokenRequest(BaseModel):
    """Request model for token generation"""
    room_name: str
    participant_identity: str
    participant_name: str | None = None


class TokenResponse(BaseModel):
    """Response model containing the JWT token"""
    token: str
    url: str
    room_name: str
    participant_identity: str


@app.get("/")
async def root():
    """Health check endpoint"""
    return {
        "service": "MIRA LiveKit Token Server",
        "status": "running",
        "livekit_url": LIVEKIT_URL
    }


@app.post("/get-token", response_model=TokenResponse)
async def get_token(request: TokenRequest):
    """
    Generate an ephemeral JWT token for a client to join a LiveKit room.
    
    Args:
        request: TokenRequest containing room_name and participant_identity
        
    Returns:
        TokenResponse with JWT token and connection details
        
    Example request:
        POST /get-token
        {
            "room_name": "mira-session-123",
            "participant_identity": "user-abc",
            "participant_name": "Alice"
        }
    """
    try:
        # Apply room prefix if configured
        actual_room_name = request.room_name
        if LIVEKIT_ROOM_PREFIX and not request.room_name.startswith(LIVEKIT_ROOM_PREFIX):
            actual_room_name = f"{LIVEKIT_ROOM_PREFIX}-{request.room_name}"
        
        logger.info(
            f"Token request: room={actual_room_name}, "
            f"identity={request.participant_identity}"
        )
        
        # Create access token with appropriate permissions
        token = api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET)
        
        # Set identity and name
        token.with_identity(request.participant_identity)
        if request.participant_name:
            token.with_name(request.participant_name)
        
        # Grant permissions for this room
        # - canPublish: User can send audio/video
        # - canSubscribe: User can receive audio/video from others
        # - canPublishData: User can send data messages
        # - agent: Request an agent to be dispatched to this room
        token.with_grants(api.VideoGrants(
            room_join=True,
            room=actual_room_name,
            can_publish=True,
            can_subscribe=True,
            can_publish_data=True,
            agent=True,  # This triggers LiveKit to dispatch an agent
        ))
        
        # Generate JWT token (valid for 6 hours by default)
        jwt_token = token.to_jwt()
        
        logger.info(
            f"✓ Token generated for {request.participant_identity} "
            f"in room {actual_room_name}"
        )
        
        return TokenResponse(
            token=jwt_token,
            url=LIVEKIT_URL,
            room_name=actual_room_name,
            participant_identity=request.participant_identity
        )
        
    except Exception as e:
        logger.error(f"Token generation failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to generate token: {str(e)}"
        )


@app.get("/health")
async def health_check():
    """Detailed health check endpoint"""
    return {
        "status": "healthy",
        "livekit_url": LIVEKIT_URL,
        "api_key_configured": bool(LIVEKIT_API_KEY),
        "api_secret_configured": bool(LIVEKIT_API_SECRET)
    }


# Static file serving for HTML clients
LIVEKIT_DIR = Path(__file__).parent


@app.get("/client")
async def serve_client():
    """Serve the voice+camera client HTML with dynamic port configuration"""
    from fastapi.responses import HTMLResponse
    
    html_path = LIVEKIT_DIR / "client_voice_camera.html"
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="Client HTML not found")
    
    # Get ports from environment
    token_port = os.getenv("TOKEN_SERVER_PORT", "8765")
    api_port = os.getenv("BACKEND_PORT", "8080")
    
    # Inject ports as URL parameter redirect
    redirect_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta http-equiv="refresh" content="0; url=/static-client?port={token_port}&api_port={api_port}">
    </head>
    <body>Redirecting...</body>
    </html>
    """
    
    return HTMLResponse(content=redirect_html)


@app.get("/static-client")
async def serve_static_client():
    """Serve the actual client HTML (called with port parameter)"""
    html_path = LIVEKIT_DIR / "client_voice_camera.html"
    if html_path.exists():
        return FileResponse(html_path, media_type="text/html")
    raise HTTPException(status_code=404, detail="Client HTML not found")


@app.get("/client-text")
async def serve_text_client():
    """Serve the text-only client HTML"""
    html_path = LIVEKIT_DIR / "text" / "client_text.py"
    # Note: This is a Python file, not HTML - may need adjustment
    raise HTTPException(status_code=404, detail="Text client is Python-based")


if __name__ == "__main__":
    import uvicorn
    
    # Get port from environment variable (allows multiple devs to run simultaneously)
    port = int(os.getenv("TOKEN_SERVER_PORT", "8765"))
    
    # Run the server
    # In production, use: uvicorn token_server:app --host 0.0.0.0 --port {port}
    logger.info(f"Starting MIRA Token Server on http://0.0.0.0:{port}")
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=port,
        log_level="info"
    )
