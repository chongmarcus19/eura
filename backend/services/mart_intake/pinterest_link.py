"""Anonymous "Connect Pinterest" for eura.style/make.

WHY NOT THE APP'S FLOW. api/routes/pinterest.py ties every token to a logged-in Eura
user (pinterest_connections.user_id) and sends the browser back to the app's mira://
deep link. A web visitor has no account. This is a separate, smaller flow that reuses
the app's OAuth token exchange (PinterestOAuth) and API client (PinterestClient).

THE LINK LIVES 24 HOURS AND IS READ-ONLY. One row in mart_pinterest_links per click,
keyed by sha256(state); the state is the visitor's bearer credential and is never
stored in clear. Scopes are read-only (no boards:write — the app's "Eura Style" board is
not part of this). The token is Fernet-encrypted at rest, used to list boards and, after
submit, to read the chosen boards' pins; then the row is deleted. Pinterest has no
token-revocation endpoint, so deleting our only copy is the revoke.

FLOW.
  start(mode, return_to)      -> state + Pinterest authorize URL
  complete(state, code|error) -> on the callback: exchange the code, store the token
  status(state)               -> pending / connected / denied / failed (the form polls this)
  list_boards(state)          -> the visitor's boards for the picker
  attach_board_pins(state, picks) -> after submit: pins onto mart_references.meta, delete
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from psycopg2.extras import Json

logger = logging.getLogger(__name__)

LINK_TTL = timedelta(hours=24)
MODES = ("popup", "redirect")
RETURNS = ("page", "popup")
MAX_STATE = 128
PINS_PER_BOARD = 50
# Read-only. Secret boards need Pinterest to grant the *_secret scopes to our app;
# off until we've confirmed it does (a scope the app lacks fails the whole consent).
_BASE_SCOPES = ["boards:read", "pins:read", "user_accounts:read"]
_SECRET_SCOPES = ["boards:read_secret", "pins:read_secret"]
DEFAULT_REDIRECT = "https://api.eura.style/marts/pinterest/callback"


class LinkNotFound(LookupError):
    """No live link for this state (unknown, expired, or already used)."""


class LinkUnavailable(RuntimeError):
    """Pinterest isn't configured on this server."""


def _db():
    from services.storage.closet_db import ClosetDatabase

    return ClosetDatabase()


def scopes() -> list[str]:
    return _BASE_SCOPES + (_SECRET_SCOPES if os.getenv("MARTS_PINTEREST_SECRET_BOARDS") == "1" else [])


def redirect_uri() -> str:
    return os.getenv("MARTS_PINTEREST_REDIRECT_URI", DEFAULT_REDIRECT)


def _oauth():
    from services.pinterest.oauth import PinterestOAuth, PinterestOAuthError

    try:
        return PinterestOAuth(
            client_id=os.getenv("PINTEREST_APP_ID"),
            client_secret=os.getenv("PINTEREST_APP_SECRET"),
            redirect_uri=redirect_uri(),
        )
    except (PinterestOAuthError, ValueError) as e:
        raise LinkUnavailable(str(e)) from None


def _fernet():
    """Encryption key: MARTS_TOKEN_KEY if set, else derived from JWT_SECRET_KEY."""
    from cryptography.fernet import Fernet

    raw = os.getenv("MARTS_TOKEN_KEY")
    if raw:
        return Fernet(raw.encode())
    secret = os.getenv("JWT_SECRET_KEY")
    if not secret:
        raise LinkUnavailable("No key to encrypt Pinterest tokens with.")
    digest = hashlib.sha256(f"mart-pinterest-link:{secret}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def state_hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def _valid_state(state: str | None) -> str:
    if not state or len(state) > MAX_STATE:
        raise LinkNotFound("No such link.")
    return state


# ---------------------------------------------------------------- the round trip


def start(mode: str, return_to: str) -> dict[str, str]:
    if mode not in MODES or return_to not in RETURNS:
        raise ValueError("bad mode")
    oauth = _oauth()
    state = secrets.token_urlsafe(32)
    url, _ = oauth.get_authorization_url(scopes=scopes(), state=state)
    with _db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM mart_pinterest_links WHERE expires_at < NOW()")
        cur.execute(
            "INSERT INTO mart_pinterest_links (state_hash, expires_at, mode, return_to) VALUES (%s, %s, %s, %s)",
            (state_hash(state), datetime.now(timezone.utc) + LINK_TTL, mode, return_to),
        )
    return {"state": state, "authorize_url": url}


async def complete(state: str | None, code: str | None, error: str | None) -> dict[str, str]:
    """Record the callback. Returns {status, mode, return_to}. Never raises for a
    Pinterest-side failure: the visitor gets a message, not a stack trace."""
    state = _valid_state(state)
    with _db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT mode, return_to, status FROM mart_pinterest_links WHERE state_hash = %s AND expires_at > NOW()",
            (state_hash(state),),
        )
        row = cur.fetchone()
    if not row:
        raise LinkNotFound("No such link.")
    if row["status"] != "pending":  # a reload of the callback page
        return {"status": row["status"], "mode": row["mode"], "return_to": row["return_to"]}

    token_enc = None
    if error or not code:
        outcome = "denied" if (error or "") == "access_denied" else "failed"
    else:
        try:
            tokens = await _oauth().exchange_code_direct(code)
            token_enc = _fernet().encrypt(tokens["access_token"].encode()).decode()
            outcome = "connected"
        except Exception as e:  # network, bad code, missing key — all "try again or paste"
            logger.warning(f"[MART_PINTEREST] token exchange failed: {type(e).__name__}: {e}")
            outcome = "failed"
    with _db().get_connection() as conn:
        conn.cursor().execute(
            "UPDATE mart_pinterest_links SET status = %s, access_token_enc = %s"
            " WHERE state_hash = %s AND status = 'pending'",
            (outcome, token_enc, state_hash(state)),
        )
    return {"status": outcome, "mode": row["mode"], "return_to": row["return_to"]}


