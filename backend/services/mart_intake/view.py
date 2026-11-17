"""The customer's view of a delivered mart: what eura.style/m/ shows.

WHO CALLS THIS. Only GET /marts/{id} (api/routes/marts.py), which is public: the caller
is whoever holds the magic link from the delivery email. The link carries the token in
its URL fragment (never sent to a server by the browser); the page reads it and sends
it in the X-Mart-Token header.

ONE ANSWER FOR EVERY MISS. A wrong token, no token, an unknown id, a mart not yet
delivered and an archived mart all raise the same NotFound, so the endpoint can't be
used to learn which marts exist or what state they're in.

ONLY WHAT THE PAGE SHOWS. Name, each line's label and budget, and the approved finds in
the founders' order. Never the email, preferences, answers, rejected finds or anything
else the review tool sees.
"""

from __future__ import annotations

import hmac
from typing import Any

from services.mart_intake import review
from services.mart_intake.review import NotFound, token_hash

# token_urlsafe(32) is 43 characters; anything far longer isn't one of ours.
MAX_TOKEN = 128


def _valid_token(cur, mart, token):
    hashed = token_hash(token)
    if mart.get("access_token_hash") and hmac.compare_digest(mart["access_token_hash"], hashed):
        return True
    cur.execute("SELECT 1 FROM mart_access_tokens WHERE mart_id = %s AND token_hash = %s", (mart["id"], hashed))
    return cur.fetchone() is not None


def update_customer_mart(
    mart_id: str, token: str | None, *, message: str | None = None, updates_enabled: bool | None = None
) -> None:
    if not token or len(token) > MAX_TOKEN:
        raise NotFound("No such mart.")
    with review._db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id, status, access_token_hash FROM marts WHERE id = %s FOR UPDATE", (mart_id,))
        mart = cur.fetchone()
        if not mart or mart["status"] != "delivered" or not _valid_token(cur, mart, token):
            raise NotFound("No such mart.")
        if message is not None:
            cur.execute("INSERT INTO mart_customer_feedback (mart_id, message) VALUES (%s, %s)", (mart_id, message))
        if updates_enabled is not None:
            cur.execute(
                "UPDATE marts SET updates_requested_at = CASE WHEN %s AND NOT updates_enabled THEN NOW() ELSE updates_requested_at END, updates_enabled = %s WHERE id = %s",
                (updates_enabled, updates_enabled, mart_id),
            )


def get_delivered(mart_id: str, token: str | None) -> dict[str, Any]:
    if not token or len(token) > MAX_TOKEN:
        raise NotFound("No such mart.")
    with review._db().get_connection() as conn:  # looked up per call so tests can swap it
        cur = conn.cursor()
        cur.execute(
            "SELECT id, name, lines, status, delivered_at, access_token_hash, updates_enabled, last_refresh_at FROM marts WHERE id = %s",
            (mart_id,),
        )
        mart = cur.fetchone()
        if not mart or mart["status"] != "delivered" or not _valid_token(cur, mart, token):
            raise NotFound("No such mart.")
        cur.execute(
            """
            SELECT id, line_index, title, brand, price_usd, url, image_url
            FROM mart_items
            WHERE mart_id = %s AND status = 'approved' AND batch_no <= (SELECT published_batch FROM marts WHERE id = %s)
            ORDER BY batch_no DESC, position NULLS LAST, created_at
            """,
            (mart_id, mart_id),
        )
        items = cur.fetchall()

    lines = mart["lines"] if isinstance(mart["lines"], list) else []
    return {
        "id": str(mart["id"]),
        "name": mart["name"],
        "updates_enabled": mart.get("updates_enabled", False),
        "delivered_at": mart["delivered_at"].isoformat() if mart["delivered_at"] else None,
        "last_refresh_at": mart.get("last_refresh_at").isoformat() if mart.get("last_refresh_at") else None,
        "lines": [
            {"label": line.get("label"), "max_price_usd": line.get("max_price_usd")}
            for line in lines
            if isinstance(line, dict)
        ],
        "items": [
            {
                "id": str(i["id"]),
                "line_index": i["line_index"],
                "title": i["title"],
                "brand": i["brand"],
                "price_usd": float(i["price_usd"]) if i["price_usd"] is not None else None,
                "url": i["url"],
                "image_url": i["image_url"],
            }
            for i in items
        ],
    }


def record_engagement(mart_id: str, token: str | None, event_type: str, item_id: str | None, is_internal: bool) -> None:
    """Record a browser interaction only for a valid delivered Mart and published item."""
    if not token or len(token) > MAX_TOKEN:
        raise NotFound("No such mart.")
    with review._db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id, status, access_token_hash FROM marts WHERE id = %s", (mart_id,))
        mart = cur.fetchone()
        if not mart or mart["status"] != "delivered" or not _valid_token(cur, mart, token):
            raise NotFound("No such mart.")
        if event_type == "click":
            cur.execute(
                "SELECT id FROM mart_items WHERE id = %s AND mart_id = %s AND status = 'approved' AND batch_no <= (SELECT published_batch FROM marts WHERE id = %s)",
                (item_id, mart_id, mart_id),
            )
            if not cur.fetchone():
                raise NotFound("No such mart.")
        cur.execute(
            "INSERT INTO mart_engagement_events (mart_id, item_id, event_type, is_internal) VALUES (%s, %s, %s, %s)",
            (mart_id, item_id, event_type, is_internal),
        )
