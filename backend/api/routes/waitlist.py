"""
Waitlist routes for Eura landing page.
Public endpoint for collecting email signups.
"""

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, EmailStr
import logging

from api.auth import rate_limiter
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/waitlist", tags=["Waitlist"])

db = ClosetDatabase()


class WaitlistRequest(BaseModel):
    email: EmailStr


@router.post("", status_code=status.HTTP_201_CREATED)
async def join_waitlist(request: WaitlistRequest, req: Request):
    """Add an email to the waitlist. No auth required."""
    # Rate limit: 10 per minute per IP
    client_ip = req.client.host if req.client else "unknown"
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"waitlist:{client_ip}", limit=10, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
        )

    email = request.email.lower()

    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO waitlist_subscribers (email) VALUES (%s)",
                (email,),
            )
            conn.commit()
    except Exception as e:
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This email is already on the waitlist.",
            )
        logger.error(f"Waitlist insert failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Something went wrong. Please try again.",
        )

    logger.info(f"New waitlist signup: {email}")
    return {"success": True, "message": "You're on the list!"}
