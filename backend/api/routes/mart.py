"""
Mira Mart routes — the shopping surface.

The live feed (GET /mart/feed) runs entirely through the shared harness engine via
the Mart factory (services/mart/mart_factory + app_feed). This module also hosts
bookmarks, favorite brands, analytics events, and the image proxy. The retired inline
starter/gap search builders have been removed.
"""

import asyncio
import hashlib
import logging
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import requests as http_requests
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, Field

# Add backend to path
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))

from api.auth import get_current_user, rate_limiter

# Bound as a MODULE (not `from … import build_mart_for_user`) so the name resolves at call
# time — keeps the factory patchable in tests and avoids a stale binding.
from services.mart import mart_factory

# `_product_id_of` is imported, NOT reimplemented: it is the function that MINTED the id the client
# is holding (including the `syn_` hash for rows SerpAPI gave no id), so recomputing it over the
# stored drop is the only mapping guaranteed to agree with what was served. Read-only use.
from services.mart.app_feed import _product_id_of, build_app_feed_response
from services.mart.daily_refresh import build_candidate_for_user, current_eura_day
from services.mart.harness.mart import SIGNALS as MART_SIGNALS
from services.mart.persistence import ledger_for_storage
from services.mart.product_gallery import discover_product_images
from services.mart.image_fit import classify_image_fit
from services.storage.closet_db import ClosetDatabase, MartStateMutation

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/mart", tags=["Mart"])

# Initialize services
db = ClosetDatabase()

# Image proxy cache directory
IMAGE_CACHE_DIR = Path(__file__).parent.parent.parent / "data" / "mart_image_cache"
IMAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
IMAGE_CACHE_TTL = 7 * 24 * 3600  # 7 days


# ---------------------------------------------------------------------------
# Route handlers
# ---------------------------------------------------------------------------


# In-flight first builds, keyed by user_id. A drop build takes ~50s (need-gen LLM + a
# concurrent SerpAPI sweep + judge), so it runs OFF the request path (below). This guard makes
# a build idempotent per user: repeated opens / double-taps while one is running do NOT kick
# off a second build (which would double the SerpAPI+LLM spend and race the mart_state write).
# In-memory + single-process, exactly like the auth rate limiter — Railway runs one worker. A
# restart mid-build just means the next open starts a fresh one (the drop is only persisted on
# success), so the guard failing open is safe.
_BUILDS_IN_FLIGHT: dict[str, asyncio.Task] = {}
# A failed background build must not turn the client's four-second poll into an
# unbounded SerpAPI/LLM retry loop. Keep a process-local failure latch until the
# user explicitly retries. Like the in-flight guard, a Railway restart clears it;
# that is safe because a restart is itself a fresh opportunity to build.
_BUILD_FAILURES: set[str] = set()

_DROP_META_KEY = "_eura_drop_meta"


def _drop_stale_gender(user_id: str, state: dict[str, Any] | None) -> dict[str, Any] | None:
    """Discard a stored drop that was built for the WRONG GENDER, keeping the ledger.

    THE OBSERVED BUG (2026-08-24): four womenswear accounts were served a men's feed —
    men's Clarks Wallabees, a BAPE "MENS" superstar, an all-menswear Old-Money look — while the
    same accounts' in-chat "shop me X" correctly returned womenswear.

    WHY. The drop is a STABLE DROP: built once, persisted to `users.mart_state`, and served
    verbatim forever after (`get_feed`'s docstring — it deliberately never rebuilds per open).
    But onboarding flips `hasCompletedOnboarding` at `OnboardingScreen.enterBeats()`, BEFORE
    Beats 2-5 run, and `RootNavigator` fires `prefetchFeed()` off exactly that flag. Gender is
    collected in Beat 3. So the sequence is: prefetch -> GET /mart/feed -> background build with
    `gender_preference` still NULL -> men-first default -> ~50s later the drop is persisted, and
    only THEN does Beat 3 write "womenswear". The men's drop then outlives the pick permanently.

    The frontend ordering is fixed too (prefetch now waits for the beats), but ordering alone is
    not the fix: gender can also change AFTER a drop exists — a conversational correction, a
    re-onboard, a support edit — and every one of those leaves the same stale drop behind. This
    is the invariant, checked where the drop is served: THE DROP'S GENDER MUST BE THE USER'S.

    Drops the FEED only. `state` also carries the ledger (saved items, toward/away, budget
    ceilings, the no-repeat window) — all of it gender-neutral and all of it earned by the user,
    so it survives and the rebuild inherits it. Returning a state with no `feed` is what routes
    the caller into the ordinary background-build path.

    Fails OPEN: any error resolving the current gender leaves the stored drop untouched. A feed
    that is stale is a smaller failure than a feed that will not load."""
    if not (isinstance(state, dict) and isinstance(state.get("feed"), dict)):
        return state
    built_for = str((state["feed"].get("profile") or {}).get("gender") or "").strip().lower()
    if built_for not in ("men", "women"):
        return state  # no recorded gender -> nothing to disagree with
    try:
        from services.closet.profile import _resolve_clothing_gender

        current = _resolve_clothing_gender(db.get_user(user_id) or {}) or "men"
    except Exception:  # never fail a feed open on this check
        logger.warning(f"[Mart] gender staleness check failed for user={user_id[:8]}", exc_info=True)
        return state
    if current == built_for:
        return state
    logger.warning(
        f"[Mart] stored drop was built for gender={built_for} but user={user_id[:8]} is "
        f"{current} - discarding the drop, keeping the ledger, rebuilding"
    )
    fresh = {k: v for k, v in state.items() if k != "feed"}
    return fresh


# A first build takes ~a minute, and the user's first coaching turns land during it: taste
# extraction, distillation and profile writes all move `mart_input_revision`. The install is
# compare-and-set against the revision the build started from, so without a recovery path a
# finished drop was silently thrown away, the in-flight guard cleared, and the next poll
# started the whole build again — the client's "building your Mart" loader ran out while
# the server kept restarting. Bounded: after this many builds the failure latches instead.
_FIRST_BUILD_MAX_BUILDS = 3
# Revision-only moves (the ledger is untouched) re-attempt the install without rebuilding.
_FIRST_BUILD_MAX_INSTALLS = 3


