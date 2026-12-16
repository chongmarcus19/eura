"""Shared voice-provider warmup lifecycle.

Startup warming preserves the existing behavior. The optional keepalive repeats the
controller and intent legs on a long interval; it is global, never per user.

THE COACHING CACHE IS WARMED ON APP OPEN, NOT ON THE TIMER (Round 2, L2). The prompt
cache lives `EURA_PROMPT_CACHE_TTL` (default 5m, persona_client._CACHE_TTL) and the
keepalive fires every ~45 min, so a timer-driven coaching warm was live for 5 of every
45 minutes — prod 2026-09-10: the 17:02 warm read nothing, 26 minutes after a coaching
call on the same core prefix. `warm_coaching_if_cold()` runs from `/voice/prepare`, which
the app calls on open, so the core is cached exactly when someone is about to talk. The
timer keeps the coaching leg only when the TTL is 1h, where it actually spans the gap.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import random
import time

logger = logging.getLogger(__name__)

_task: asyncio.Task[None] | None = None
_stop: asyncio.Event | None = None
_singleflight = asyncio.Lock()

# App-open warming throttle. Under the 5-minute cache TTL, so a warm this recent means the
# core is still cached. One uvicorn process (the Dockerfile sets no --workers), so one clock.
_COACHING_WARM_MIN_INTERVAL_SEC = 240.0
_last_coaching_warm_at: float | None = None
# Fire-and-forget tasks must be referenced, or the event loop may collect them mid-flight.
_warm_tasks: set[asyncio.Task[str]] = set()


def _enabled() -> bool:
    """On by default. Set EURA_VOICE_WARM_KEEPALIVE=false to stop the periodic refresh."""
    return os.getenv("EURA_VOICE_WARM_KEEPALIVE", "true").strip().lower() in {"1", "true", "yes"}


def _cache_ttl_is_long() -> bool:
    """True when the prompt cache outlives the keepalive interval (EURA_PROMPT_CACHE_TTL=1h)."""
    try:
        from services.llm.persona_client import _CACHE_TTL

        return _CACHE_TTL == "1h"
    except Exception:
        return False


async def warm_controller_import() -> str:
    try:
        from api.routes.hume import _get_eura_controller_class

        _get_eura_controller_class()
        logger.info("[VOICE_WARM] stage=controller outcome=success")
        return "success"
    except Exception as exc:  # Warmup is never a serving gate.
        logger.warning("[VOICE_WARM] stage=controller outcome=error error=%s", type(exc).__name__)
        return "error"


async def warm_intent_client() -> str:
    try:
        from controller.intent_classifier import _get_intent_client

        await asyncio.wait_for(_get_intent_client().analyze_with_text_async("ping", max_tokens=1), timeout=20)
        logger.info("[VOICE_WARM] stage=intent outcome=success")
        return "success"
    except Exception as exc:
        logger.warning("[VOICE_WARM] stage=intent outcome=error error=%s", type(exc).__name__)
        return "error"


async def warm_coaching_cache() -> str:
    global _last_coaching_warm_at
    try:
        from services.llm.persona_client import WARMUP_MAX_TOKENS, _SESSION_CONTEXT_MARKER, PersonaClient

        core = PersonaClient._core_section_body()
        if not core:
            logger.warning("[VOICE_WARM] stage=coaching outcome=skipped reason=no_core")
            return "skipped"
        system_message = f"{core}\n\n[warmup]{_SESSION_CONTEXT_MARKER}\nwarmup"
        # WARMUP_MAX_TOKENS, not a literal 1. A one-token ceiling is free on Anthropic — the
        # point is to prime the connection and the prompt cache, not to read the reply — but an
        # OpenAI reasoning model REFUSES it outright:
        #
        #   400 — "Could not finish the message because max_tokens or model output limit was
        #          reached. Please try again with higher max_tokens."
        #   [VOICE_WARM] stage=coaching outcome=error error=BadRequestError
        #
        # Measured in production the day persona_response moved to gpt-5.6-terra: the warm failed
        # on every cycle, silently, because the arm below catches and returns "error". The
        # coaching pre-warm simply stopped happening and the first real turn of each session paid
        # a cold connection — the exact cost this function exists to remove. It failed at its
        # whole job while appearing to run.
        #
        # The budget lives in persona_client beside `_EXPECTED_TRUNCATION_MAX_TOKENS`, which is
        # derived from it. They were two independent literals, so raising this one to satisfy
        # terra would have started a truncation WARNING on every warm cycle.
        await asyncio.wait_for(
            PersonaClient(task="persona_response").analyze_with_text_async(
                "ping", max_tokens=WARMUP_MAX_TOKENS, system_message=system_message
            ),
            timeout=30,
        )
        _last_coaching_warm_at = time.monotonic()
        logger.info("[VOICE_WARM] stage=coaching outcome=success core_chars=%d", len(core))
        return "success"
    except Exception as exc:
        logger.warning("[VOICE_WARM] stage=coaching outcome=error error=%s", type(exc).__name__)
        return "error"


def warm_coaching_if_cold() -> asyncio.Task[str] | None:
    """Fire-and-forget coaching-cache warm for an app open. Never raises; never blocks.

    The throttle is CHECKED AND SET before anything awaits, so two app opens landing together
    cannot both see a cold cache and both pay for a write. Returns the task (for tests) or None
    when skipped.
    """
    global _last_coaching_warm_at
    try:
        now = time.monotonic()
        if _last_coaching_warm_at is not None and now - _last_coaching_warm_at < _COACHING_WARM_MIN_INTERVAL_SEC:
            return None
        _last_coaching_warm_at = now
        task = asyncio.get_running_loop().create_task(warm_coaching_cache(), name="eura-coaching-warm")
        _warm_tasks.add(task)
        task.add_done_callback(_warm_tasks.discard)
        logger.info("[VOICE_WARM] stage=coaching trigger=app_open")
        return task
    except Exception as exc:
        logger.warning("[VOICE_WARM] stage=coaching trigger=app_open outcome=error error=%s", type(exc).__name__)
        return None


async def warm_shared_voice_paths(*, include_coaching: bool = True) -> dict[str, str]:
    """Run one guarded refresh; concurrent startup/periodic calls coalesce."""
    async with _singleflight:
        controller = await warm_controller_import()
        if include_coaching:
            intent, coaching = await asyncio.gather(warm_intent_client(), warm_coaching_cache())
        else:
            intent, coaching = await warm_intent_client(), "skipped"
        return {"controller": controller, "intent": intent, "coaching": coaching}


async def _loop() -> None:
    assert _stop is not None
    base = max(60.0, float(os.getenv("EURA_VOICE_WARM_INTERVAL_SEC", "2700")))
    while not _stop.is_set():
        delay = base * random.uniform(0.95, 1.05)
        try:
            await asyncio.wait_for(_stop.wait(), timeout=delay)
            return
        except TimeoutError:
            pass
        include_coaching = _cache_ttl_is_long()
        outcomes = await warm_shared_voice_paths(include_coaching=include_coaching)
        if include_coaching and outcomes.get("coaching") != "success":
            # A failed provider should get room to recover; the main interval is
            # already long, so no hot retry loop is needed.
            logger.warning("[VOICE_WARM] refresh incomplete outcomes=%s", outcomes)


def start_keepalive() -> asyncio.Task[None] | None:
    global _stop, _task
    if not _enabled() or (_task is not None and not _task.done()):
        return _task
    _stop = asyncio.Event()
    _task = asyncio.create_task(_loop(), name="eura-voice-warmkeeper")
    logger.info("[VOICE_WARM] keepalive=started")
    return _task


async def stop_keepalive() -> None:
    global _stop, _task
    if _stop is not None:
        _stop.set()
    task = _task
    _task = None
    _stop = None
    if task is not None:
        with contextlib.suppress(asyncio.CancelledError):
            await task
    logger.info("[VOICE_WARM] keepalive=stopped")
