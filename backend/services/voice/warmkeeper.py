"""Shared voice-provider warmup lifecycle.

Startup warming preserves the existing behavior. The optional keepalive repeats
the exact same byte-identical coaching-core request before its one-hour cache
entry expires; it is global, never per app open or per user.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import random

logger = logging.getLogger(__name__)

_task: asyncio.Task[None] | None = None
_stop: asyncio.Event | None = None
_singleflight = asyncio.Lock()


def _enabled() -> bool:
    """On by default. Set EURA_VOICE_WARM_KEEPALIVE=false to stop the periodic refresh."""
    return os.getenv("EURA_VOICE_WARM_KEEPALIVE", "true").strip().lower() in {"1", "true", "yes"}


async def warm_controller_import() -> str:
    try:
        from api.routes.hume import _get_mira_controller_class

        _get_mira_controller_class()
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
    try:
        from services.llm.persona_client import _SESSION_CONTEXT_MARKER, PersonaClient

        core = PersonaClient._core_section_body()
        if not core:
            logger.warning("[VOICE_WARM] stage=coaching outcome=skipped reason=no_core")
            return "skipped"
        system_message = f"{core}\n\n[warmup]{_SESSION_CONTEXT_MARKER}\nwarmup"
        await asyncio.wait_for(
            PersonaClient(task="persona_response").analyze_with_text_async(
                "ping", max_tokens=1, system_message=system_message
            ),
            timeout=30,
        )
        logger.info("[VOICE_WARM] stage=coaching outcome=success core_chars=%d", len(core))
        return "success"
    except Exception as exc:
        logger.warning("[VOICE_WARM] stage=coaching outcome=error error=%s", type(exc).__name__)
        return "error"


async def warm_shared_voice_paths() -> dict[str, str]:
    """Run one guarded refresh; concurrent startup/periodic calls coalesce."""
    async with _singleflight:
        controller = await warm_controller_import()
        intent, coaching = await asyncio.gather(warm_intent_client(), warm_coaching_cache())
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
        outcomes = await warm_shared_voice_paths()
        if outcomes.get("coaching") != "success":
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