def _ledger_only(state: dict[str, Any] | None) -> dict[str, Any]:
    """The learned, user-earned part of a stored mart_state — everything but the drop."""
    return {k: v for k, v in (state or {}).items() if k not in ("feed", _DROP_META_KEY)}


async def _build_drop_in_background(
    user_id: str,
    state: dict[str, Any] | None,
    profile_version: int,
    baseline_revision: int = 0,
    baseline_drop_id: str | None = None,
) -> None:
    """Build the user's first drop and persist it. Never raises into the event loop."""
    from services.mart.harness.feed_blend import EMPTY_NEED_RETRY_ENABLED

    # A user is on the loader for this build, and first drops already come back full (7 of the 10
    # first drops in Sep 2026 shipped 8/8). The end-of-build re-run of empty needs adds 15-75s when it
    # fires; it stays on for the daily cron, where nobody waits. This task has its own context, so the
    # switch cannot leak into other requests.
    EMPTY_NEED_RETRY_ENABLED.set(False)
    started_at = time.monotonic()
    try:
        for build_number in range(1, _FIRST_BUILD_MAX_BUILDS + 1):
            mart = await asyncio.to_thread(mart_factory.build_mart_for_user, user_id, db=db, state=state)
            await mart.ensure_feed()
            ledger = ledger_for_storage(mart)
            drop_id = str(uuid.uuid4())
            drop_date = current_eura_day()
            ledger[_DROP_META_KEY] = {
                "profile_version": profile_version,
                "drop_id": drop_id,
                "drop_date": drop_date.isoformat(),
                "baseline_input_revision": baseline_revision,
            }
            save_guarded = getattr(db, "save_initial_mart_state_if_current", None)
            if not callable(save_guarded):  # legacy test fakes during the additive migration
                await asyncio.to_thread(db.save_mart_state, user_id, ledger)
                _BUILD_FAILURES.discard(user_id)
                return

            guard_revision = baseline_revision
            rebuild = False
            for _ in range(_FIRST_BUILD_MAX_INSTALLS):
                wrote = await asyncio.to_thread(
                    save_guarded,
                    user_id,
                    guard_revision,
                    ledger,
                    drop_id,
                    drop_date,
                    built_from_revision=baseline_revision,
                )
                if wrote:
                    _BUILD_FAILURES.discard(user_id)
                    logger.info(
                        f"[Mart] Drop built + persisted for user={user_id[:8]} "
                        f"profile_version={profile_version} builds={build_number} "
                        f"duration_ms={int((time.monotonic() - started_at) * 1000)}"
                    )
                    return

                # Input moved while building. Decide from what actually changed.
                context = await asyncio.to_thread(db.get_mart_build_context, user_id)
                current_state = await asyncio.to_thread(db.get_mart_state, user_id)
                if context.get("active_drop_id") and context.get("active_drop_id") != baseline_drop_id:
                    logger.info("[Mart] First drop superseded by another install for user=%s", user_id[:8])
                    _BUILD_FAILURES.discard(user_id)
                    return
                current_version = int(context.get("profile_version") or 0)
                if current_version != profile_version or _ledger_only(current_state) != _ledger_only(state):
                    # The profile or the stored ledger changed: this drop really is stale.
                    state = {k: v for k, v in current_state.items() if k != "feed"} if current_state else None
                    profile_version = current_version
                    baseline_revision = int(context.get("input_revision") or 0)
                    rebuild = True
                    break
                # Only the revision counter moved (e.g. taste extraction on a coaching turn).
                # The drop is still valid for the profile + ledger it was built from: install
                # it against the new revision, recording the revision it was built from so
                # the daily refresh still picks up the newer input.
                logger.info(
                    "[Mart] First drop install retried: input revision %s -> %s for user=%s",
                    guard_revision,
                    context.get("input_revision"),
                    user_id[:8],
                )
                guard_revision = int(context.get("input_revision") or 0)
            if not rebuild:
                baseline_revision = guard_revision
            logger.warning(
                "[Mart] First drop discarded (build %s/%s): input moved for user=%s",
                build_number,
                _FIRST_BUILD_MAX_BUILDS,
                user_id[:8],
            )
        raise RuntimeError(f"first drop input kept moving across {_FIRST_BUILD_MAX_BUILDS} builds")
    except Exception as e:
        # Leave mart_state untouched and latch the failure. Ordinary client polls
        # will stop; only an explicit retry may start another expensive build.
        _BUILD_FAILURES.add(user_id)
        logger.error(f"[Mart] Background drop build failed for user={user_id[:8]}: {e}", exc_info=True)
    finally:
        _BUILDS_IN_FLIGHT.pop(user_id, None)


