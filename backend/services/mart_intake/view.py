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


def get_delivered(mart_id: str, token: str | None) -> dict[str, Any]:
    if not token or len(token) > MAX_TOKEN:
        raise NotFound("No such mart.")
    with review._db().get_connection() as conn:  # looked up per call so tests can swap it
        cur = conn.cursor()
        cur.execute(
            "SELECT id, name, lines, status, delivered_at, access_token_hash FROM marts WHERE id = %s",
            (mart_id,),
        )
        mart = cur.fetchone()
        if (
            not mart
            or mart["status"] != "delivered"
            or not mart["access_token_hash"]
            or not hmac.compare_digest(mart["access_token_hash"], token_hash(token))
        ):
            raise NotFound("No such mart.")
        cur.execute(
            """
            SELECT id, line_index, title, brand, price_usd, url, image_url
            FROM mart_items
            WHERE mart_id = %s AND status = 'approved'
            ORDER BY batch_no, position NULLS LAST, created_at
            """,
            (mart_id,),
        )
        items = cur.fetchall()

    lines = mart["lines"] if isinstance(mart["lines"], list) else []
    return {
        "id": str(mart["id"]),
        "name": mart["name"],
        "delivered_at": mart["delivered_at"].isoformat() if mart["delivered_at"] else None,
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
