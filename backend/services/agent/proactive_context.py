"""
Proactive context loading at session start.
Fires before the first user turn — pre-loads weather, season,
and any future proactive signals (calendar, etc.)

This is the "Eura was thinking about you" moment.
She doesn't recite this context. She uses it silently.
"""

from __future__ import annotations

import asyncio
import logging

from services.agent.agent_tools import execute_tool

logger = logging.getLogger(__name__)

# Tools that fire at session start — before user speaks
PROACTIVE_TOOLS = [
    ("get_weather", lambda loc: {"location": loc}),
    ("get_current_season", lambda _loc: {"hemisphere": "northern"}),  # TODO: derive from location
]
# Stage 2: add ("get_calendar_events", ...) when Google Calendar connected


async def load_proactive_context(user_id: str, location: str | None = None) -> dict:
    """
    Fires immediately when session starts.
    Returns structured context dict injected into Tier 1 memory.
    Never raises — failure is silent, session continues normally.
    """
    if not location:
        logger.info(f"No location for user={user_id}, skipping weather proactive load")
        return {"current_season": (await execute_tool("get_current_season", {"hemisphere": "northern"}))}

    try:
        tasks = [execute_tool(tool_name, arg_fn(location)) for tool_name, arg_fn in PROACTIVE_TOOLS]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        context = {}
        for (tool_name, _), result in zip(PROACTIVE_TOOLS, results):
            if isinstance(result, Exception):
                logger.warning(f"Proactive {tool_name} failed: {result}")
                continue
            if isinstance(result, dict) and "error" in result:
                logger.warning(f"Proactive {tool_name} returned error: {result['error']}")
                continue
            if tool_name == "get_weather":
                context["weather"] = result
            elif tool_name == "get_current_season":
                context["current_season"] = result

        return context

    except Exception as e:
        logger.error(f"Proactive context failed user={user_id}: {e}")
        return {}