@router.get("/feed")
async def get_feed(
    retry: bool = False,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """The Mart feed — the harness engine's proactive drop for the real user (Slice 1a).

    This is now ONE window into the shared engine (services/mart/harness/) via the shared Mart
    factory — the same engine the mart_mcp tools drive — replacing the retired inline
    gap/starter search builders. Taste-first: works with ZERO closet signal (closet is optional
    enrichment, never a gate).

    Cadence = a STABLE DROP (CD #207 P0-B): build ONCE, persist it in users.mart_state, and
    serve the stored drop instantly on every open after. It never rebuilds per open (CD #294:
    that burns cost and advances the no-repeat window before the user acts).

    The first build runs in the BACKGROUND (plan §4.1a): it measures ~50s — well past the iOS
    client's 60s timeout budget — so blocking the open on it would fail every new user's first
    visit. Instead the first open returns immediately with `building: true` and an empty drop;
    the client shows a loading state and re-fetches until the drop lands. A failed build is
    latched so those automatic polls cannot start repeated paid builds; `retry=true` is the
    explicit user retry. Explicit regen / feedback = Slice 2. Retired pagination query params
    are ignored (one drop, no pages).
    """
    user_id = current_user["user_id"]
    try:
        # Load the persisted drop (Option A, users.mart_state). Absent/feedless -> needs a build.
        state = await asyncio.to_thread(db.get_mart_state, user_id)
        get_context = getattr(db, "get_mart_build_context", None)
        context = (
            await asyncio.to_thread(get_context, user_id)
            if callable(get_context)
            else {"ready": True, "profile_version": 0}
        )
        profile_version = int(context.get("profile_version") or 0)
        baseline_revision = int(context.get("input_revision") or 0)
        state = await asyncio.to_thread(_drop_stale_gender, user_id, state)
        has_drop = isinstance(state, dict) and bool(state.get("feed"))
        stored_version = ((state or {}).get(_DROP_META_KEY) or {}).get("profile_version")
        stale_drop = has_drop and (
            (stored_version is None and profile_version > 0)
            or (stored_version is not None and int(stored_version) != profile_version)
        )
        import utils.config as _cfg

        if stale_drop and not _cfg.EURA_DAILY_MART_REFRESH_ENABLED:
            # Preserve learned feedback/window state, but remove the feed so the
            # engine cannot hydrate and return the stale drop unchanged. This is
            # legacy flag-off behavior; daily mode keeps the active feed available
            # while the requested candidate builds through the shared path.
            state = dict(state or {})
            state.pop("feed", None)
            has_drop = False
        closet_size = await asyncio.to_thread(db.count_active_items, user_id)

        if has_drop:
            _BUILD_FAILURES.discard(user_id)
            # Serve the STORED drop. Hydrating + ensure_feed() returns it as-is (no rebuild),
            # and we deliberately do not re-persist (no redundant write, window doesn't advance).
            mart = await asyncio.to_thread(mart_factory.build_mart_for_user, user_id, db=db, state=state)
            await mart.ensure_feed()
            logger.info(f"[Mart] Feed request - user={user_id[:8]}, stored_drop=True")
            # `reactions` rides the stored drop only — the building / failed branches have no Mart
            # and therefore no reaction state to report. It is what lets the client's card lock
            # survive a restart; without it every card re-opens for a second, double-counting tap.
            data = build_app_feed_response(mart.feed, closet_size=closet_size, reactions=mart.reactions())
            meta = (state or {}).get(_DROP_META_KEY) or {}
            data["drop_id"] = context.get("active_drop_id") or meta.get("drop_id")
            data["drop_date"] = context.get("active_drop_date") or meta.get("drop_date")
            return {
                "success": True,
                "data": data,
            }

        # A prior background build failed. Do not let an automatic four-second poll start the
        # whole build again. An explicit UI retry clears the latch and permits exactly one new
        # attempt; the in-flight guard below still deduplicates concurrent taps.
        if retry:
            # UNPACK. `is_rate_limited` returns (is_limited, remaining, reset) and a
            # populated tuple is always truthy, so testing the call directly refused
            # EVERY retry — the human-override door this limiter guards could never
            # be opened, leaving the failure latch permanently stuck.
            is_limited, _, _ = rate_limiter.is_rate_limited(f"mart_retry:{user_id}", 3, 60)
            if is_limited:
                return {
                    "success": True,
                    "data": build_app_feed_response(
                        None,
                        closet_size=closet_size,
                        build_failed=True,
                        message="Too many retries — please wait a moment.",
                    ),
                }
            _BUILD_FAILURES.discard(user_id)
        elif user_id in _BUILD_FAILURES:
            logger.info(f"[Mart] Feed request - user={user_id[:8]}, stored_drop=False, build_failed=True")
            return {
                "success": True,
                "data": build_app_feed_response(
                    None,
                    closet_size=closet_size,
                    build_failed=True,
                    message="Eura couldn't build your drop. Tap Retry to try again.",
                ),
            }

        # Auth/navigation may reach this route while onboarding clips are still
        # running. Poll honestly, but do not latch a generic drop before the
        # server-authoritative completion write lands.
        if not context.get("ready"):
            logger.info(f"[Mart] Feed request - user={user_id[:8]}, awaiting_profile=True")
            return {
                "success": True,
                "data": build_app_feed_response(
                    None,
                    closet_size=closet_size,
                    building=True,
                    message="Eura is finishing your style profile…",
                ),
            }

        # No drop yet: kick off ONE background build and tell the client we're building.
        if user_id not in _BUILDS_IN_FLIGHT:
            task = asyncio.create_task(
                _build_drop_in_background(
                    user_id,
                    state,
                    profile_version,
                    baseline_revision,
                    context.get("active_drop_id"),
                )
            )
            _BUILDS_IN_FLIGHT[user_id] = task  # hold a ref so the task isn't GC'd mid-flight
        building = True
        logger.info(f"[Mart] Feed request - user={user_id[:8]}, stored_drop=False, building=True")
        return {
            "success": True,
            "data": build_app_feed_response(None, closet_size=closet_size, building=building),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Mart] Feed failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to load mart feed",
            headers={"X-Error-Code": "MART_FEED_FAILED"},
        )


# ---------------------------------------------------------------------------
# Signal intake (Slice 2) — the shaping loop's production entry point
# ---------------------------------------------------------------------------

# The Mart's four signals have been built and validated for five rounds behind `apply_signal`,
# reachable only from the harness MCP. Until this route, a user could see a drop and not shape it:
# no tap persisted, and the feed on day one was the feed on day thirty.
#
# Three decisions are load-bearing enough to state here rather than in the handler:
#
# 1. THE CLIENT SENDS `product_id`, NEVER THE TITLE. `_resolve_card`'s identity path matches on the
#    RAW `(title, source)` of the stored entry, and since R6 C4 the app renders a CLEANED title —
#    so forwarding the displayed string would fail the identity match, return immediately as
#    ("term", …, None), and no-op EVERY gesture while looking healthy. `app_feed` predicted this in
#    a comment addressed to this slice. Resolving the id server-side against the stored drop
#    bypasses the string matcher entirely: no ambiguity class, no C4 collision, no engine change.
# 2. A GESTURE COSTS NOTHING. `apply_signal` opens with `ensure_feed`, which returns a hydrated
#    stored drop as-is. No SerpAPI, no LLM. That is what lets it run inside a row lock at all — and
#    it is why the no-stored-drop case returns early instead of hydrating (a Mart with no feed
#    would REBUILD inside the lock, ~50s, holding every other writer for that user behind it).
# 3. SIGNALS ACCUMULATE, THEY DO NOT REGEN (CD #207 P0-B). `regen_now` is left at its default
#    False, so state lands immediately and the rebuild waits for the drop. The engine's own default
#    governs; this route asserts nothing about cadence.
# `undo` (board id 5(c)/20) reverses whichever explicit reaction the item currently carries —
# the client sends the same `product_id` and does not say which, because the ledger already
# knows and the client's view of it can be stale.
# ONE DEFINITION, IMPORTED (A4, 2026-08-21). This was a second hand-maintained copy of
# the engine's tuple, and two literals that must agree but are only related by comment
# is exactly how a vocabulary drifts. The engine owns it; the route validates against it.
SIGNAL_KINDS = MART_SIGNALS

