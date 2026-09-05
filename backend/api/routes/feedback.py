"""Tester feedback capture — the pointer from a complaint to a transcript.

WHY THIS EXISTS. Founder transcript review is the TestFlight readiness gate, but
a tester had no way to tell us WHICH transcript to read. One free-text box in
Settings closes that loop (board #221, scoped by #223).

WHAT MAKES IT MORE THAN A SUGGESTION BOX. #223 cut the in-session surface, so
there is no turn id and the client sends no identity at all. Everything that
makes a report actionable is attached SERVER-SIDE at submit time: the user's most
recent session ids, resolved from `raw_session_logs` and scoped to the authed
user. A tester typing "the shopping stuff felt off" points us at three
transcripts to read instead of zero, at zero frontend cost. That attachment is
the feature; without it this endpoint stores opinions we cannot act on.

WHY raw_session_logs AND NOT turn_records. Measured 2026-09-04 against prod:
raw_session_logs held 40 distinct sessions to turn_records' 20, with 22 sessions
present in raw and absent from turn_records. `turn_record.begin_turn` is called
from exactly two places — the live CLM path and the visual-QA MMS path — so
onboarding, text and sandbox turns never open a turn record. Resolving from
turn_records would silently drop every onboarding session, which at TestFlight is
where a first-impression complaint is most likely to come from.

WHAT THE CLIENT IS TRUSTED FOR: the body, and an optional category chip. Nothing
else. `app_version` and `platform` are accepted but recorded as CLAIMS — the
server has no way to know the installed build, so they are evidence, not facts,
and never reach an authorization decision.

OUT OF SCOPE, DELIBERATELY (#221). No ratings, NPS or CSAT — at TestFlight cohort
size a quantitative score is noise. No voice-path intent: feedback text must
never reach the coaching prompt, because a user saying "that was wrong" making
Eura apologise or narrate herself violates the voice spec. This is an outcome
signal, not a conversation.
"""

import asyncio
import logging
import os
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from api.auth import get_current_user, rate_limiter
from api.schemas import ApiResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/feedback", tags=["Feedback"])

# HELD OFF UNTIL A REPORT HAS SOMEWHERE TO LAND. Not the usual rollout caution —
# this endpoint is authed, rate limited, additive, and can't touch the voice path,
# so the code risk was never the reason. The reason is a promise: the Settings
# sheet answers a submission with "Stay tuned for future updates", and until a
# notification surface exists nobody is watching the table, so that sentence is
# one we can't keep. Collecting feedback into a place no one reads is worse than
# not asking — it spends a tester's goodwill exactly once.
#
# TO TURN IT ON, both halves, or neither:
#   1. set FEEDBACK_WEBHOOK_URL (Slack incoming webhook), or wire the Twilio
#      outbound path — TWILIO_ACCOUNT_SID/TWILIO_AUTH_TOKEN and the founder
#      phone map (VISUAL_QA_FOUNDER_PHONES) already exist for visual QA, so only
#      a `messages.create` call is missing.
#   2. set EURA_FEEDBACK_CAPTURE=1, and re-add <FeedbackRow /> to ProfileScreen.
#
# UNSET fails OFF — that is the hold. A value that is SET but unrecognised fails
# ON, so a typo in the var on the day we enable it cannot silently leave the
# feature dark while everyone believes it shipped.
_ENABLED = os.getenv("EURA_FEEDBACK_CAPTURE", "false").strip().lower() not in ("0", "false", "no", "off", "")

# Unset is a SUPPORTED STATE, not a misconfiguration: the row is still written and
# we log a warning. Delivery must never be the reason a tester's report is lost.
_WEBHOOK_URL = os.getenv("FEEDBACK_WEBHOOK_URL", "").strip()

_MAX_BODY_CHARS = 2000
_CATEGORIES = ("coaching", "shopping", "voice", "bug", "other")

# How many recent sessions to attach. Three is the number that makes a vague
# report readable without turning transcript review into an afternoon.
_RECENT_SESSIONS = 3

