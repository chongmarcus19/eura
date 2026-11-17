"""Founder review of web mart requests: read the queue, add finds, decide, publish.

WHO CALLS THIS. Only api/routes/marts_admin.py, behind the shared MARTS_ADMIN_KEY. The
founders are the engine for the first marts, so every decision here is also training
data: each item holds its LATEST decision (status, reason_tag, decided_at) — an Undo
overwrites it, so this is the final call, not a full history. Items are never deleted by
this module — a mistaken find is rejected with a reason, not erased.

THE QUEUE IS SUBMISSIONS, NOT MARTS. A submission is one person's brief; its marts share
sizes, the parse result and "match it for me" references (mart_id NULL). The reviewer
needs all of that on one screen to assign a reference to the right mart.

PUBLISH MINTS THE ONLY COPY OF THE TOKEN. marts.access_token_hash stores sha256(token);
the token itself goes out in the link and nowhere else. The DB write and the delivery
email share one transaction: if the email can't be sent, nothing is published and the
founder can retry. A delivered mart can't be published again (that would kill the link
they already have).
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

DUE_AFTER = timedelta(hours=48)
OPEN_STATUSES = ("received", "in_review")
MART_STATUSES = ("received", "in_review", "delivered", "archived")
# Statuses a reviewer may set by hand. 'delivered' only comes from publish().
SETTABLE_MART_STATUSES = ("received", "in_review", "archived")
ITEM_STATUSES = ("candidate", "approved", "rejected")
# The reasons the page offers. reason_tag stays free text in the DB (see 076) so a new
# reason doesn't need a migration; the page just suggests these.
REJECT_REASONS = ("off-brief", "wrong price", "junk source", "duplicate", "bad image", "wrong variant")
MAX_TITLE = 300
MAX_BRAND = 120
MAX_URL = 2000
MAX_REASON = 60
MAX_PRICE = 100_000
MAX_PREFERENCES = 50
MAX_QUEUE = 100
MAX_NAME = 200


class ReviewError(ValueError):
    """A request the reviewer can fix (422)."""


class NotFound(LookupError):
    """No such mart / item / reference (404)."""


class Conflict(RuntimeError):
    """The row is in a state that forbids this (409)."""


class DeliveryFailed(RuntimeError):
    """The delivery email wasn't accepted; nothing was published (502)."""


def _db():
    from services.storage.closet_db import ClosetDatabase

    return ClosetDatabase()


# ---------------------------------------------------------------- validation


def _http_url(value: Any, name: str, required: bool) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ReviewError(f"{name} is required.")
        return None
    if not isinstance(value, str) or len(value) > MAX_URL:
        raise ReviewError(f"{name} isn't a valid link.")
    value = value.strip()
    parsed = urlparse(value)
    # http(s) only: these are rendered as links and images on the founders' page and,
    # later, the customer's. A javascript: URL here would be an XSS.
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ReviewError(f"{name} must start with http:// or https://")
    return value


