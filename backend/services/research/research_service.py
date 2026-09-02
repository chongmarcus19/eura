"""
Research service for Eura — real-time data that LLMs can't have.

N4 scope:
  - Weather (Tomorrow.io) — affects outfit recommendations directly
  - Celebrity style (Gemini Flash + Google Search grounding) — "dress me like SGA"

Deferred: dress code, trends (same pipeline, add when user requests prove need)
Cut: deep research (too vague to define/test)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from enum import Enum

import httpx

logger = logging.getLogger(__name__)

TOMORROW_IO_API_KEY = os.getenv("TOMORROW_IO_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")


class ResearchType(Enum):
    WEATHER = "weather"
    CELEBRITY_STYLE = "celebrity_style"
    VENUE_DRESS_CODE = "venue_dress_code"


async def research(query: str, research_type: ResearchType, location: str | None = None) -> dict:
    """
    Called when intent classifier flags requires_research=True.
    Eura says "Let me check on that..." before this fires — buys ~1s.
    """
    if research_type == ResearchType.WEATHER:
        return await get_weather(location or query)
    elif research_type == ResearchType.CELEBRITY_STYLE:
        return await get_celebrity_style(query)
    elif research_type == ResearchType.VENUE_DRESS_CODE:
        return await get_venue_dress_code(query)
    return {"error": f"Research type {research_type} not yet implemented"}


# ---------------------------------------------------------------------------
# Weather — Tomorrow.io
# ---------------------------------------------------------------------------

# Tomorrow.io weather codes → human-readable descriptions
# https://docs.tomorrow.io/reference/data-layers-weather-codes
WEATHER_CODES = {
    0: "Unknown",
    1000: "Clear",
    1100: "Mostly Clear",
    1101: "Partly Cloudy",
    1102: "Mostly Cloudy",
    1001: "Cloudy",
    2000: "Fog",
    2100: "Light Fog",
    4000: "Drizzle",
    4001: "Rain",
    4200: "Light Rain",
    4201: "Heavy Rain",
    5000: "Snow",
    5001: "Flurries",
    5100: "Light Snow",
    5101: "Heavy Snow",
    6000: "Freezing Drizzle",
    6001: "Freezing Rain",
    6200: "Light Freezing Rain",
    6201: "Heavy Freezing Rain",
    7000: "Ice Pellets",
    7101: "Heavy Ice Pellets",
    7102: "Light Ice Pellets",
    8000: "Thunderstorm",
}


def _weather_code_to_description(code: int) -> str:
    return WEATHER_CODES.get(code, "Unknown")


def _weather_to_outfit_context(weather: dict) -> str:
    """Translate weather data into natural language outfit guidance."""
    temp = weather.get("feels_like_f", 70)
    precip = weather.get("precipitation_probability", 0)
    uv = weather.get("uv_index", 0)
    desc = weather.get("description", "Unknown")

    parts = [f"{desc}, {temp:.0f}°F"]

    if temp <= 40:
        parts.append("Heavy layers recommended — coat, scarf, gloves territory")
    elif temp <= 55:
        parts.append("Layering weather — jacket or sweater needed")
    elif temp <= 70:
        parts.append("Light layers — long sleeves or light jacket")
    elif temp <= 85:
        parts.append("Warm — breathable fabrics, short sleeves fine")
    else:
        parts.append("Hot — lightweight, breathable, minimal layers")

    if precip >= 60:
        parts.append(f"High rain chance ({precip}%) — waterproof layer or umbrella")
    elif precip >= 30:
        parts.append(f"Some rain risk ({precip}%) — consider a water-resistant option")

    if uv >= 8:
        parts.append(f"High UV ({uv}) — hat and sunglasses recommended")
    elif uv >= 5:
        parts.append(f"Moderate UV ({uv}) — sunglasses helpful")

    return ". ".join(parts)


# --- weather cache ----------------------------------------------------------
#
# Tomorrow.io was called live on EVERY get_weather, and until now that was
# tolerable only because the one caller was session-init ambient context, which
# fires at most twice an hour per session (AMBIENT_REFRESH_SEC). The live page's
# weather glance changes that: it resolves on mount, on foreground, and on
# location change, for every user on the app's main screen. Uncached, a single
# user tapping between tabs can spend a day's quota.
#
# Keyed by the location STRING as passed — "40.69,-73.99" and "Brooklyn" are
# different keys even when they name the same place, which is correct: they are
# different queries and Tomorrow.io may answer them differently.
#
# WHY ERRORS ARE CACHED TOO, briefly. A missing API key or a 429 fails instantly,
# so an uncached error path is an unthrottled retry loop — the failure mode that
# turns a rate-limit blip into a sustained hammering. A short negative TTL makes
# a broken key cost one call a minute instead of one per mount.
WEATHER_CACHE_TTL_SEC = float(os.getenv("WEATHER_CACHE_TTL_SEC", "900"))  # 15 min
WEATHER_ERROR_CACHE_TTL_SEC = 60.0

# location -> (expires_at_monotonic, weather_dict)
_weather_cache: dict[str, tuple[float, dict]] = {}
# location -> in-flight task, so N concurrent misses make ONE upstream call.
# Without this the cache is useless against exactly the burst it exists for: a
# cold mount that fires the hook twice, or both transports resolving at once.
_weather_inflight: dict[str, asyncio.Task] = {}


def _weather_cached(location: str) -> dict | None:
    """The live entry for `location`, or None when absent/expired."""
    entry = _weather_cache.get(location)
    if entry is None:
        return None
    expires_at, weather = entry
    if time.monotonic() >= expires_at:
        _weather_cache.pop(location, None)
        return None
    return weather


async def get_weather(location: str) -> dict:
    """Structured weather for outfit context, cached for WEATHER_CACHE_TTL_SEC.

    Same contract as before — returns the weather dict, or {"error": ...}. Never
    raises: callers treat weather as a silent enhancement, not a gate.
    """
    cached = _weather_cached(location)
    if cached is not None:
        return cached

    # Join the in-flight call rather than starting a second one. `shield` is
    # deliberate: ambient context runs this under asyncio.wait_for
    # (AMBIENT_BUDGET_SEC = 1.5s), and without the shield the first caller's
    # timeout would cancel the shared task out from under every other waiter.
    existing = _weather_inflight.get(location)
    if existing is not None:
        return await asyncio.shield(existing)

    task = asyncio.ensure_future(_fetch_weather(location))
    _weather_inflight[location] = task
    try:
        weather = await asyncio.shield(task)
    finally:
        # Only clear the slot once the task is actually finished — a caller that
        # timed out and walked away must not strand the entry, and must not
        # remove a task still serving other waiters.
        if task.done():
            _weather_inflight.pop(location, None)
        else:
            task.add_done_callback(lambda _t, loc=location: _weather_inflight.pop(loc, None))

    ttl = WEATHER_ERROR_CACHE_TTL_SEC if weather.get("error") else WEATHER_CACHE_TTL_SEC
    _weather_cache[location] = (time.monotonic() + ttl, weather)
    return weather


async def _fetch_weather(location: str) -> dict:
    """
    Tomorrow.io — structured weather data for outfit context.
    Feeds into generation engine and coaching prompt.
    """
    if not TOMORROW_IO_API_KEY:
        logger.warning("TOMORROW_IO_API_KEY not set — weather unavailable")
        return {"error": "Weather API not configured"}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.tomorrow.io/v4/weather/forecast",
                params={
                    "location": location,
                    "apikey": TOMORROW_IO_API_KEY,
                    "fields": [
                        "temperature",
                        "temperatureApparent",
                        "precipitationProbability",
                        "uvIndex",
                        "weatherCode",
                        "humidity",
                        "windSpeed",
                    ],
                    "timesteps": "1h",
                    "units": "imperial",
                },
            )
            resp.raise_for_status()

        data = resp.json()
        hourly = data["timelines"]["hourly"]
        current = hourly[0]["values"]

        weather = {
            "feels_like_f": current.get("temperatureApparent", current.get("temperature")),
            "temperature_f": current.get("temperature"),
            "precipitation_probability": current.get("precipitationProbability", 0),
            "uv_index": current.get("uvIndex", 0),
            "humidity": current.get("humidity"),
            "wind_speed_mph": current.get("windSpeed"),
            "weather_code": current.get("weatherCode"),
            "description": _weather_code_to_description(current.get("weatherCode", 0)),
            "location": location,
        }
        weather["outfit_context"] = _weather_to_outfit_context(weather)
        return weather

    except httpx.HTTPStatusError as e:
        logger.error(f"Tomorrow.io API error: {e.response.status_code} — {e.response.text[:200]}")
        return {"error": f"Weather API returned {e.response.status_code}"}
    except Exception as e:
        logger.error(f"Weather lookup failed for '{location}': {e}")
        return {"error": str(e)}


# ---------------------------------------------------------------------------
# Celebrity Style — Gemini Flash + Google Search grounding
# ---------------------------------------------------------------------------

CELEBRITY_STYLE_PROMPT = """You are a fashion research assistant. Research this person's style and return EXACTLY ONE valid JSON object with these fields and NOTHING ELSE:
{
  "aesthetic": "One-line description of their overall style",
  "key_pieces": ["signature clothing items they're known for"],
  "colors": ["colors they frequently wear"],
  "brands": ["brands they're associated with"],
  "fit": "general fit preference (e.g., relaxed oversized, tailored slim)",
  "recent_looks": "brief description of any recent notable outfits"
}

