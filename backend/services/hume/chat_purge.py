"""Record + fail-safe for Hume EVI chat data at account-deletion time (audit H4).

CURRENT STATE (verified 2026-09-03 in the Hume dashboard). Data retention is
OFF at the account level: "Hume will not save chat history for any
conversations that are held while data retention is off." So no voice
transcripts or audio are stored on Hume's side today, and account deletion
does not need to reach anywhere at Hume — nothing exists to purge.

WHY THIS FILE STILL EXISTS. Data retention is an ACCOUNT-LEVEL toggle. The
moment it is turned on (for evals, warm-cache experiments, debugging), every
subsequent voice session leaves a transcript at Hume. If we start recording
chat_ids only AFTER retention flips on, we forget everyone who spoke to us
while it was on but before we noticed. So we record continuously as a
fail-safe: if retention is ever on, the id list is already accurate.

WHY THERE IS NO REST DELETE CALL. Hume does not expose a per-chat delete
endpoint (verified 2026-09-03 against the Speech-to-speech EVI API reference:
Delete voice / Delete prompt / Delete prompt version exist, no Delete chat).
Deletion is managed through the account-level retention toggle plus a
support-ticket path for GDPR/CCPA data-subject requests. An HTTP DELETE call
guessed at a URL that does not exist would 404 on every request and log
"delete failed" — worse than doing nothing, because it would look like the
promise was kept when it was not. The purge helper below logs the recorded
id list at deletion time and points at the actual control.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# Bounded array size. Hume caps its own history and a launch-year user
# accumulates order-of-100 chats. 500 gives comfortable headroom while
# keeping the column from growing unbounded.
_MAX_TRACKED_CHATS = 500


def record(db, user_id: str, chat_id: str) -> None:
    """Append `chat_id` to users.hume_chat_ids for `user_id`. Idempotent and bounded.

    Never raises: this runs from a background session-end task and MUST NOT take
    down distillation on a schema issue or transient DB error.
    """
    if not (isinstance(user_id, str) and isinstance(chat_id, str) and user_id and chat_id):
        return
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                # array_append+DISTINCT via array_agg keeps dedupe cost inside Postgres
                # and inside one round-trip. The nested SELECT bounds the array from
                # the tail so the newest chat wins if we ever hit the cap.
                """
                UPDATE users
                SET hume_chat_ids = (
                    SELECT ARRAY(
                        SELECT DISTINCT unnest(
                            (COALESCE(hume_chat_ids, ARRAY[]::text[]) || ARRAY[%s])[
                                GREATEST(1, array_length(
                                    COALESCE(hume_chat_ids, ARRAY[]::text[]) || ARRAY[%s], 1
                                ) - %s + 1):
                            ]
                        )
                    )
                )
                WHERE user_id = %s
                """,
                (chat_id, chat_id, _MAX_TRACKED_CHATS, user_id),
            )
    except Exception as e:
        logger.warning(
            "[H4] hume chat_id record failed (non-fatal): user=%s chat=%s err=%s",
            user_id,
            chat_id,
            type(e).__name__,
        )


def _read_chat_ids(db, user_id: str) -> list[str]:
    try:
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT hume_chat_ids FROM users WHERE user_id = %s", (user_id,))
            row = cursor.fetchone()
        if not row:
            return []
        arr = row.get("hume_chat_ids") if isinstance(row, dict) else row[0]
        return [c for c in (arr or []) if isinstance(c, str) and c]
    except Exception as e:
        logger.warning("[H4] hume chat_id read failed: user=%s err=%s", user_id, type(e).__name__)
        return []


def purge_at_deletion(db, user_id: str) -> dict:
    """Log the chat_ids that would need purging IF Hume account retention is ever on.

    Today (retention OFF at the account level), nothing is stored at Hume so
    there is nothing to purge — the id list is diagnostic, not actionable, and
    the account-deletion cascade below this call in delete_account drops the
    tracking column from our own DB.

    If retention was on for any part of this user's lifetime, complete the
    Hume-side purge by (a) turning the retention toggle OFF at the account
    level and confirming with Hume that historical chats purge on their side,
    or (b) opening a GDPR/CCPA data-subject deletion ticket with Hume support
    naming the chat_ids in the log line below. There is no REST endpoint that
    does per-chat deletion — the account toggle IS the control.

    Returns a summary dict for the caller to log; never raises.
    """
    chat_ids = _read_chat_ids(db, user_id)
    if not chat_ids:
        return {"tracked": 0, "action": "none", "reason": "no_chats_recorded"}

    logger.warning(
        "[H4] user %s has %d Hume chat_id(s) recorded. Hume account data retention is the "
        "control (there is no per-chat REST DELETE). Today retention is OFF at the account "
        "level so nothing is stored at Hume and this list is diagnostic only. If retention was "
        "ever turned on, purge these ids via the Hume dashboard retention toggle or a support "
        "request: %s",
        user_id,
        len(chat_ids),
        ",".join(chat_ids),
    )
    return {"tracked": len(chat_ids), "action": "logged", "reason": "no_api_endpoint"}
