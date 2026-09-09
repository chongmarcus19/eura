"""The Sean Ellis product-market-fit question, asked once per user.

WHY THIS IS SOLICITED, AND WHAT IT REVERSES. `api/routes/feedback.py` and board #223
ruled that feedback should be "findable, not solicited" — an in-session control was
designed and deliberately cut. This endpoint is the knowing exception. The Sean Ellis
number is only interpretable against a response RATE, and a passive row in Settings at
TestFlight cohort size returns approximately nothing; a prompt nobody answers measures
the same amount as not asking. The concession to #223 is WHEN, not whether: the client
shows this after an intentional hang-up, never mid-conversation, and exactly once.

ELIGIBILITY IS DECIDED HERE, NOT ON THE PHONE. "Session 5 or day 14, whichever comes
first" needs a session count, and `useHumeEVI.ts` already records the rule that governs
this: a client-asserted count is a HINT, not a fact — a reinstall resets it — and the
backend owns the authoritative answer once `user_id` resolves. Migration 071 is what made
the count answerable at all; before it there was no durable record that a session existed.

ONE POST, NOT TWO. An earlier design wrote the row on the three-way answer and sent the
free text as a second call. `ON CONFLICT (user_id) DO NOTHING` would have swallowed that
second call in silence — the user types the most valuable answer in the whole instrument
and it disappears behind a 200. Both fields travel together; Skip sends the answer with
`alternative_text: null`.

WHAT THE CLIENT IS TRUSTED FOR: the answer and the optional sentence. Nothing else. The
user is the authed user, the timestamp is the server's, and eligibility is recomputed
rather than taken from the request.
"""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from api.auth import get_current_user, rate_limiter
from api.schemas import ApiResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/pmf", tags=["PMF"])

_MAX_ALTERNATIVE_CHARS = 1000
_LEVELS = ("very", "somewhat", "not")

# "Session 5 or day 14, whichever comes first." Session 5 is roughly where a tester has
# formed an opinion worth recording; day 14 catches the ones who use it rarely but do
# have one. Whichever-comes-first because the two populations we most want to hear from
# — heavy users and lapsed ones — sit at opposite ends.
_ELIGIBLE_SESSIONS = 5
_ELIGIBLE_DAYS = 14


class PmfSubmission(BaseModel):
    """Everything the client is allowed to assert."""

    disappointment_level: str = Field(..., description="very | somewhat | not")
    alternative_text: str | None = Field(None, description='Optional: "What would you use instead?"')

    @field_validator("disappointment_level")
    @classmethod
    def _level_is_known(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in _LEVELS:
            raise ValueError(f"disappointment_level must be one of {', '.join(_LEVELS)}")
        return v

    @field_validator("alternative_text")
    @classmethod
    def _alternative_is_bounded(cls, v: str | None) -> str | None:
        # Empty and whitespace-only both mean "they skipped it", and NULL is how that is
        # recorded — an empty string would look like an answer in every query.
        if v is None:
            return None
        v = v.strip()
        if not v:
            return None
        if len(v) > _MAX_ALTERNATIVE_CHARS:
            raise ValueError(f"alternative_text cannot exceed {_MAX_ALTERNATIVE_CHARS} characters.")
        return v


def _eligibility(user_id: str) -> dict[str, Any]:
    """Should this user see the survey? Blocking; call in a thread.

    One query, three facts: have they already answered, how many sessions have they had,
    and how old is the account. Answered always wins — the survey is once per user for
    the life of the account, and a re-ask would be both annoying and uninterpretable.
    """
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT
                EXISTS (SELECT 1 FROM pmf_survey WHERE user_id = %s)          AS answered,
                (SELECT COUNT(*) FROM session_activity WHERE user_id = %s)    AS sessions,
                (SELECT created_at <= NOW() - (%s * INTERVAL '1 day')
                   FROM users WHERE user_id = %s)                             AS old_enough
            """,
            (user_id, user_id, _ELIGIBLE_DAYS, user_id),
        )
        row = cursor.fetchone() or {}

    answered = bool(row.get("answered"))
    sessions = int(row.get("sessions") or 0)
    old_enough = bool(row.get("old_enough"))
    return {
        "eligible": (not answered) and (sessions >= _ELIGIBLE_SESSIONS or old_enough),
        "answered": answered,
        "sessions": sessions,
    }


def _insert_response(user_id: str, submission: PmfSubmission) -> bool:
    """Store one response. Returns False when the user had already answered.

    ON CONFLICT DO NOTHING against the UNIQUE(user_id) constraint: a retry, a double tap
    or a second device is one row and the FIRST answer, with no read-before-write.
    """
    from services.storage.closet_db import ClosetDatabase

    db = ClosetDatabase()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO pmf_survey (user_id, disappointment_level, alternative_text)
            VALUES (%s, %s, %s)
            ON CONFLICT (user_id) DO NOTHING
            RETURNING id
            """,
            (user_id, submission.disappointment_level, submission.alternative_text),
        )
        return cursor.fetchone() is not None


@router.get("/eligibility", response_model=ApiResponse)
async def get_eligibility(current_user: dict = Depends(get_current_user)):
    """Whether to show the survey. Degrades to "don't ask" rather than failing a screen."""
    user_id = current_user["user_id"]
    try:
        data = await asyncio.to_thread(_eligibility, user_id)
    except Exception:
        # A failed eligibility read must never break the screen this is mounted on, and
        # not asking is always the safe direction: the survey is once per user, so a
        # false "eligible" spends the only chance we get.
        logger.warning("[PMF] eligibility check failed — defaulting to not eligible", exc_info=True)
        return {"success": True, "data": {"eligible": False, "answered": False, "sessions": 0}}
    return {"success": True, "data": data}


@router.post("", response_model=ApiResponse)
async def submit_pmf(
    submission: PmfSubmission,
    current_user: dict = Depends(get_current_user),
):
    """Store this user's one response."""
    user_id = current_user["user_id"]

    # UNPACK THE TUPLE. `is_rate_limited` returns (is_limited, remaining, reset), and a
    # populated tuple is always truthy — `if rate_limiter.is_rate_limited(...)` limits
    # every caller on their FIRST request. Two endpoints shipped with that bug (#729);
    # feedback.py documents it at its own call site. This is not a third.
    is_limited, _, _ = rate_limiter.is_rate_limited(f"pmf:{user_id}", 5, 3600)
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts — try again shortly.",
            headers={"X-Error-Code": "PMF_RATE_LIMITED"},
        )

    try:
        stored = await asyncio.to_thread(_insert_response, user_id, submission)
    except Exception:
        logger.error("[PMF] could not store response", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Couldn't save that — please try again.",
            headers={"X-Error-Code": "PMF_WRITE_FAILED"},
        ) from None

    # A repeat is a 200, not a 409. The client's job is to stop showing the survey, and
    # it has already done that locally; an error here would make it retry something that
    # is correctly finished. `stored` says which happened, for anyone counting.
    logger.info(
        f"[PMF] level={submission.disappointment_level} stored={stored} has_text={bool(submission.alternative_text)}"
    )
    return {"success": True, "data": {"stored": stored}}