CRITICAL:
- Return ONLY the JSON object. No markdown code fences. No duplicate copies.
- Do NOT include citation markers like [cite: 1, 2] inside string values.
- Keep each list to 10 items max. Keep string values under 200 chars.
- Only include information supported by search results. Don't invent details."""


def _extract_first_json_object(text: str) -> str:
    """Extract the first complete top-level {...} block from text.

    Gemini with Google Search grounding sometimes returns the JSON twice
    (clean + citation-marked) or wraps it in markdown fences. This finds
    the first balanced brace block and ignores everything else.
    """
    # Skip markdown code fence if present
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
    # Find first {
    start = text.find("{")
    if start == -1:
        return text
    # Walk braces to find the matching close, respecting string escaping
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return text[start:]


async def get_celebrity_style(name: str) -> dict:
    """
    Single Gemini Flash call with Google Search grounding.
    Replaces the old 3-step SerpAPI → Tavily → gpt-4o-mini chain.

    Args:
        name: Celebrity or influencer name. Parameter name matches the
              agent tool schema in services/agent/agent_tools.py.
    """
    if not GEMINI_API_KEY:
        logger.warning("GEMINI_API_KEY not set — celebrity style unavailable")
        return {"error": "Gemini API not configured"}

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=GEMINI_API_KEY)

        response = await client.aio.models.generate_content(
            model="gemini-2.5-flash",
            contents=f"Research the fashion style of: {name}",
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                system_instruction=CELEBRITY_STYLE_PROMPT,
                temperature=0.2,
                max_output_tokens=2000,
            ),
        )

        text = response.text.strip()
        json_block = _extract_first_json_object(text)

        # Strip inline citation markers that break JSON parsing
        import re

        json_block = re.sub(r"\[cite:\s*[\d,\s]*\]", "", json_block)

        result = json.loads(json_block)
        result["name"] = name
        return result

    except json.JSONDecodeError:
        logger.warning(f"Gemini returned non-JSON for '{name}': {text[:300]}")
        return {"raw_response": text, "name": name}
    except Exception as e:
        logger.error(f"Celebrity style lookup failed for '{name}': {e}")
        return {"error": str(e)}