def status(state: str | None) -> str:
    state = _valid_state(state)
    with _db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT status FROM mart_pinterest_links WHERE state_hash = %s AND expires_at > NOW()",
            (state_hash(state),),
        )
        row = cur.fetchone()
    if not row:
        raise LinkNotFound("No such link.")
    return row["status"]


def _token(state: str | None) -> str:
    state = _valid_state(state)
    with _db().get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT access_token_enc FROM mart_pinterest_links"
            " WHERE state_hash = %s AND status = 'connected' AND expires_at > NOW()",
            (state_hash(state),),
        )
        row = cur.fetchone()
    if not row or not row["access_token_enc"]:
        raise LinkNotFound("No such link.")
    return _fernet().decrypt(row["access_token_enc"].encode()).decode()


def delete(state: str) -> None:
    with _db().get_connection() as conn:
        conn.cursor().execute("DELETE FROM mart_pinterest_links WHERE state_hash = %s", (state_hash(state),))


# ---------------------------------------------------------------- boards and pins


def _cover(board: dict[str, Any]) -> str | None:
    media = board.get("media") or {}
    url = media.get("image_cover_url")
    if not url:
        thumbs = media.get("pin_thumbnail_urls") or []
        url = thumbs[0] if thumbs else None
    return url if isinstance(url, str) and url.startswith("https://") else None


async def list_boards(state: str | None) -> dict[str, Any]:
    from services.pinterest.client import PinterestClient

    token = _token(state)
    async with PinterestClient(token) as client:
        account = await client.get_user_account()
        boards = await client.get_boards(page_size=250)
    return {
        "username": account.get("username"),
        "boards": [
            {
                "id": str(b.get("id")),
                "name": b.get("name") or "Untitled board",
                "pin_count": b.get("pin_count"),
                "privacy": b.get("privacy"),
                "cover": _cover(b),
            }
            for b in boards
            if b.get("id")
        ],
    }


async def attach_board_pins(state: str, picks: list[tuple[str, str]]) -> None:
    """Background, after the submission is saved: read each chosen board's pins onto its
    mart_references row (meta), then delete the link. `picks` = [(reference_id, board_id)].
    Best effort: a failure leaves the reference with an error note; the board name and
    link are already saved, so the founders still know what was picked."""
    from services.pinterest.client import PinterestClient

    results: dict[str, dict[str, Any]] = {}
    try:
        token = _token(state)
        async with PinterestClient(token) as client:
            for ref_id, board_id in picks:
                try:
                    pins = await client.get_board_pins_list(board_id, limit=PINS_PER_BOARD)
                    results[ref_id] = {
                        "pins": [
                            {"id": str(p.get("id")), "image_url": PinterestClient.extract_image_url(p, size="600x")}
                            for p in pins
                            if p.get("id")
                        ],
                    }
                except Exception as e:
                    logger.warning(f"[MART_PINTEREST] board {board_id}: {type(e).__name__}: {e}")
                    results[ref_id] = {"pins": [], "error": "Couldn't read this board's pins."}
    except LinkNotFound:
        results = {ref_id: {"pins": [], "error": "The Pinterest link had expired."} for ref_id, _ in picks}
    except Exception as e:
        logger.warning(f"[MART_PINTEREST] pin fetch failed: {type(e).__name__}: {e}")
        results = {ref_id: {"pins": [], "error": "Couldn't reach Pinterest."} for ref_id, _ in picks}

    with _db().get_connection() as conn:
        cur = conn.cursor()
        for ref_id, extra in results.items():
            cur.execute(
                "UPDATE mart_references SET meta = COALESCE(meta, '{}'::jsonb) || %s WHERE id = %s",
                (Json(extra), ref_id),
            )
        cur.execute("DELETE FROM mart_pinterest_links WHERE state_hash = %s", (state_hash(state),))
    logger.info(f"[MART_PINTEREST] attached pins for {len(picks)} board(s); link deleted")