def _short(value: Any, name: str, limit: int, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise ReviewError(f"{name} is required.")
        return None
    if not isinstance(value, str):
        raise ReviewError(f"{name} isn't text.")
    value = " ".join(value.split())
    if required and not value:
        raise ReviewError(f"{name} is required.")
    if len(value) > limit:
        raise ReviewError(f"{name} is too long (max {limit}).")
    return value or None


def _money(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ReviewError("Price isn't a number.")
    try:
        value = round(float(value), 2)
    except (TypeError, ValueError):
        raise ReviewError("Price isn't a number.") from None
    if not 0 <= value <= MAX_PRICE:
        raise ReviewError("Price is out of range.")
    return value


def clean_preferences(value: Any) -> list[dict[str, Any]]:
    """Shape-check marts.preferences: a list of objects with a non-empty `rule`.

    Entries are switched off with `active: false`, never removed, so the page always sends
    the whole list back. Extra keys (until, since, note) are kept as written.
    """
    if not isinstance(value, list) or len(value) > MAX_PREFERENCES:
        raise ReviewError(f"Preferences must be a list of up to {MAX_PREFERENCES}.")
    out = []
    for entry in value:
        if not isinstance(entry, dict):
            raise ReviewError("Each preference must be an object.")
        rule = _short(entry.get("rule"), "A preference's rule", 300, required=True)
        clean = {k: v for k, v in entry.items() if isinstance(k, str) and len(k) <= 40}
        clean["rule"] = rule
        clean["active"] = entry.get("active", True) is not False
        out.append(clean)
    return out


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- reads


def _iso(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def list_queue(statuses: tuple[str, ...] = OPEN_STATUSES) -> list[dict[str, Any]]:
    """Submissions with at least one mart in `statuses`, oldest first (the 48h clock).

    Each carries ALL its marts (whatever their status) with their items, and all its
    references without the image bytes (`has_image` says whether to fetch one).
    """
    bad = [s for s in statuses if s not in MART_STATUSES]
    if bad or not statuses:
        raise ReviewError(f"Unknown status: {', '.join(bad) or '(none)'}")
    with _db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT s.id, s.created_at, s.email, s.brief, s.sizes, s.parsed, s.hook,
                   s.placement, s.utm
            FROM mart_submissions s
            WHERE EXISTS (SELECT 1 FROM marts m WHERE m.submission_id = s.id AND m.status = ANY(%s))
            ORDER BY s.created_at ASC
            LIMIT %s
            """,
            (list(statuses), MAX_QUEUE),
        )
        subs = [dict(r) for r in cur.fetchall()]
        if not subs:
            return []
        ids = [str(s["id"]) for s in subs]
        cur.execute(
            """
            SELECT id, submission_id, created_at, name, lines, preferences, status, delivered_at, updates_enabled, published_batch, last_refresh_at, updates_requested_at
            FROM marts WHERE submission_id = ANY(%s::uuid[]) ORDER BY created_at, id
            """,
            (ids,),
        )
        marts = [dict(r) for r in cur.fetchall()]
        mart_ids = [str(m["id"]) for m in marts]
        cur.execute(
            "SELECT mart_id, message, created_at FROM mart_customer_feedback WHERE mart_id = ANY(%s::uuid[]) ORDER BY created_at",
            (mart_ids,),
        )
        feedback = [dict(r) for r in cur.fetchall()]
        cur.execute(
            """SELECT mart_id, item_id, event_type, is_internal, COUNT(*) AS count,
                              MIN(created_at) AS first_at, MAX(created_at) AS last_at
                       FROM mart_engagement_events WHERE mart_id = ANY(%s::uuid[])
                       GROUP BY mart_id, item_id, event_type, is_internal""",
            (mart_ids,),
        )
        engagement = [dict(r) for r in cur.fetchall()]
        cur.execute(
            """
            SELECT id, mart_id, batch_no, line_index, title, brand, price_usd, url, image_url,
                   source, status, reason_tag, position, decided_at, created_at
            FROM mart_items WHERE mart_id = ANY(%s::uuid[])
            ORDER BY batch_no, position NULLS LAST, created_at
            """,
            (mart_ids,),
        )
        items = [dict(r) for r in cur.fetchall()]
        cur.execute(
            """
            SELECT id, submission_id, mart_id, kind, url, (image_data IS NOT NULL) AS has_image, meta
            FROM mart_references WHERE submission_id = ANY(%s::uuid[]) ORDER BY created_at, id
            """,
            (ids,),
        )
        refs = [dict(r) for r in cur.fetchall()]

    engagement_by_mart: dict[str, list] = {}
    for event in engagement:
        event["item_id"] = str(event["item_id"]) if event["item_id"] else None
        event["first_at"] = _iso(event["first_at"])
        event["last_at"] = _iso(event["last_at"])
        engagement_by_mart.setdefault(str(event.pop("mart_id")), []).append(event)
    by_mart: dict[str, list] = {}
    feedback_by_mart: dict[str, list] = {}
    for entry in feedback:
        feedback_by_mart.setdefault(str(entry["mart_id"]), []).append(
            {"message": entry["message"], "created_at": _iso(entry["created_at"])}
        )
    for it in items:
        it["id"] = str(it["id"])
        it["mart_id"] = str(it["mart_id"])
        it["price_usd"] = float(it["price_usd"]) if it["price_usd"] is not None else None
        it["decided_at"] = _iso(it["decided_at"])
        it["created_at"] = _iso(it["created_at"])
        by_mart.setdefault(it["mart_id"], []).append(it)
    by_sub_marts: dict[str, list] = {}
    for m in marts:
        m["id"] = str(m["id"])
        sid = str(m.pop("submission_id"))
        m["created_at"] = _iso(m["created_at"])
        m["delivered_at"] = _iso(m["delivered_at"])
        m["last_refresh_at"] = _iso(m["last_refresh_at"])
        m["updates_requested_at"] = _iso(m["updates_requested_at"])
        m["items"] = by_mart.get(m["id"], [])
        m["feedback"] = feedback_by_mart.get(m["id"], [])
        m["engagement"] = engagement_by_mart.get(m["id"], [])
        by_sub_marts.setdefault(sid, []).append(m)
    by_sub_refs: dict[str, list] = {}
    for r in refs:
        r["id"] = str(r["id"])
        sid = str(r.pop("submission_id"))
        r["mart_id"] = str(r["mart_id"]) if r["mart_id"] else None
        by_sub_refs.setdefault(sid, []).append(r)

    out = []
    for s in subs:
        sid = str(s["id"])
        created = s["created_at"]
        s["id"] = sid
        s["created_at"] = _iso(created)
        s["due_at"] = _iso(created + DUE_AFTER) if hasattr(created, "isoformat") else None
        s["marts"] = by_sub_marts.get(sid, [])
        s["references"] = by_sub_refs.get(sid, [])
        out.append(s)
    return out


def get_photo(ref_id: str) -> tuple[bytes, str]:
    with _db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT image_data, content_type FROM mart_references WHERE id = %s AND kind = 'photo'",
            (ref_id,),
        )
        row = cur.fetchone()
    if not row or row["image_data"] is None:
        raise NotFound("No such photo.")
    return bytes(row["image_data"]), row["content_type"] or "image/jpeg"


# ---------------------------------------------------------------- writes


def _mark_in_review(cur, mart_id: str) -> None:
    # The first touch moves a mart out of 'received' so the queue shows it's being worked.
    cur.execute("UPDATE marts SET status = 'in_review' WHERE id = %s AND status = 'received'", (mart_id,))


def _mart_for_write(cur, mart_id: str) -> dict[str, Any]:
    cur.execute(
        "SELECT id, status, lines, delivered_at, published_batch FROM marts WHERE id = %s FOR UPDATE", (mart_id,)
    )
    row = cur.fetchone()
    if not row:
        raise NotFound("No such mart.")
    return dict(row)


def add_item(mart_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    """A find added by hand: source='manual', status='candidate', appended at the end."""
    title = _short(fields.get("title"), "Title", MAX_TITLE, required=True)
    brand = _short(fields.get("brand"), "Brand", MAX_BRAND)
    price = _money(fields.get("price_usd"))
    url = _http_url(fields.get("url"), "Link", required=True)
    image_url = _http_url(fields.get("image_url"), "Image link", required=False)
    line_index = fields.get("line_index")
    with _db().get_connection() as conn:
        cur = conn.cursor()
        mart = _mart_for_write(cur, mart_id)
        if mart["status"] == "archived":
            raise Conflict("This mart is archived; finds can't be added.")
        if line_index is not None:
            n_lines = len(mart["lines"] or [])
            if isinstance(line_index, bool) or not isinstance(line_index, int) or not 0 <= line_index < n_lines:
                raise ReviewError("That line isn't part of this mart.")
        cur.execute(
            """
            INSERT INTO mart_items (mart_id, line_index, title, brand, price_usd, url, image_url,
                                    source, status, batch_no, position)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'manual', 'candidate', %s,
                    (SELECT COALESCE(MAX(position), -1) + 1 FROM mart_items WHERE mart_id = %s))
            RETURNING id, position
            """,
            (
                mart_id,
                line_index,
                title,
                brand,
                price,
                url,
                image_url,
                (mart["published_batch"] + 1 if mart["status"] == "delivered" else 1),
                mart_id,
            ),
        )
        row = cur.fetchone()
        _mark_in_review(cur, mart_id)
    return {"id": str(row["id"]), "position": row["position"]}


def update_item(item_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """Decide an item (status + reason_tag) and/or move it (position).

    Rejecting needs a reason: the reason is the point of logging the decision. Approving
    clears any old reason. decided_at is stamped on every status change, including back to
    'candidate' (an undo is a decision too).
    """
    sets, params = [], []
    if "status" in patch:
        status = patch["status"]
        if status not in ITEM_STATUSES:
            raise ReviewError("Unknown item status.")
        reason = _short(patch.get("reason_tag"), "Reason", MAX_REASON)
        if status == "rejected" and not reason:
            raise ReviewError("Say why it's rejected.")
        sets += ["status = %s", "reason_tag = %s", "decided_at = NOW()"]
        params += [status, reason if status == "rejected" else None]
    if "position" in patch:
        pos = patch["position"]
        if isinstance(pos, bool) or not isinstance(pos, int) or not 0 <= pos < 10_000:
            raise ReviewError("Position isn't valid.")
        sets.append("position = %s")
        params.append(pos)
    if not sets:
        raise ReviewError("Nothing to change.")
    with _db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT i.mart_id, i.batch_no, m.published_batch, m.status FROM mart_items i JOIN marts m ON m.id = i.mart_id"
            " WHERE i.id = %s FOR UPDATE OF m",
            (item_id,),
        )
        row = cur.fetchone()
        if not row:
            raise NotFound("No such item.")
        if row["status"] == "archived" or (row["status"] == "delivered" and row["batch_no"] <= row["published_batch"]):
            # The customer is already looking at the delivered set; changing it underneath
            # them is a Refine feature, not a review edit.
            raise Conflict(f"This mart is {row['status']}; its finds are locked.")
        cur.execute(
            f"UPDATE mart_items SET {', '.join(sets)} WHERE id = %s RETURNING id, status, reason_tag, position",
            (*params, item_id),
        )
        out = dict(cur.fetchone())
        _mark_in_review(cur, str(row["mart_id"]))
    out["id"] = str(out["id"])
    return out


def assign_reference(ref_id: str, mart_id: str | None) -> dict[str, Any]:
    """Point a photo/board at one of its submission's marts, or back to "match it for me"."""
    with _db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT submission_id FROM mart_references WHERE id = %s", (ref_id,))
        ref = cur.fetchone()
        if not ref:
            raise NotFound("No such reference.")
        if mart_id is not None:
            cur.execute("SELECT submission_id FROM marts WHERE id = %s", (mart_id,))
            mart = cur.fetchone()
            # Never across submissions: that would show one person's photo in someone
            # else's mart.
            if not mart or str(mart["submission_id"]) != str(ref["submission_id"]):
                raise ReviewError("That mart isn't part of the same request.")
        cur.execute("UPDATE mart_references SET mart_id = %s WHERE id = %s", (mart_id, ref_id))
    return {"id": ref_id, "mart_id": mart_id}


def update_mart(mart_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    sets, params = [], []
    if "status" in patch:
        if patch["status"] not in SETTABLE_MART_STATUSES:
            raise ReviewError("Status can be received, in_review or archived (publish delivers).")
        sets.append("status = %s")
        params.append(patch["status"])
    if "preferences" in patch:
        from psycopg2.extras import Json

        sets.append("preferences = %s")
        params.append(Json(clean_preferences(patch["preferences"])))
    if "name" in patch:
        # The name starts as the customer's raw lines joined; it becomes the email subject
        # and the mart page title, so the founders tidy it before publishing.
        sets.append("name = %s")
        params.append(_short(patch["name"], "Name", MAX_NAME, required=True))
    if not sets:
        raise ReviewError("Nothing to change.")
    with _db().get_connection() as conn:
        cur = conn.cursor()
        mart = _mart_for_write(cur, mart_id)
        if "name" in patch and mart["status"] not in OPEN_STATUSES:
            raise Conflict(f"This mart is {mart['status']}; rename it before publishing.")
        # Un-delivering would leave a live link pointing at a mart the queue treats as
        # unfinished. Archive is the only way out, and it's a deliberate act — including
        # for a delivered-then-archived mart, which must not drift back into the queue.
        once_delivered = mart["status"] == "delivered" or mart.get("delivered_at") is not None
        if once_delivered and patch.get("status", "archived") != "archived":
            raise Conflict("A delivered mart can only be archived.")
        cur.execute(
            f"UPDATE marts SET {', '.join(sets)} WHERE id = %s RETURNING id, name, status, preferences",
            (*params, mart_id),
        )
        out = dict(cur.fetchone())
    out["id"] = str(out["id"])
    return out


def reorder_items(mart_id: str, item_ids: Any) -> dict[str, Any]:
    """Set the display order of a mart's finds in one write: item_ids is the full order.

    One call, not a swap of two PATCHes: if the second of two saves failed, both items
    would share a position. The list must name every item in the mart exactly once.
    """
    if not isinstance(item_ids, list) or not all(isinstance(i, str) for i in item_ids):
        raise ReviewError("Send the full list of item ids.")
    if len(set(item_ids)) != len(item_ids):
        raise ReviewError("An item is listed twice.")
    with _db().get_connection() as conn:
        cur = conn.cursor()
        mart = _mart_for_write(cur, mart_id)
        if mart["status"] not in OPEN_STATUSES:
            raise Conflict(f"This mart is {mart['status']}; its finds are locked.")
        cur.execute("SELECT id FROM mart_items WHERE mart_id = %s", (mart_id,))
        existing = {str(r["id"]) for r in cur.fetchall()}
        if existing != set(item_ids):
            raise ReviewError("The list doesn't match this mart's finds; refresh and try again.")
        if item_ids:
            cur.execute(
                """
                UPDATE mart_items AS i SET position = o.pos
                FROM unnest(%s::uuid[]) WITH ORDINALITY AS o(id, pos)
                WHERE i.id = o.id AND i.mart_id = %s
                """,
                (item_ids, mart_id),
            )
        _mark_in_review(cur, mart_id)
    return {"id": mart_id, "order": item_ids}


def publish(mart_id: str, base_url: str, send: Callable[[dict[str, Any], str], bool] | None) -> dict[str, Any]:
    """Deliver a mart: mint the magic link, mark delivered, email it.

    `send(mart, link) -> bool` emails the customer; None = the founder will send the link
    themselves (e.g. while the eura.style sending domain isn't authenticated). If `send`
    returns False the whole thing rolls back and DeliveryFailed is raised.
    """
    token = secrets.token_urlsafe(32)
    with _db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id, email, name, status FROM marts WHERE id = %s FOR UPDATE", (mart_id,))
        mart = cur.fetchone()
        if not mart:
            raise NotFound("No such mart.")
        if mart["status"] in ("delivered", "archived"):
            raise Conflict(f"This mart is already {mart['status']}.")
        cur.execute(
            "SELECT count(*) AS n FROM mart_items WHERE mart_id = %s AND status = 'approved'",
            (mart_id,),
        )
        approved = cur.fetchone()["n"]
        if not approved:
            raise ReviewError("Approve at least one find before publishing.")
        cur.execute(
            "UPDATE marts SET status = 'delivered', delivered_at = NOW(), access_token_hash = %s WHERE id = %s",
            (token_hash(token), mart_id),
        )
        # eura.style is static (GitHub Pages): /m/ is one page, so the id rides in the
        # query. The token stays in the fragment, which browsers never send anywhere.
        link = f"{base_url.rstrip('/')}/m/?id={mart_id}#t={token}"
        info = {"id": str(mart["id"]), "email": mart["email"], "name": mart["name"], "approved": approved}
        emailed = False
        if send is not None:
            if not send(info, link):
                raise DeliveryFailed("The delivery email wasn't sent; nothing was published.")
            emailed = True
    return {"id": info["id"], "link": link, "emailed": emailed, "approved": approved}


def publish_refresh(mart_id: str, base_url: str, send: Callable[[dict[str, Any], str], bool]) -> dict[str, Any]:
    """Publish a manually curated update only while the customer is opted in."""
    token = secrets.token_urlsafe(32)
    with _db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, email, name, status, updates_enabled, published_batch FROM marts WHERE id = %s FOR UPDATE",
            (mart_id,),
        )
        mart = cur.fetchone()
        if not mart:
            raise NotFound("No such mart.")
        if mart["status"] != "delivered" or not mart["updates_enabled"]:
            raise Conflict("The customer has not enabled updates for this mart.")
        batch = mart["published_batch"] + 1
        cur.execute(
            "SELECT count(*) AS n FROM mart_items WHERE mart_id = %s AND batch_no = %s AND status = 'approved'",
            (mart_id, batch),
        )
        approved = cur.fetchone()["n"]
        if not approved:
            raise ReviewError("Approve at least one new find before publishing.")
        cur.execute(
            "INSERT INTO mart_access_tokens (mart_id, token_hash) VALUES (%s, %s)", (mart_id, token_hash(token))
        )
        cur.execute("UPDATE marts SET published_batch = %s, last_refresh_at = NOW() WHERE id = %s", (batch, mart_id))
        link = f"{base_url.rstrip('/')}/m/?id={mart_id}#t={token}"
        info = {"id": str(mart["id"]), "email": mart["email"], "name": mart["name"], "approved": approved}
        if not send(info, link):
            raise DeliveryFailed("The update email wasn't sent; the new finds weren't published.")
    return {"id": info["id"], "link": link, "emailed": True, "approved": approved}
