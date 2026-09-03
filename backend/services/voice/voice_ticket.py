"""Voice tickets — opaque tokens that bind a Hume voice session to a user_id.

Security audit finding F2 (docs/security/AUDIT_auth_and_tenancy.md). The problem:
Hume's CLM endpoint receives no user identity, so the backend guesses who is
talking by looking at which sidecar is connected. That guess is wrong whenever
two users are live, or during the reconnect window Hume opens on every socket
drop. A voice ticket travels on Hume's socket query params (same path as
lat/lon) and resolves the turn authoritatively.

Lifecycle:
  1. Phone calls GET /voice/hume-token (authenticated by JWT).
  2. Response includes a voice_ticket (opaque, 30-min TTL).
  3. Phone appends &voice_ticket=<ticket> to BOTH:
     - the Hume EVI WebSocket URL (Hume forwards it to the CLM), and
     - the sidecar WebSocket URL.
  4. CLM and sidecar resolve ticket -> user_id via resolve_voice_ticket().
  5. Borrow and dev-fallback paths are deleted.

Design decisions (board #216, CD ruling 2026-09-03):
  - DB-backed, not in-process: Railway can restart workers or run multiples.
  - Reusable until expiry, not single-use: Hume reconnects replay the URL.
  - 30-min TTL, aligned with the Hume access token refresh cycle.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone

from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

TICKET_TTL_MINUTES = 30
TICKET_BYTES = 32


def mint_voice_ticket(user_id: str) -> tuple[str, int]:
    """Create a voice ticket for *user_id*. Returns (ticket, expires_in_seconds)."""
    ticket = secrets.token_urlsafe(TICKET_BYTES)
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=TICKET_TTL_MINUTES)

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO voice_tickets (ticket, user_id, created_at, expires_at)
            VALUES (%s, %s, %s, %s)
            """,
            (ticket, user_id, now, expires_at),
        )

    expires_in = int((expires_at - now).total_seconds())
    logger.info("[VOICE_TICKET] minted for user=%s expires_in=%ds", user_id, expires_in)
    return ticket, expires_in


def resolve_voice_ticket(ticket: str | None) -> str | None:
    """Look up the user_id for a ticket. Returns None if absent/expired."""
    if not ticket:
        return None

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT user_id FROM voice_tickets
            WHERE ticket = %s AND expires_at > NOW()
            """,
            (ticket,),
        )
        row = cursor.fetchone()

    if row:
        return str(row["user_id"])
    return None


def prune_expired_tickets() -> int:
    """Delete expired tickets. Call from a background task or startup."""
    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM voice_tickets WHERE expires_at <= NOW()")
        return cursor.rowcount or 0