# `history` grows one entry per turn and is serialized into the ledger — in the harness it lives in
# a process dict and dies with it, but here it is one JSONB column that only ever grows. Capped at
# the PERSISTENCE BOUNDARY rather than inside `snapshot()`, deliberately: the engine is validated
# and the harness reads the full history for its reports. 50 turns is far past what any reply or
# delta reads back.
_HISTORY_CAP = 50


class MartSignalRequest(BaseModel):
    """A gesture on one card, or on one look.

    Exactly one of `product_id` / `look_id`. `product_id` is the id the feed served for that card
    (`MartProduct.product_id`) — the same value the app already sends to /tracking/mart/events.
    """

    signal: str
    product_id: str | None = None
    look_id: str | None = None


# `app_feed.serialize_look` gives a LOOK a `product_id` too — `look:<look_id>` — and it sits in the
# same response, on the same field name, as every card's id. So a client that sends "the product_id
# of the thing that was tapped" will hand us one of these sooner or later. Without this, that lands
# in `_find_feed_entry`, which skips look entries by design, and the gesture is honestly-but-
# silently lost. Route it to the look ref instead: same value the client would have sent as
# `look_id`, one prefix removed.
_LOOK_ID_PREFIX = "look:"


def _find_feed_entry(state: dict[str, Any] | None, product_id: str) -> dict[str, Any] | None:
    """The RAW stored blend entry whose serialized id is `product_id`.

    Raw, because that is what `_resolve_card`'s identity short-circuit compares against. Looks are
    skipped here — a look is addressed by `look_id` and reacts as a UNIT (CD #200), so matching one
    by a member piece's id would credit the whole look for a gesture aimed at one garment.
    """
    feed = ((state or {}).get("feed") or {}).get("feed") or []
    for entry in feed:
        if entry.get("type") != "look" and _product_id_of(entry) == product_id:
            return entry
    return None


def _find_gallery_entry(state: dict[str, Any] | None, product_id: str) -> dict[str, Any] | None:
    """Find either a standalone card or an individual product inside a look."""
    feed = ((state or {}).get("feed") or {}).get("feed") or []
    for entry in feed:
        candidates = entry.get("items") or [] if entry.get("type") == "look" else [entry]
        for candidate in candidates:
            if _product_id_of(candidate) == product_id:
                return candidate
    return None


