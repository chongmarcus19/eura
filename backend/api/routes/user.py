"""
User management routes for Mira API.
Handles user profile operations and style preferences.
"""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel

from api.auth import get_current_user
from api.models import UserModel
from api.schemas import ApiResponse, UpdateProfileRequest, UpdateStyleProfileRequest
from services.apple import signin as apple_signin
from services.onboarding.quiz_taste import normalize_quiz_preferences, synthesize_onboarding_anchor
from services.mart.daily_refresh import build_candidate_for_user, current_eura_day
from services.storage import s3_storage
from services.storage.closet_db import ClosetDatabase
from services.taste.confidence import ONBOARDING_SESSION, SOURCE_ONBOARDING_QUIZ


class CompleteOnboardingRequest(BaseModel):
    """Optional body for PUT /user/onboarding-status. `gender` is the onboarding presentation
    pick ("womenswear"/"menswear"/"both-fluid"); when present it's persisted to the two backend
    gender reads (convergence Cluster A). Absent/None keeps the endpoint's original no-body
    behavior — shipped clients that PUT with no body still just mark onboarding complete."""

    gender: str | None = None


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/user", tags=["User Management"])
_PROFILE_MART_BUILDS: dict[str, asyncio.Task] = {}

# Initialize models
user_model = UserModel()
db = ClosetDatabase()


