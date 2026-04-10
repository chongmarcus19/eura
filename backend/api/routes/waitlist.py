"""
Waitlist routes for Eura landing page.
Public endpoint for collecting email signups.
"""

import logging

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, EmailStr

from api.auth import rate_limiter
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/waitlist", tags=["Waitlist"])

db = ClosetDatabase()
_table_ensured = False

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS waitlist_subscribers (
    id SERIAL PRIMARY KEY,
    email VARCHAR(255) UNIQUE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_waitlist_email ON waitlist_subscribers(email);
"""


def _ensure_table():
    """Create waitlist table if it doesn't exist (fallback for missed migration)."""
    global _table_ensured
    if _table_ensured:
        return
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(_CREATE_TABLE_SQL)
        _table_ensured = True
        logger.info("waitlist_subscribers table ensured")
    except Exception as e:
        logger.warning(f"Could not ensure waitlist table: {e}")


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

    _ensure_table()
    email = request.email.lower()

    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO waitlist_subscribers (email) VALUES (%s)",
                (email,),
            )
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
    return {"success": True, "data": None, "error": None, "message": "You're on the list!"}