@router.get("/product-gallery")
async def get_product_gallery(
    product_id: str = Query(..., min_length=1),
    current_user: dict = Depends(get_current_user),
) -> dict[str, list[str]]:
    """Lazily expand a card thumbnail into retailer-provided alternate images."""
    state = await asyncio.to_thread(db.get_mart_state, current_user["user_id"])
    entry = _find_gallery_entry(state, product_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Product not found in active Mart")

    existing = [entry.get("image_url"), *(entry.get("image_urls") or [])]
    images: list[str] = []
    for url in existing:
        if isinstance(url, str) and url and url not in images:
            images.append(url)
    product_url = str(entry.get("retailer_url") or entry.get("product_url") or entry.get("url") or "")
    if product_url:
        discovered = await asyncio.to_thread(discover_product_images, product_url, _is_safe_url)
        for url in discovered:
            if url not in images:
                images.append(url)
    return {"image_urls": images}


def _signal_response(turn: dict[str, Any] | None) -> dict[str, Any]:
    """The turn dict -> the app's contract (C-1/C-2 on the board).

    `reply` travels because the engine always produces one, INCLUDING for the honest failures
    ("I couldn't find that card"). Those are harness/debug strings by their own comments, not
    coaching voice — the client is expected to run on local optimistic state and ignore them until
    they get a voice pass.
    """
    if not turn:
        # The mutation never produced a turn — the stored drop went away between the cheap read and
        # the lock. Rare, and `unresolved` is the client's ONLY signal that a tap did not land, so
        # it must not answer False over an empty reply.
        turn = {"reply": "No drop to react to yet.", "unresolved": True}
    unresolved = bool(turn.get("unresolved"))
    return {
        "reply": turn.get("reply") or "",
        "unresolved": unresolved,
        "ambiguous": bool(turn.get("ambiguous")),
        # An undo is never a save, whichever reaction it reversed — the client drives its heart
        # icon off this, and an undo that answered `saved: true` would restore the very state the
        # user just asked to remove.
        "saved": turn.get("kind") == "positive" and not unresolved,
        # Present-only: which reaction was reversed, so the client can clear the right control.
        **({"undid": turn["undid"]} if turn.get("undid") else {}),
        "turn": turn.get("turn", 0),
    }


@router.post("/signal")
async def post_signal(
    body: MartSignalRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Record a gesture on a card or a look against the user's taste ledger (Slice 2).

    Dark by default behind `EURA_MART_SURFACE_ENABLED` — the pre-placed gate this flag was written
    for. The four existing mart routes are untouched.
    """
    import utils.config as _cfg  # call-time read, so the gate can flip without a restart

    if not _cfg.EURA_MART_SURFACE_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
            headers={"X-Error-Code": "MART_SIGNALS_DISABLED"},
        )

    signal = (body.signal or "").strip().lower()
    if signal not in SIGNAL_KINDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"signal must be one of {list(SIGNAL_KINDS)}",
            headers={"X-Error-Code": "MART_SIGNAL_INVALID"},
        )
    product_id = (body.product_id or "").strip()
    look_id = (body.look_id or "").strip()
    # BEFORE the rewrite below, not after: the rewrite moves a value from one field to the other,
    # so checking afterwards would let `{product_id: "look:a", look_id: "b"}` through by silently
    # discarding "b" — a caller contradicting itself, answered 200.
    if bool(product_id) == bool(look_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="exactly one of product_id / look_id is required",
            headers={"X-Error-Code": "MART_SIGNAL_INVALID"},
        )
    if product_id.startswith(_LOOK_ID_PREFIX):  # a look's own serialized id — see the constant
        product_id, look_id = "", product_id[len(_LOOK_ID_PREFIX) :]
        if not look_id:  # a bare "look:" identifies nothing
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="exactly one of product_id / look_id is required",
                headers={"X-Error-Code": "MART_SIGNAL_INVALID"},
            )

    user_id = current_user["user_id"]
    try:
        # The profile projection happens HERE, outside the lock, because it reads the DB and
        # `apply_mart_state`'s contract forbids a second connection while the row is held.
        state = await asyncio.to_thread(db.get_mart_state, user_id)
        if not (isinstance(state, dict) and state.get("feed")):
            # Nothing to react to yet (first open, build still in flight). A benign race, not an
            # error: answer honestly and write nothing rather than 4xx-ing a tap.
            return {
                "success": True,
                "data": {
                    "reply": "No drop to react to yet.",
                    "unresolved": True,
                    "ambiguous": False,
                    "saved": False,
                    "turn": 0,
                },
                "error": None,
            }
        profile = (await asyncio.to_thread(mart_factory.build_mart_for_user, user_id, db=db, state=state)).profile

        captured: dict[str, Any] = {}

        def _mutate(locked: dict[str, Any] | None) -> dict[str, Any] | None:
            """Runs INSIDE the transaction, on the freshly-locked blob. CPU only — no DB.

            The state read above is used for the CHEAP checks; this one is the read that counts,
            because a tap that landed between them must not be overwritten.
            """
            if not (isinstance(locked, dict) and locked.get("feed")):
                return None
            ref: Any
            if product_id:
                entry = _find_feed_entry(locked, product_id)
                if entry is None:
                    # The id is not in the drop the user is looking at (a stale client, an old
                    # drop). The engine would record nothing for an unresolvable ref anyway, so
                    # skip the write and say so — same answer, no lock time, no turn burned.
                    captured["turn"] = {"reply": "I couldn't find that card.", "unresolved": True, "turn": 0}
                    return None
                ref = entry  # the RAW entry — identity, not the rendered title
            else:
                ref = {"look_id": look_id}

            mart = mart_factory.build_mart(profile, state=locked)
            turn = asyncio.run(mart.apply_signal(signal, ref))
            captured["turn"] = turn
            # A RESOLVED REF THAT CHANGED NOTHING MUST NOT WRITE EITHER. The early return above
            # already covers a ref that matched no card; `undo` is the first kind that can match a
            # card and still legitimately do nothing — undoing a reaction the user never made. The
            # engine says so with `unresolved`, and every path that sets it writes no state, so
            # persisting here would burn a turn and append a history entry over an unchanged
            # ledger. Same reasoning as the miss above: same answer, no turn burned.
            if turn.get("unresolved"):
                return None
            return MartStateMutation(ledger_for_storage(mart), affects_next_drop=True)

        wrote = await asyncio.to_thread(db.apply_mart_state, user_id, _mutate)
        logger.info(
            f"[Mart] Signal - user={user_id[:8]}, signal={signal}, "
            f"ref={_LOOK_ID_PREFIX + look_id if look_id else product_id}, persisted={wrote}"
        )
        return {"success": True, "data": _signal_response(captured.get("turn")), "error": None}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Mart] Signal failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to record signal",
            headers={"X-Error-Code": "MART_SIGNAL_FAILED"},
        )


# ---------------------------------------------------------------------------
# Typed feedback + the explicit drop (Slice 2, PR-2)
# ---------------------------------------------------------------------------

# These two differ from a gesture in the one way that matters to a request handler: they are NOT
# free. Typed feedback classifies through an LLM; a drop is a full rebuild (need-gen + a SerpAPI
# sweep + judge, ~50s). `apply_mart_state` holds a row lock across its callback, so neither may
# simply be dropped into it, and each solves that differently:
#
#   FEEDBACK — CLASSIFY OUTSIDE, APPLY INSIDE. The LLM call is made first, through the engine's own
#   `classify_feedback`, with a completer that CAPTURES the raw response. The locked mutation then
#   constructs the Mart with a completer that REPLAYS that captured text, so `apply_feedback` runs
#   for real — same parse, same ledger writes — with no network inside the transaction. One LLM
#   call total, and the nudge applies to the blob the lock read rather than to a stale copy.
#
#   DROP — REBUILD OUTSIDE, GUARD INSIDE. A 50s rebuild cannot be held under a lock at all, so it
#   runs in a background task exactly like the first build, and the write is guarded by the ledger's
#   own `turn` counter: if a gesture landed while the rebuild was in flight, the fresh drop is
#   DISCARDED rather than written over it. That trade is deliberate — a discarded rebuild costs a
#   SerpAPI sweep and one more tap on the button; a silently overwritten gesture violates "no signal
#   at any magnitude is irreversible", and the user cannot even see that it happened.
_DROPS_IN_FLIGHT: dict[str, asyncio.Task] = {}


class MartFeedbackRequest(BaseModel):
    """Typed feedback — the only text input the mart takes ("less streetwear, more old-money")."""

    message: str


@router.post("/feedback")
async def post_feedback(
    body: MartFeedbackRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Apply a typed taste nudge to the ledger. Same gate, same lock, no regen on the request.

    `regen_now` is left FALSE deliberately, against the engine's own default of True: the engine
    default was written for the harness, where a regen is a local call and the operator is waiting
    for the delta. Here it would put a ~50s rebuild on a request. The nudge lands immediately and
    the feed dirties; the rebuild is POST /mart/drop.

    NOT GUARDED AGAINST DUPLICATES, and that is a known gap rather than an oversight: the engine's
    duplicate window is `_last_feedback`, which is session-local and explicitly never persisted, so
    in prod — where a Mart is rebuilt per request — it can never fire. A double-submitted nudge
    lands twice, which board id 23 item 3 records as a doubled magnitude, not a harmless repeat.
    The client-side submit guard is the current answer (CD's ruling); persisting the last message
    with the ledger would touch the snapshot contract and is a follow-on, not a blocker.
    """
    import utils.config as _cfg

    if not _cfg.EURA_MART_SURFACE_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
            headers={"X-Error-Code": "MART_SIGNALS_DISABLED"},
        )

    message = (body.message or "").strip()
    if not message:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="message is required",
            headers={"X-Error-Code": "MART_FEEDBACK_INVALID"},
        )

    user_id = current_user["user_id"]
    try:
        state = await asyncio.to_thread(db.get_mart_state, user_id)
        if not (isinstance(state, dict) and state.get("feed")):
            return {
                "success": True,
                "data": {
                    "reply": "No drop to shape yet.",
                    "unresolved": True,
                    "accepted": False,
                    "turn": 0,
                    "dirty": False,
                },
                "error": None,
            }

        probe = await asyncio.to_thread(mart_factory.build_mart_for_user, user_id, db=db, state=state)

        # --- the LLM half, outside the lock ---------------------------------
        from services.mart.harness.mart import (
            _default_completer,
            acknowledge,
            classify_feedback,
            feedback_is_unactionable,
        )

        captured_raw: dict[str, str] = {}

        async def _capture(prompt: str) -> str:
            out = await _default_completer(prompt)
            captured_raw["raw"] = out
            return out

        parsed = await classify_feedback(message, feed=probe.feed, completer=_capture)
        if "raw" not in captured_raw:
            # The model was unreachable. `classify_feedback` would degrade to an empty Feedback (a
            # no-op turn), but recording a turn that changed nothing reads to the user like their
            # nudge was heard. Say it wasn't, and write nothing.
            logger.warning(f"[Mart] Feedback classify failed for user={user_id[:8]} — nothing recorded")
            return {
                "success": True,
                "data": {
                    "reply": "I couldn't read that just now — try again?",
                    "unresolved": True,
                    "accepted": False,
                    "turn": 0,
                    "dirty": False,
                },
                "error": None,
            }

        # A recorded turn is not necessarily an accepted direction. Dead-end text still gets an
        # honest conversational reply and a history row, while generic positive/negative sentiment
        # intentionally reshapes the next drop. Expose that distinction directly so clients never
        # have to infer acceptance from `dirty` or from Eura's prose.
        accepted = not feedback_is_unactionable(parsed) or bool(parsed.sentiment)

        async def _replay(prompt: str) -> str:
            return captured_raw["raw"]

        # Board id 20 — the acknowledgment, and it is made HERE for a structural reason rather
        # than a stylistic one: `_mutate` below runs inside `apply_mart_state`'s row lock, whose
        # contract forbids I/O, so a second model call cannot live in the engine. Both calls sit
        # outside the lock, exactly as the classify call already did.
        #
        # ONLY WHEN NOTHING LANDED. `feedback_is_unactionable` is pure — it asks the graph and the
        # router, never the ledger — which is what lets the decision be made out here and still
        # agree with the reply the engine independently produces inside.
        #
        # A FAILURE COSTS NOTHING. `acknowledge` answers "" on an unreachable model, an empty
        # response or an over-long one, and "" means the engine keeps its ratified copy. So the
        # worst case of this whole feature is today's behaviour, one extra call later.
        # A SENTIMENT PRE-EMPTS THE NUDGE, and skips its model call entirely. "not my style" is
        # unactionable AND plainly negative: the engine will answer "Got it, I'll switch things
        # up" and actually shake up the next drop, so nudging them to be more specific would be
        # asking for something we no longer need — and would be the second of two replies
        # competing for one turn.
        ack = ""
        if feedback_is_unactionable(parsed) and not parsed.sentiment:
            ack = await acknowledge(message)

        profile = probe.profile
        captured: dict[str, Any] = {}

        def _mutate(locked: dict[str, Any] | None) -> dict[str, Any] | None:
            if not (isinstance(locked, dict) and locked.get("feed")):
                return None
            mart = mart_factory.build_mart(profile, state=locked, feedback_completer=_replay)
            captured["turn"] = asyncio.run(mart.apply_feedback(message, regen_now=False, ack=ack))
            ledger = ledger_for_storage(mart)
            captured["dirty"] = bool(ledger.get("dirty"))
            return MartStateMutation(ledger, affects_next_drop=bool(accepted))

        wrote = await asyncio.to_thread(db.apply_mart_state, user_id, _mutate)
        turn = captured.get("turn") or {}
        logger.info(f"[Mart] Feedback - user={user_id[:8]}, persisted={wrote}, turn={turn.get('turn')}")
        return {
            "success": True,
            "data": {
                # Same honesty rule as `_signal_response`: no turn means the drop went away between
                # the cheap read and the lock, and nothing was recorded. Say so rather than
                # answering `unresolved: False` over an empty reply.
                "reply": turn.get("reply") or ("" if turn else "No drop to shape yet."),
                "unresolved": not turn,
                "accepted": bool(turn) and accepted,
                "turn": turn.get("turn", 0),
                # The engine's OWN staleness flag, read off the ledger that was persisted — not
                # inferred from the turn. It is what tells the client a drop is worth offering.
                "dirty": bool(captured.get("dirty")),
            },
            "error": None,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Mart] Feedback failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to record feedback",
            headers={"X-Error-Code": "MART_FEEDBACK_FAILED"},
        )