@router.get("/stats", response_model=ApiResponse)
async def get_stats(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """Get lightweight user statistics (item count, outfit count)."""
    stats = user_model.get_user_stats(current_user["user_id"])
    return {"success": True, "data": stats}


@router.get("/profile", response_model=ApiResponse)
async def get_profile(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Get the current user's profile.

    Returns complete user information including style profile,
    preferences, and statistics.
    """
    user = user_model.get_user_by_id(current_user["user_id"])

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found", headers={"X-Error-Code": "USER_NOT_FOUND"}
        )

    # Get user stats
    stats = user_model.get_user_stats(current_user["user_id"])
    user["stats"] = stats

    return {"success": True, "data": user}


@router.put("/profile", response_model=ApiResponse)
async def update_profile(
    request: UpdateProfileRequest, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Update the current user's profile.

    Allows updating name, style profile, and preferences.
    Only provided fields are updated.
    """
    # Prepare update data
    style_profile = None
    if request.style_profile:
        style_profile = {
            "favoriteColors": request.style_profile.favorite_colors,
            "preferredStyles": request.style_profile.preferred_styles,
            "avoidColors": request.style_profile.avoid_colors,
            "bodyType": request.style_profile.body_type,
            "lifestyle": request.style_profile.lifestyle,
        }

    preferences = None
    if request.preferences:
        preferences = {
            "notifications": request.preferences.notifications,
            "darkMode": request.preferences.dark_mode,
            "language": request.preferences.language,
            "measurementUnit": request.preferences.measurement_unit.value,
        }

    # Update user
    updated_user = user_model.update_user(
        user_id=current_user["user_id"],
        name=request.name,
        style_profile=style_profile,
        preferences=preferences,
    )

    if not updated_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found", headers={"X-Error-Code": "USER_NOT_FOUND"}
        )

    # Get user stats
    stats = user_model.get_user_stats(current_user["user_id"])
    updated_user["stats"] = stats

    logger.info(f"Profile updated for user: {current_user['email']}")

    from services.voice.preparation import registry as voice_preparation_registry

    await voice_preparation_registry.invalidate(current_user["user_id"], reason="profile_write")

    return {"success": True, "data": updated_user}


@router.put("/style-profile", response_model=ApiResponse)
async def update_style_profile(
    request: UpdateStyleProfileRequest, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Update or create the user's style profile from the onboarding style quiz.

    The quiz answers are NORMALIZED into the canonical coaching taste vocabulary
    (`services/onboarding/quiz_taste`) and folded in via the non-destructive
    deep-merge (`upsert_taste_extraction`) — the SAME path Pinterest uses. This
    replaces the old wholesale `user_style_dna.style_preferences` replace, which
    wrote camelCase keys no reader knew AND clobbered accumulated Pinterest/
    coaching taste on any re-submit (eura-board #42->#43).
    """
    user_id = current_user["user_id"]

    # Normalize quiz answers -> coaching lanes (preferredStyles ->
    # aesthetic_references, favoriteColors -> gravitates_toward, avoidColors ->
    # avoids + dislikes_constraints.attributes). bodyType/lifestyle are not
    # plumbed (low-signal; coaching learns them into known_facts from talk).
    extraction = normalize_quiz_preferences(
        preferred_styles=request.preferred_styles,
        favorite_colors=request.favorite_colors,
        avoid_colors=request.avoid_colors,
    )
    if extraction:
        # source="onboarding_quiz" — the same base as speech (#67): picking an avoid off the
        # quiz IS an explicit statement, the user actively chose it. The session marker is a
        # FIXED string rather than a session id, so re-submitting the quiz can't manufacture
        # conviction — that's the same answer given twice, not the user insisting.
        db.upsert_taste_extraction(user_id, extraction, source=SOURCE_ONBOARDING_QUIZ, session=ONBOARDING_SESSION)

    # Seed a taste_identity from onboarding so a not-yet-coached user isn't
    # taste-blank at the look picker / brand gate / coaching anchor. Deterministic
    # (no LLM): Pinterest overall_style (if already synced) + the quiz's
    # preferredStyles -> a 0.50-confidence anchor that real coaching supersedes.
    existing_style = db.get_user_style_preferences(user_id) or {}
    overall_style = (existing_style.get("style_preferences") or {}).get("overall_style")
    seed = synthesize_onboarding_anchor(overall_style=overall_style, preferred_styles=request.preferred_styles)
    if seed:
        db.upsert_taste_identity(user_id, seed)

    # Bump even when the user chose zero aesthetics: completing the picker with
    # an intentionally empty selection is still a settled onboarding input.
    db.bump_mart_profile_version(user_id)

    from services.voice.preparation import registry as voice_preparation_registry

    await voice_preparation_registry.invalidate(user_id, reason="style_profile_write")

    # A restatement from a user who has already consumed Mart should not wait a
    # full day. Build one candidate after the profile transaction; foreground
    # still owns promotion, and the revision CAS still owns correctness.
    import utils.config as cfg

    get_daily_context = getattr(db, "get_mart_daily_context", None)
    if cfg.EURA_DAILY_MART_REFRESH_ENABLED and callable(get_daily_context):
        context = await asyncio.to_thread(get_daily_context, user_id)
        if (
            context
            and context.get("mart_last_mart_view_at") is not None
            and context.get("mart_candidate_state") is None
            and isinstance(context.get("mart_state"), dict)
            and context["mart_state"].get("feed")
            and user_id not in _PROFILE_MART_BUILDS
        ):
            task = asyncio.create_task(
                build_candidate_for_user(
                    user_id,
                    db=db,
                    target_day=current_eura_day(),
                    active_state=context["mart_state"],
                    baseline_revision=int(context.get("mart_input_revision") or 0),
                    eligibility_reason="profile_restatement",
                )
            )
            _PROFILE_MART_BUILDS[user_id] = task

            def _clear(_task: asyncio.Task) -> None:
                _PROFILE_MART_BUILDS.pop(user_id, None)

            task.add_done_callback(_clear)

    logger.info(f"Style profile updated for user: {current_user['email']}")

    # Echo the submitted profile back. The iOS client ignores this body (it
    # re-fetches via GET /user/profile), so shape stability is all that matters.
    style_profile = {
        "favoriteColors": request.favorite_colors,
        "preferredStyles": request.preferred_styles,
        "avoidColors": request.avoid_colors,
        "bodyType": request.body_type,
        "lifestyle": request.lifestyle,
    }
    return {"success": True, "data": style_profile}


@router.get("/style-summary", response_model=ApiResponse)
async def get_style_summary(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Get a comprehensive style summary combining all data sources.

    Aggregates data from:
    - Pinterest pins analyzed
    - Saved outfits
    - Closet items
    - Style and color preferences
    - Outfit feedback (likes/saves)

    Returns a natural language summary of the user's style profile.
    """
    user_id = current_user["user_id"]

    # Get user stats (outfits, items, favorites)
    stats = user_model.get_user_stats(user_id)

    # Get Pinterest data from user_style_dna
    from api.models import StyleDNAModel

    style_dna_model = StyleDNAModel()
    style_dna = style_dna_model.get_style_dna(user_id)

    logger.info(f"[StyleSummary] style_dna query result: {style_dna is not None}")
    if style_dna:
        logger.info(f"[StyleSummary] Source: {style_dna.get('source')}, Items: {style_dna.get('itemCount')}")

    # Use Pinterest data if source is pinterest or merged (closet + pinterest)
    pinterest_data = style_dna if (style_dna and style_dna.get("source") in ["pinterest", "merged"]) else None
    logger.info(f"[StyleSummary] pinterest_data after filter: {pinterest_data is not None}")

    # Get outfit feedback counts
    liked_outfits = 0
    try:
        with user_model.db.get_connection() as conn:
            cursor = conn.cursor()

            # Count liked outfits (table might not exist yet)
            cursor.execute(
                """
                SELECT COUNT(*) as count FROM outfit_feedback 
                WHERE user_id = %s AND action IN ('like', 'save')
            """,
                (user_id,),
            )
            feedback_result = cursor.fetchone()
            liked_outfits = feedback_result["count"] if feedback_result else 0
    except Exception as e:
        # Table doesn't exist yet or other error - just use 0
        logger.warning(f"[StyleSummary] Could not get outfit feedback: {e}")
        liked_outfits = 0

    # Extract style and color preferences
    style_preferences = []
    color_preferences = []

    if pinterest_data and pinterest_data.get("stylePreferences"):
        prefs = pinterest_data["stylePreferences"]
        if isinstance(prefs, dict):
            # Extract actual style keywords from Pinterest analysis
            style_keywords = prefs.get("style_keywords", [])
            overall_style = prefs.get("overall_style")

            # Combine overall style with keywords
            if overall_style:
                style_preferences.append(overall_style)
            if style_keywords:
                style_preferences.extend(style_keywords[:3])  # Top 3 keywords

            # Extract color palette
            color_palette = prefs.get("color_palette", [])
            if color_palette:
                color_preferences = color_palette[:3]  # Top 3 colors

    # Build response
    response_data = {
        "pinterestPins": pinterest_data["itemCount"] if pinterest_data else 0,
        "pinterestConfidence": pinterest_data["confidence"] if pinterest_data else 0.0,
        "savedOutfits": stats.get("totalOutfits", 0),
        "closetItems": stats.get("totalItems", 0),
        "likedOutfits": liked_outfits,
        "stylePreferences": style_preferences if style_preferences else [],
        "colorPreferences": color_preferences if color_preferences else [],
        "summary": _generate_summary(pinterest_data, stats, liked_outfits, style_preferences, color_preferences),
    }

    logger.info(
        f"[StyleSummary] Returning pinterestPins: {response_data['pinterestPins']}, summary length: {len(response_data['summary'])}"
    )

    return {"success": True, "data": response_data}


def _generate_summary(
    pinterest_data: dict | None,
    stats: dict,
    liked_outfits: int,
    style_preferences: list[str],
    color_preferences: list[str],
) -> str:
    """Generate natural language style summary from aggregated data."""

    has_pinterest = pinterest_data and pinterest_data.get("itemCount", 0) > 0
    has_outfits = stats.get("totalOutfits", 0) > 0
    has_items = stats.get("totalItems", 0) > 0
    has_feedback = liked_outfits > 0
    has_styles = len(style_preferences) > 0
    has_colors = len(color_preferences) > 0

    # No data yet
    if not (has_pinterest or has_outfits or has_items):
        return (
            "Start building your style profile by connecting Pinterest, adding items to your closet, or saving outfits!"
        )

    # Build summary focusing on style preferences only
    parts = []

    # Style preferences (the main focus)
    if has_styles or has_colors:
        style_part = "Your style"
        if has_styles:
            styles_str = " and ".join(style_preferences[:2])
            style_part += f" is {styles_str}"
        if has_colors:
            colors_str = " and ".join(color_preferences[:2])
            if has_styles:
                style_part += f" with a preference for {colors_str} colors"
            else:
                style_part += f" features {colors_str} colors"
        style_part += "."
        parts.append(style_part)

    # If we have style info, return it
    if parts:
        return "".join(parts)

    # Fallback: if we have data but no style extracted yet
    if has_pinterest:
        return "Mira is learning your style from your Pinterest pins. Check back soon for personalized insights!"

    return "Start building your style profile by connecting Pinterest, adding items to your closet, or saving outfits!"


@router.get("/onboarding-status", response_model=ApiResponse)
async def get_onboarding_status(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Get per-step onboarding completion status.

    Returns individual step completion + overall boolean.
    Used by the frontend to determine if the user should see the onboarding flow
    or be directed to the main app.
    """
    try:
        user_id = current_user["user_id"]
        onboarding_status = user_model.get_onboarding_status(user_id)

        return {"success": True, "data": onboarding_status, "message": "Onboarding status retrieved successfully"}

    except Exception as e:
        logger.error(f"Error getting onboarding status: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to retrieve onboarding status"
        )


@router.put("/onboarding-status", response_model=ApiResponse)
async def complete_onboarding(
    current_user: dict = Depends(get_current_user),
    body: CompleteOnboardingRequest | None = Body(default=None),
) -> dict[str, Any]:
    """
    Mark onboarding as complete. Idempotent.

    Called when the user finishes or skips through the onboarding flow.
    Sets onboarding_completed_at = NOW() if not already set. If the (optional) body carries a
    `gender`, persist it to the two backend gender reads (convergence Cluster A) — best-effort,
    so a gender-write hiccup never fails onboarding completion.
    """
    try:
        user_id = current_user["user_id"]
        # Readiness is written LAST. The Mart route will not start a first build
        # until this timestamp exists, so gender cannot race behind completion.
        if body is not None and body.gender:
            try:
                if not user_model.set_onboarding_gender(user_id, body.gender):
                    raise RuntimeError("gender write matched no user")
            except Exception as e:
                logger.error(f"set_onboarding_gender failed for {user_id[:8]}: {e}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to persist onboarding selections",
                    headers={"X-Error-Code": "ONBOARDING_SELECTIONS_FAILED"},
                )

        success = user_model.complete_onboarding(user_id)

        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
                headers={"X-Error-Code": "USER_NOT_FOUND"},
            )

        # FUNNEL: onboarding_complete. Recorded HERE as well as in the voice store,
        # because this is the door the shipping beats arc (useOnboardingBeats) comes
        # through — instrumenting only the voice arc would report near-zero completion
        # while most users were completing. Idempotent at the table (composite PK +
        # ON CONFLICT DO NOTHING), so two doors setting it is one row either way.
        try:
            import asyncio

            from services.observability import session_activity
            from services.storage.closet_db import ClosetDatabase

            await asyncio.to_thread(session_activity.record_milestone, ClosetDatabase(), user_id, "onboarding_complete")
        except Exception:
            logger.debug("[MILESTONE] onboarding_complete not recorded (non-fatal)", exc_info=True)

        # Return updated status
        updated_status = user_model.get_onboarding_status(user_id)

        return {"success": True, "data": updated_status, "message": "Onboarding marked as complete"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error completing onboarding: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to complete onboarding")


@router.delete("/account", response_model=ApiResponse)
async def delete_account(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Delete the current user's account.

    Permanently removes the user and all associated data including
    closet items, outfits, and conversation history.
    """
    user_id = current_user["user_id"]

    # S3 first, then the cascade. The closet_items rows carry the only record of
    # which objects exist; once the users cascade runs, the crops are orphaned in
    # the bucket with nothing pointing at them (audit F6).
    #
    # A failure here does NOT block the deletion. 5.1.1(v) requires account
    # deletion to work, so a wedged bucket must not trap the user in the account
    # — but it must not pass silently either, or the orphans are unrecoverable.
    # Loud log, then proceed: the prefix is in the log line, so a human can
    # finish the sweep by hand.
    # Apple first, for the same reason S3 goes before the cascade: the refresh
    # token lives on the users row, so once it is gone there is nothing left to
    # revoke with (audit F5).
    #
    # Apple has required since June 2022 that an app offering account deletion
    # and using Sign in with Apple call the REST revoke endpoint; reviewers have
    # rejected under 5.1.1(v) for exactly this. Without it the user's Apple ID
    # keeps Eura listed under Settings > Apple ID after the account is gone.
    #
    # Same failure posture as the S3 sweep: log and proceed. Deletion has to work.
    try:
        apple_refresh_token = user_model.get_apple_refresh_token(user_id)
        if apple_refresh_token:
            apple_signin.revoke_refresh_token(apple_refresh_token)
            logger.info(f"Revoked Apple Sign-In token for user {user_id}")
    except Exception as e:
        logger.error(
            f"APPLE REVOKE FAILED for user {user_id}: {e}. Proceeding with account deletion — "
            f"Eura will remain listed under the user's Apple ID until they remove it by hand."
        )

    # H4 (audit): log any Hume chat_ids we recorded for this user before the
    # cascade drops the tracking column. Hume account data retention is OFF today
    # (verified 2026-09-03) so nothing is stored on their side and this list is
    # diagnostic; the log line is the fail-safe if retention is ever flipped on.
    # There is no per-chat REST DELETE at Hume — see services/hume/chat_purge.py.
    try:
        from services.hume.chat_purge import purge_at_deletion as _hume_purge

        _hume_summary = _hume_purge(db, user_id)
        logger.info(
            f"Hume chat trail for user {user_id}: tracked={_hume_summary['tracked']} "
            f"action={_hume_summary['action']} reason={_hume_summary['reason']}"
        )
    except Exception as e:
        logger.error(
            f"HUME CHAT TRAIL log FAILED for user {user_id}: {e}. Proceeding with account "
            f"deletion — Hume account retention is OFF so this is diagnostic only."
        )

    try:
        removed = s3_storage.delete_user_objects(user_id)
        logger.info(f"Deleted {removed} S3 object(s) for user {user_id}")
    except Exception as e:
        logger.error(
            f"S3 CLEANUP FAILED for user {user_id} "
            f"(prefixes {s3_storage.user_prefix(user_id)} and {s3_storage.reverse_search_prefix(user_id)}): {e}. "
            f"Proceeding with account deletion — these objects are now orphaned and need a manual sweep."
        )

    deleted = user_model.delete_user(user_id)

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found", headers={"X-Error-Code": "USER_NOT_FOUND"}
        )

    logger.info(f"Account deleted: {current_user['email']}")

    return {"success": True, "message": "Account deleted successfully"}
