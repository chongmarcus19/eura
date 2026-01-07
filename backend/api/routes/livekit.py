"""
LiveKit routes for Mira API.
Generates tokens for real-time video/audio communication with the AI agent.
"""

import os
from fastapi import APIRouter, HTTPException, Depends, status
from pydantic import BaseModel
from typing import Optional
import logging
from pathlib import Path
from dotenv import load_dotenv
from api.auth import get_current_user

# Load LiveKit credentials from livekit/.env
livekit_env = Path(__file__).parent.parent.parent.parent / 'livekit' / '.env'
load_dotenv(livekit_env)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/livekit", tags=["LiveKit"])

# LiveKit credentials
LIVEKIT_URL = os.getenv("LIVEKIT_URL")
LIVEKIT_API_KEY = os.getenv("LIVEKIT_API_KEY")
LIVEKIT_API_SECRET = os.getenv("LIVEKIT_API_SECRET")


class TokenRequest(BaseModel):
    """Request for LiveKit token"""
    roomName: str
    participantName: Optional[str] = None


class TokenResponse(BaseModel):
    """Response with LiveKit token"""
    token: str
    roomName: str
    participantName: str
    url: str


@router.post("/token", response_model=TokenResponse)
async def get_livekit_token(
    request: TokenRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Generate a LiveKit token for joining a room.
    
    Requires authentication. The user's ID from the auth token is embedded
    in the participant identity to ensure closet data isolation.
    
    This allows the mobile app to connect to the LiveKit server
    for real-time voice/video communication with the AI agent.
    """
    if not all([LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET]):
        logger.error("LiveKit credentials not configured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LiveKit service not configured"
        )
    
    try:
        from livekit import api
        
        # Extract verified user_id from auth token
        user_id = current_user["user_id"]
        
        # Embed user_id in participant identity for agent to extract
        participant_identity = f"user-{user_id}"
        participant_name = request.participantName or f"User {user_id[:8]}"
        
        # Create token with permissions
        token = api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET)
        token.with_identity(participant_identity)
        token.with_name(participant_name)
        token.with_grants(api.VideoGrants(
            room_join=True,
            room=request.roomName,
            can_publish=True,
            can_subscribe=True,
            can_publish_data=True,
        ))
        
        jwt_token = token.to_jwt()
        
        logger.info(
            f"Generated LiveKit token for user {user_id} in room: {request.roomName}"
        )
        
        return TokenResponse(
            token=jwt_token,
            roomName=request.roomName,
            participantName=participant_name,
            url=LIVEKIT_URL
        )
        
    except ImportError:
        logger.error("livekit package not installed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LiveKit SDK not installed. Run: pip install livekit"
        )
    except Exception as e:
        logger.error(f"Error generating LiveKit token: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate token: {str(e)}"
        )