async def _commit_drop_in_background(
    user_id: str,
    state: dict[str, Any],
    baseline_revision: int,
) -> None:
    """Build a queued candidate through the same path as the daily runner."""
    try:
        result = await build_candidate_for_user(
            user_id,
            db=db,
            target_day=current_eura_day(),
            active_state=state,
            baseline_revision=baseline_revision,
            eligibility_reason="explicit_request",
        )
        logger.info("[Mart] Drop candidate completed user=%s status=%s", user_id[:8], result.status)
    except Exception as e:
        logger.error(f"[Mart] Drop rebuild failed for user={user_id[:8]}: {e}", exc_info=True)
    finally:
        _DROPS_IN_FLIGHT.pop(user_id, None)


@router.post("/drop")
async def post_drop(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Ask for a fresh drop — the batch regen that folds in accumulated signals (CD #207 P0-B).

    Returns `building: true` immediately; the client polls GET /mart/feed exactly as it already
    does for the first build (C-3 on the board). Idempotent per user while one is in flight, for
    the same reason the first build is: a second sweep would double the spend and race the write.
    """
    import utils.config as _cfg

    if not _cfg.EURA_MART_SURFACE_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
            headers={"X-Error-Code": "MART_SIGNALS_DISABLED"},
        )

    user_id = current_user["user_id"]
    try:
        get_daily_context = getattr(db, "get_mart_daily_context", None)
        context = await asyncio.to_thread(get_daily_context, user_id) if callable(get_daily_context) else None
        state = context.get("mart_state") if context else await asyncio.to_thread(db.get_mart_state, user_id)
        if not (isinstance(state, dict) and state.get("feed")):
            # There is nothing to refresh yet. The FEED route owns the first build (it holds the
            # in-flight guard and the building/poll contract), so send the client there rather
            # than starting a second kind of first build here.
            return {"success": True, "data": {"building": False, "reply": "Open your drop first."}, "error": None}

        if context and isinstance(context.get("mart_candidate_state"), dict):
            return {
                "success": True,
                "data": {"building": False, "queued": True, "reply": "Your next drop is already ready."},
                "error": None,
            }

        if user_id not in _DROPS_IN_FLIGHT:
            baseline_revision = int((context or {}).get("mart_input_revision") or 0)
            task = asyncio.create_task(_commit_drop_in_background(user_id, state, baseline_revision))
            _DROPS_IN_FLIGHT[user_id] = task  # hold a ref so the task isn't GC'd mid-flight
        logger.info(f"[Mart] Drop requested - user={user_id[:8]}")
        return {
            "success": True,
            "data": {"building": True, "reply": "Putting a fresh drop together…"},
            "error": None,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Mart] Drop failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to start drop",
            headers={"X-Error-Code": "MART_DROP_FAILED"},
        )


@router.post("/foreground")
async def post_foreground(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """Record a real app foreground and promote one due revision-safe candidate."""
    import utils.config as cfg

    result = await asyncio.to_thread(
        db.record_mart_app_open_and_promote,
        current_user["user_id"],
        current_eura_day(),
        candidate_max_age_days=cfg.MART_CANDIDATE_MAX_AGE_DAYS,
        prefetch_recent_days=cfg.MART_PREFETCH_RECENT_VIEW_DAYS,
        promotion_enabled=cfg.EURA_DAILY_MART_REFRESH_ENABLED,
    )
    return {"success": True, "data": result, "error": None}


@router.post("/view")
async def post_view(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """Record actual Mart-screen consumption; prefetch never calls this endpoint."""
    result = await asyncio.to_thread(db.record_mart_view, current_user["user_id"])
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return {"success": True, "data": result, "error": None}


# ---------------------------------------------------------------------------
# Bookmark endpoints
# ---------------------------------------------------------------------------


class BookmarkRequest(BaseModel):
    product_id: str
    product_data: dict[str, Any]
    source_drop_id: uuid.UUID | None = None


@router.post("/bookmarks")
async def add_bookmark(
    body: BookmarkRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Save a product to bookmarks. Capped at 200 per user."""
    user_id = current_user["user_id"]
    source_drop_id = str(body.source_drop_id) if body.source_drop_id else None
    ok = db.add_mart_bookmark(user_id, body.product_id, body.product_data, source_drop_id)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Bookmark limit reached (200)",
            headers={"X-Error-Code": "BOOKMARK_LIMIT"},
        )
    return {"success": True, "data": None, "error": None}


@router.delete("/bookmarks")
async def remove_bookmark_by_query(
    product_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Remove a bookmark without putting an opaque product ID in the URL path.

    Shopify product IDs contain ``/`` (for example ``gid://shopify/...``), so
    they cannot safely occupy FastAPI's default single-segment path parameter.
    The query form is the canonical app contract; the path form below remains
    for older clients whose IDs do not contain slashes.
    """
    user_id = current_user["user_id"]
    db.remove_mart_bookmark(user_id, product_id)
    return {"success": True, "data": None, "error": None}


@router.delete("/bookmarks/{product_id}")
async def remove_bookmark(
    product_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Remove a bookmark."""
    user_id = current_user["user_id"]
    db.remove_mart_bookmark(user_id, product_id)
    return {"success": True, "data": None, "error": None}


@router.get("/bookmarks")
async def get_bookmarks(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Get user's bookmarked products."""
    user_id = current_user["user_id"]
    bookmarks = db.get_mart_bookmarks(user_id)
    return {
        "success": True,
        "data": {
            "bookmarks": [
                {**b["product_data"], "bookmarked_at": b["created_at"].isoformat() if b.get("created_at") else None}
                for b in bookmarks
            ],
            "count": len(bookmarks),
        },
    }


@router.get("/bookmarks/ids")
async def get_bookmark_ids(
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Get just the bookmarked product IDs (lightweight, for UI state)."""
    user_id = current_user["user_id"]
    ids = db.get_mart_bookmark_ids(user_id)
    return {"success": True, "data": ids}


# ---------------------------------------------------------------------------
# Analytics events
# ---------------------------------------------------------------------------


class MartEvent(BaseModel):
    event_type: str
    product_id: str
    gap_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    timestamp: str | None = None


# ---------------------------------------------------------------------------
# Image proxy — cache SerpAPI thumbnails to guarantee availability
# ---------------------------------------------------------------------------

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_CACHE_FILES = 5000
ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def _url_to_cache_key(url: str) -> str:
    """Deterministic filename from URL."""
    return hashlib.sha256(url.encode()).hexdigest()


def _is_safe_url(url: str) -> bool:
    """Block SSRF: reject private IPs, cloud metadata, and non-HTTP schemes."""
    import ipaddress
    import socket
    from urllib.parse import urlparse

    try:
        parsed = urlparse(url)
    except Exception:
        return False

    if parsed.scheme not in ("http", "https"):
        return False

    hostname = parsed.hostname
    if not hostname:
        return False

    if hostname in {"169.254.169.254", "metadata.google.internal", "100.100.100.200"}:
        return False

    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_UNSPEC):
            addr = info[4][0]
            ip = ipaddress.ip_address(addr)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
    except (socket.gaierror, ValueError):
        return False

    return True


def _download_image(url: str) -> tuple[bytes | None, str | None, str]:
    """Fetch one validated image without following unvalidated redirects."""
    with http_requests.get(
        url,
        timeout=8,
        stream=True,
        allow_redirects=False,
        headers={"User-Agent": "Mozilla/5.0 (compatible; MiraBot/1.0)"},
    ) as resp:
        if resp.status_code != 200:
            return None, None, "upstream_error"

        content_type = resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
        if content_type not in ALLOWED_CONTENT_TYPES:
            return None, None, "bad_type"

        chunks = []
        total = 0
        for chunk in resp.iter_content(chunk_size=65536):
            total += len(chunk)
            if total > MAX_IMAGE_BYTES:
                return None, None, "too_large"
            chunks.append(chunk)
        return b"".join(chunks), content_type, "ok"


def _evict_stale_cache() -> None:
    """Remove expired cache files and enforce max file count."""
    try:
        now = time.time()
        for f in IMAGE_CACHE_DIR.iterdir():
            if f.name.endswith(".meta"):
                continue
            # An in-flight write's tmp (unique per write) is not a cache entry. A stale one —
            # a crash between write and replace — is swept once it is clearly abandoned.
            if f.name.endswith(".tmp"):
                if now - f.stat().st_mtime > 300:
                    f.unlink(missing_ok=True)
                continue
            if now - f.stat().st_mtime > IMAGE_CACHE_TTL:
                f.unlink(missing_ok=True)
                (IMAGE_CACHE_DIR / f"{f.name}.meta").unlink(missing_ok=True)

        data_files = sorted(
            [f for f in IMAGE_CACHE_DIR.iterdir() if not f.name.endswith(".meta")],
            key=lambda f: f.stat().st_mtime,
        )
        while len(data_files) > MAX_CACHE_FILES:
            oldest = data_files.pop(0)
            oldest.unlink(missing_ok=True)
            (IMAGE_CACHE_DIR / f"{oldest.name}.meta").unlink(missing_ok=True)
    except Exception as e:
        logger.warning(f"[Mart] Cache eviction error: {e}")


@router.get("/image-fit")
async def image_fit(
    url: str = Query(..., description="Original image URL to classify"),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Classify an already-proxied image without issuing another external request."""
    if not url or not _is_safe_url(url):
        raise HTTPException(status_code=400, detail="URL not allowed")
    cache_path = IMAGE_CACHE_DIR / _url_to_cache_key(url)
    cache_is_fresh = cache_path.exists() and time.time() - cache_path.stat().st_mtime < IMAGE_CACHE_TTL
    if cache_is_fresh:
        image_bytes = await asyncio.to_thread(cache_path.read_bytes)
    else:
        # Railway filesystem caches are replica-local. The image proxy and this
        # request may land on different instances, so a cache miss must not be
        # interpreted as an image-classification result.
        try:
            image_bytes, _, status = await asyncio.to_thread(_download_image, url)
        except http_requests.RequestException:
            image_bytes, status = None, "upstream_error"
        if status != "ok" or image_bytes is None:
            return {"success": True, "data": {"fit": "unknown"}}
    fit = await asyncio.to_thread(classify_image_fit, image_bytes)
    return {"success": True, "data": {"fit": fit}}


@router.get("/image-proxy")
async def image_proxy(
    url: str = Query(..., description="Original image URL to proxy"),
    current_user: dict = Depends(get_current_user),
):
    """
    Proxy and cache external product images (SerpAPI thumbnails).
    Downloads once, serves from disk cache for 7 days.
    Returns the image bytes with correct content type.
    """
    if not url:
        raise HTTPException(status_code=400, detail="Missing url parameter")

    if not _is_safe_url(url):
        raise HTTPException(status_code=400, detail="URL not allowed")

    cache_key = _url_to_cache_key(url)
    cache_path = IMAGE_CACHE_DIR / cache_key
    meta_path = IMAGE_CACHE_DIR / f"{cache_key}.meta"

    # Serve from cache if fresh (file IO off event loop)
    def _read_cache():
        if cache_path.exists() and meta_path.exists():
            age = time.time() - cache_path.stat().st_mtime
            if age < IMAGE_CACHE_TTL:
                ct = meta_path.read_text().strip() or "image/jpeg"
                return cache_path.read_bytes(), ct
        return None, None

    cached_bytes, cached_ct = await asyncio.to_thread(_read_cache)
    if cached_bytes is not None:
        return Response(
            content=cached_bytes,
            media_type=cached_ct,
            headers={"Cache-Control": "public, max-age=86400"},
        )

    # Download with streaming size limit (already off event loop)
    try:
        image_bytes, content_type, dl_status = await asyncio.to_thread(_download_image, url)

        if dl_status == "bad_type":
            raise HTTPException(status_code=400, detail="Not an image")
        if dl_status == "too_large":
            raise HTTPException(status_code=413, detail="Image too large")
        if image_bytes is None:
            raise HTTPException(status_code=502, detail="Upstream image unavailable")

        # Atomic cache write off event loop (tmp → replace to avoid partial reads).
        #
        # A UNIQUE TMP PER WRITE (Round 2, L6). The tmp name used to be derived from the URL, so
        # two concurrent requests for the same image — the product gallery asks twice — shared
        # it: the first writer renamed it away and the second's rename hit ENOENT, which the
        # generic except below turned into a 502 for an image that had already downloaded
        # (prod 2026-09-10: 6 of 12 gallery images). The cache is an optimisation; a failed
        # write must never cost the response, so it is logged and the bytes still ship.
        def _write_cache():
            tmp = IMAGE_CACHE_DIR / f"{cache_key}.{uuid.uuid4().hex}.tmp"
            try:
                meta_path.write_text(content_type)
                tmp.write_bytes(image_bytes)
                os.replace(tmp, cache_path)
            finally:
                tmp.unlink(missing_ok=True)

        try:
            await asyncio.to_thread(_write_cache)
        except Exception as e:
            logger.warning(f"[Mart] Image cache write failed (served uncached) for {url[:80]}: {e}")

        # Periodic cache eviction (~1% of requests, non-blocking)
        import random

        if random.random() < 0.01:
            asyncio.get_event_loop().run_in_executor(None, _evict_stale_cache)

        return Response(
            content=image_bytes,
            media_type=content_type,
            headers={"Cache-Control": "public, max-age=86400"},
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"[Mart] Image proxy failed for {url[:80]}: {e}")
        raise HTTPException(status_code=502, detail="Failed to fetch image")
