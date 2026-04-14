"""
MCP-compatible tool schemas wrapping N4 research functions.
Schema is the contract — can migrate to proper MCP server or
agentic loop (Stage 2) when tool surface grows to justify it.

Stage 1: Tools called directly by intent routing. No LLM orchestrator.
Stage 2: Tools called by agentic loop with Claude Sonnet for multi-tool composition.
"""

import asyncio
import logging
from datetime import datetime

from services.research.research_service import get_celebrity_style, get_venue_dress_code, get_weather

logger = logging.getLogger(__name__)

# MCP-compatible tool definitions
# Compatible with both OpenAI function calling and Anthropic tool use format
# These schemas are the contract — implementation evolves independently
AGENT_TOOLS = [
    {
        "name": "get_weather",
        "description": (
            "Get current weather and forecast for outfit planning. "
            "Use when weather context would affect clothing recommendations."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": "City name or coordinates",
                },
            },
            "required": ["location"],
        },
    },
    {
        "name": "get_celebrity_style",
        "description": ("Research a celebrity or influencer's current aesthetic, key pieces, and recent looks."),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Celebrity or influencer name",
                },
            },
            "required": ["name"],
        },
    },
    {
        "name": "get_venue_dress_code",
        "description": (
            "Look up the dress code for a specific venue, club, restaurant, or event. "
            "Use ONLY when the user mentions a specific venue name (e.g., 'Carbone NYC', "
            "'Zuma Miami'). Do NOT use for activities (gym, volleyball, hiking) or "
            "generic occasions (work, date, brunch) — those are handled by coaching LLM."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "venue": {
                    "type": "string",
                    "description": "Venue, restaurant, club, or event name",
                },
            },
            "required": ["venue"],
        },
    },
    {
        "name": "get_current_season",
        "description": "Get current fashion season based on date and hemisphere.",
        "input_schema": {
            "type": "object",
            "properties": {
                "hemisphere": {
                    "type": "string",
                    "description": "northern or southern",
                    "default": "northern",
                },
            },
            "required": [],
        },
    },
    # Stage 2 tools slot in here — voice path never touched
    # {
    #     "name": "browse_web",
    #     "description": "Browse a URL and extract relevant fashion/style information.",
    #     "input_schema": { ... }
    # },
    # {
    #     "name": "get_calendar_events",
    #     "description": "Get user's calendar events for occasion context.",
    #     "input_schema": { ... }
    # },
]


def get_current_season(hemisphere: str = "northern") -> dict:
    """Pure function. No API. Zero cost, zero latency."""
    month = datetime.now().month
    if hemisphere == "northern":
        seasons = {
            12: "winter",
            1: "winter",
            2: "winter",
            3: "early_spring",
            4: "spring",
            5: "late_spring",
            6: "summer",
            7: "summer",
            8: "late_summer",
            9: "early_fall",
            10: "fall",
            11: "late_fall",
        }
    else:
        seasons = {
            12: "summer",
            1: "summer",
            2: "late_summer",
            3: "early_fall",
            4: "fall",
            5: "late_fall",
            6: "winter",
            7: "winter",
            8: "winter",
            9: "early_spring",
            10: "spring",
            11: "late_spring",
        }
    season = seasons.get(month, "unknown")
    return {
        "season": season,
        "month": month,
        "hemisphere": hemisphere,
        "transitional": "early" in season or "late" in season,
    }


# Tool execution map — maps tool name to actual function
TOOL_EXECUTORS = {
    "get_weather": get_weather,
    "get_celebrity_style": get_celebrity_style,
    "get_venue_dress_code": get_venue_dress_code,
    "get_current_season": get_current_season,
}

# Maps intent names to tool names for Stage 1 direct routing
RESEARCH_TOOL_MAP = {
    "weather_check": "get_weather",
    "celebrity_style": "get_celebrity_style",
    "venue_dress_code": "get_venue_dress_code",
}


def build_tool_input(classification: dict) -> dict:
    """Build tool input from intent classification params."""
    intent = classification.get("intent", "")
    params = classification.get("params", {})

    if intent == "weather_check":
        return {"location": params.get("location", params.get("weather", ""))}
    elif intent == "celebrity_style":
        return {"name": params.get("celebrity_name", params.get("query", ""))}
    elif intent == "venue_dress_code":
        return {"venue": params.get("venue_name", params.get("venue", ""))}
    return {}


async def execute_tool(tool_name: str, tool_input: dict) -> dict:
    """Execute a tool by name. Single entry point for all tool execution."""
    executor = TOOL_EXECUTORS.get(tool_name)
    if not executor:
        return {"error": f"Tool '{tool_name}' not found"}
    try:
        if asyncio.iscoroutinefunction(executor):
            return await executor(**tool_input)
        else:
            return executor(**tool_input)
    except Exception as e:
        logger.error(f"Tool {tool_name} failed: {e}")
        return {"error": str(e)}