# ---------------------------------------------------------------------------
# Venue Dress Code — Gemini Flash + Google Search grounding
# ---------------------------------------------------------------------------

VENUE_DRESS_CODE_PROMPT = """You are a fashion research assistant. Research the dress code for the specified venue (club, restaurant, event, hotel, etc.) and return EXACTLY ONE valid JSON object with these fields and NOTHING ELSE:
{
  "venue": "Full venue name as confirmed by search",
  "dress_code_level": "one of: casual, smart-casual, business-casual, cocktail, formal, black-tie",
  "required": ["specific required items or styles"],
  "prohibited": ["items or styles not allowed"],
  "notes": "One sentence summary of the vibe and expectations"
}

CRITICAL:
- Return ONLY the JSON object. No markdown code fences. No duplicate copies.
- Do NOT include citation markers like [cite: 1, 2] inside string values.
- Keep each list to 10 items max. Keep string values under 200 chars.
- Only include information supported by search results. If the venue doesn't publish a dress code, pick the most likely level based on venue type and note "Based on venue type, not explicitly published" in notes.
- If you cannot find the venue, return {"venue": "<query>", "dress_code_level": "unknown", "required": [], "prohibited": [], "notes": "Venue not found in search results."}"""


async def get_venue_dress_code(venue: str) -> dict:
    """
    Single Gemini Flash call with Google Search grounding.
    Mirrors get_celebrity_style — same model, same pattern, different prompt.

    Use only for SPECIFIC venues ("Carbone NYC", "Zuma Miami"), not for
    activities (gym, volleyball) or generic occasions (work, date). Those
    are handled by the coaching LLM from training data.

    Args:
        venue: Venue, restaurant, club, or event name. Parameter name
               matches the agent tool schema in services/agent/agent_tools.py.
    """
    if not GEMINI_API_KEY:
        logger.warning("GEMINI_API_KEY not set — venue dress code unavailable")
        return {"error": "Gemini API not configured"}

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=GEMINI_API_KEY)

        response = await client.aio.models.generate_content(
            model="gemini-2.5-flash",
            contents=f"Research the dress code for: {venue}",
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                system_instruction=VENUE_DRESS_CODE_PROMPT,
                temperature=0.2,
                max_output_tokens=1200,
            ),
        )

        # Trust signal: a grounded answer is backed by retrieved web sources
        # (grounding_supports / grounding_chunks populated). A fabricated or
        # unknown venue retrieves nothing — both are None even though search
        # queries were planned — and Gemini then confabulates a plausible
        # dress code. One-directional: present => real; absent => untrusted
        # (the handler discards and lets the coaching model hedge). See #201.
        # getattr-with-default is safe even if candidate/grounding_metadata is
        # None; the only unguarded shape is an empty candidates list.
        _cand = (getattr(response, "candidates", None) or [None])[0]
        _gm = getattr(_cand, "grounding_metadata", None)
        _grounded = bool(getattr(_gm, "grounding_supports", None) or getattr(_gm, "grounding_chunks", None))

        text = response.text.strip()
        json_block = _extract_first_json_object(text)

        # Strip inline citation markers that break JSON parsing
        import re

        json_block = re.sub(r"\[cite:\s*[\d,\s]*\]", "", json_block)

        result = json.loads(json_block)
        result["venue"] = venue
        result["_grounded"] = _grounded
        return result

    except json.JSONDecodeError:
        logger.warning(f"Gemini returned non-JSON for '{venue}': {text[:300]}")
        return {"raw_response": text, "venue": venue}
    except Exception as e:
        logger.error(f"Venue dress code lookup failed for '{venue}': {e}")
        return {"error": str(e)}