# Substrings that disqualify an env var from the attached flag snapshot even if it
# is named EURA_*. The snapshot is by prefix so it cannot drift out of date as
# flags are added — this is the guard that keeps a future EURA_SOMETHING_KEY from
# riding into the database and a Slack channel. Audit K6 was exactly this shape.
_SECRET_MARKERS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL", "URL", "DSN")

# Fire-and-forget delivery tasks. HELD, because asyncio keeps only a weak
# reference to a bare create_task and an un-held task can be collected in flight.
# Discarded on completion so this cannot become the unbounded anchor the cost
# audit found on _ingest_tasks.
_webhook_tasks: set[asyncio.Task] = set()


class FeedbackSubmission(BaseModel):
    """Everything the client is allowed to assert."""

    body: str = Field(..., description="What the tester wrote.")
    category: str | None = Field(None, description="Optional chip: coaching|shopping|voice|bug|other.")
    # Client-asserted and stored as such. There is no version header today and
    # User-Agent is client-controlled too, so there is no server-side alternative;
    # the honest handling is to record it as a claim and never trust it.
    app_version: str | None = Field(None, max_length=64)
    platform: str | None = Field(None, max_length=32)

    @field_validator("body")
    @classmethod
    def _body_is_present_and_bounded(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("Feedback body cannot be empty.")
        if len(v) > _MAX_BODY_CHARS:
            raise ValueError(f"Feedback body cannot exceed {_MAX_BODY_CHARS} characters.")
        return v

    @field_validator("category")
    @classmethod
    def _category_is_known(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        if not v:
            return None
        if v not in _CATEGORIES:
            raise ValueError(f"category must be one of {', '.join(_CATEGORIES)}")
        return v


def _server_flag_snapshot() -> dict[str, str]:
    """The EURA_* flag state at submit time, by prefix rather than a hand-kept list.

    A hand-listed set is wrong the first week someone adds a flag and forgets this
    file. Scanning by prefix cannot drift — at the cost of needing the secret
    guard above, since the prefix does not promise a value is safe to store.
    """
    snapshot: dict[str, str] = {}
    for name, value in os.environ.items():
        if not name.startswith("EURA_"):
            continue
        if any(marker in name.upper() for marker in _SECRET_MARKERS):
            continue
        snapshot[name] = value[:64]
    return snapshot


def _recent_session_ids(user_id: str) -> list[str]:
    """This user's most recent session ids, newest first. Blocking; call in a thread.

    SCOPED BY user_id, and that is the half that matters. A resolver that attaches
    someone else's recent sessions returns 200 and passes any shape check, and we
    would be reading a stranger's transcript against this tester's complaint.
    """
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT session_id, MAX(timestamp) AS last_seen
            FROM raw_session_logs
            WHERE user_id = %s
            GROUP BY session_id
            ORDER BY last_seen DESC
            LIMIT %s
            """,
            (user_id, _RECENT_SESSIONS),
        )
        return [str(row["session_id"]) for row in cursor.fetchall()]


def _insert_feedback(
    *,
    user_id: str,
    session_id: str | None,
    submission: FeedbackSubmission,
    flags: dict[str, Any],
) -> str:
    """Store one report. Blocking; call in a thread."""
    import json

    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO user_feedback
                (user_id, session_id, source, category, body, app_version, platform, flags)
            VALUES (%s, %s, 'settings', %s, %s, %s, %s, %s::jsonb)
            RETURNING id
            """,
            (
                user_id,
                session_id,
                submission.category,
                submission.body,
                submission.app_version,
                submission.platform,
                json.dumps(flags),
            ),
        )
        return str(cursor.fetchone()["id"])


async def _deliver_to_slack(
    *, feedback_id: str, user_id: str, submission: FeedbackSubmission, sessions: list[str]
) -> None:
    """Post one report to the Slack incoming webhook. Never raises.

    Feedback that lands somewhere we have to remember to check becomes write-only
    within two weeks (#221), which is why delivery exists at all — but a failed
    delivery must never cost the row, so this runs detached and swallows
    everything. The database is the record; Slack is the reminder.
    """
    # ESCAPE THE BODY. Slack parses control sequences out of `text`, so an
    # unescaped `<!channel>` typed into the feedback box notifies everyone in the
    # channel — a tester could ring the founders' phones at will, and the 10/hour
    # limiter bounds that to annoying rather than preventing it. Escaping `&`, `<`
    # and `>` is Slack's own documented fix, and `&` must go first or it
    # double-escapes the entities the other two produce.
    body = submission.body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    lines = [
        f"*Feedback* ({submission.category or 'uncategorised'}) from `{user_id}`",
        f"> {body}",
        f"_sessions:_ {', '.join(f'`{s}`' for s in sessions) if sessions else 'none on record'}",
        f"_client-asserted:_ {submission.platform or '?'} {submission.app_version or '?'} · _id:_ `{feedback_id}`",
    ]
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(_WEBHOOK_URL, json={"text": "\n".join(lines)})
        if resp.status_code >= 400:
            logger.warning(
                f"[FEEDBACK] webhook rejected delivery: {resp.status_code} — row {feedback_id} is still stored"
            )
    except Exception as e:
        logger.warning(f"[FEEDBACK] webhook delivery failed ({type(e).__name__}) — row {feedback_id} is still stored")


@router.post("", response_model=ApiResponse)
async def submit_feedback(
    submission: FeedbackSubmission,
    current_user: dict = Depends(get_current_user),
):
    """Store one tester report, with the user's recent sessions attached server-side."""
    if not _ENABLED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Feedback capture is not available.",
            headers={"X-Error-Code": "FEEDBACK_DISABLED"},
        )

    user_id = current_user["user_id"]

    # UNPACK THE TUPLE. `is_rate_limited` returns (is_limited, remaining, reset),
    # and a populated tuple is always truthy — `if rate_limiter.is_rate_limited(...)`
    # limits every caller on their first request. Both limiters added in #729 have
    # that bug; see the commit that fixes them.
    #
    # 10/hour matches the shape of the other metered write paths. Unlike the CLM
    # fuse (which calls `_mem_check` directly and really is per-process), this path
    # goes through the DB-backed limiter, so the bound holds across workers.
    is_limited, _, _ = rate_limiter.is_rate_limited(f"feedback:{user_id}", 10, 3600)
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="You've sent a lot of feedback just now — try again a bit later.",
            headers={"X-Error-Code": "FEEDBACK_RATE_LIMITED"},
        )

    # A user with no sessions yet is a report we especially want — someone who
    # installed, never got Eura to talk, and is telling us so. Resolution failure
    # therefore degrades to "no sessions attached", never to a rejected report.
    try:
        sessions = await asyncio.to_thread(_recent_session_ids, user_id)
    except Exception:
        logger.warning("[FEEDBACK] session resolution failed — storing the report unattached", exc_info=True)
        sessions = []

    flags: dict[str, Any] = {
        "recent_session_ids": sessions,
        "server_flags": _server_flag_snapshot(),
    }

    try:
        feedback_id = await asyncio.to_thread(
            _insert_feedback,
            user_id=user_id,
            session_id=sessions[0] if sessions else None,
            submission=submission,
            flags=flags,
        )
    except Exception:
        logger.error("[FEEDBACK] could not store report", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Couldn't save that — please try again.",
            headers={"X-Error-Code": "FEEDBACK_WRITE_FAILED"},
        ) from None

    logger.info(f"[FEEDBACK] stored id={feedback_id} category={submission.category} sessions_attached={len(sessions)}")

    if _WEBHOOK_URL:
        task = asyncio.create_task(
            _deliver_to_slack(feedback_id=feedback_id, user_id=user_id, submission=submission, sessions=sessions)
        )
        _webhook_tasks.add(task)
        task.add_done_callback(_webhook_tasks.discard)
    else:
        logger.warning(f"[FEEDBACK] FEEDBACK_WEBHOOK_URL unset — row {feedback_id} stored with no notification")

    return {"success": True, "data": {"id": feedback_id, "sessions_attached": len(sessions)}}
