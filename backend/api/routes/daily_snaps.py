"""
Daily Snap routes for Eura.
Tracks "What are you wearing today?" prompt completions and streaks.
Uses 24-hour cooldown from last snap instead of calendar date.
"""

from fastapi import APIRouter, Depends
from typing import Dict, Any
from datetime import datetime, timedelta, timezone
import logging

from api.schemas import ApiResponse
from api.auth import get_current_user
from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/daily-snaps", tags=["Daily Snaps"])

db = ClosetDatabase()

COOLDOWN_HOURS = 24
STREAK_BUFFER_HOURS = 48  # Snap within 48h of previous to keep streak


@router.get("/status", response_model=ApiResponse)
async def get_daily_snap_status(
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Check if 24h have passed since last snap and return streak."""
    user_id = current_user["user_id"]
    now = datetime.now(timezone.utc)

    with db.get_connection() as conn:
        cursor = conn.cursor()

        # Get most recent snap
        cursor.execute(
            "SELECT id, items_added, created_at FROM daily_snaps WHERE user_id = %s ORDER BY created_at DESC LIMIT 1",
            (user_id,),
        )
        last_snap = cursor.fetchone()

        if last_snap:
            hours_since = (now - last_snap["created_at"]).total_seconds() / 3600
            can_snap = hours_since >= COOLDOWN_HOURS
        else:
            can_snap = True

        streak = _calculate_streak(cursor, user_id, now)

    return {
        "success": True,
        "data": {
            "canSnap": can_snap,
            "streak": streak,
            "lastSnapAt": last_snap["created_at"].isoformat() if last_snap else None,
        },
        "error": None,
    }


@router.post("", response_model=ApiResponse, status_code=201)
async def log_daily_snap(
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Log a daily snap. Creates a new row each time (not date-based upsert)."""
    user_id = current_user["user_id"]

    with db.get_connection() as conn:
        cursor = conn.cursor()

        cursor.execute(
            """
            INSERT INTO daily_snaps (user_id, items_added)
            VALUES (%s, 1)
            RETURNING id, items_added, created_at
            """,
            (user_id,),
        )
        snap = cursor.fetchone()

        now = datetime.now(timezone.utc)
        streak = _calculate_streak(cursor, user_id, now)

    return {
        "success": True,
        "data": {
            "snapId": str(snap["id"]),
            "itemsAdded": snap["items_added"],
            "streak": streak,
        },
        "error": None,
    }


def _calculate_streak(cursor, user_id: str, now: datetime) -> int:
    """
    Calculate streak: count consecutive snaps where each is within 48h of the next.
    Most recent snap must be within 48h of now to count.
    """
    cursor.execute(
        """
        SELECT created_at FROM daily_snaps
        WHERE user_id = %s
        ORDER BY created_at DESC
        LIMIT 365
        """,
        (user_id,),
    )
    rows = cursor.fetchall()

    if not rows:
        return 0

    timestamps = [row["created_at"] for row in rows]

    # Most recent snap must be within 48h to have an active streak
    if (now - timestamps[0]).total_seconds() > STREAK_BUFFER_HOURS * 3600:
        return 0

    streak = 1
    for i in range(1, len(timestamps)):
        gap = (timestamps[i - 1] - timestamps[i]).total_seconds() / 3600
        if gap <= STREAK_BUFFER_HOURS:
            streak += 1
        else:
            break

    return streak
