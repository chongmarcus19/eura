"""
Research service for Eura — real-time data that LLMs can't have.

N4 scope:
  - Weather (Tomorrow.io) — affects outfit recommendations directly
  - Celebrity style (SerpAPI → Haiku extraction) — "dress me like SGA"

Deferred: dress code, trends (same pipeline, add when user requests prove need)
Cut: deep research (too vague to define/test)
"""

from __future__ import annotations

import logging
import os
from enum import Enum

import httpx

logger = logging.getLogger(__name__)

TOMORROW_IO_API_KEY = os.getenv("TOMORROW_IO_API_KEY", "")
SERP_API_KEY = os.getenv("SERP_API_KEY", "")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")


class ResearchType(Enum):
    WEATHER = "weather"
    CELEBRITY_STYLE = "celebrity_style"


async def research(query: str, research_type: ResearchType, location: str | None = None) -> dict:
    """
    Called when intent classifier flags requires_research=True.
    Eura says "Let me check on that..." before this fires — buys ~1s.
    """
    if research_type == ResearchType.WEATHER:
        return await get_weather(location or query)
    elif research_type == ResearchType.CELEBRITY_STYLE:
        return await get_celebrity_style(query)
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


async def get_weather(location: str) -> dict:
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
# Celebrity Style — SerpAPI → Haiku extraction
# ---------------------------------------------------------------------------

CELEBRITY_STYLE_EXTRACTION_PROMPT = """Extract the celebrity/influencer's style from these search results.
Return JSON with these fields:
- aesthetic: One-line description of their overall style (e.g., "minimalist streetwear with luxury touches")
- key_pieces: List of signature clothing items they're known for (e.g., ["oversized blazers", "white sneakers"])
- colors: List of colors they frequently wear
- brands: List of brands they're associated with
- fit: General fit preference (e.g., "relaxed oversized", "tailored slim")
- recent_looks: Brief description of any recent outfits mentioned

Only extract what the search results actually say. Don't invent details."""


async def get_celebrity_style(query: str) -> dict:
    """
    SerpAPI text search → Haiku extraction.
    Fallback to Tavily if SerpAPI returns thin results.
    """
    raw_results = await _serp_text_search(f"{query} style fashion outfit 2026")

    if not raw_results or len(raw_results) < 2:
        logger.info(f"SerpAPI thin for '{query}', trying Tavily fallback")
        raw_results = await _tavily_search(f"{query} style fashion outfit")

    if not raw_results:
        return {"error": f"No search results found for '{query}'"}

    return await _haiku_extract(raw_results, CELEBRITY_STYLE_EXTRACTION_PROMPT)


async def _serp_text_search(query: str) -> list[dict]:
    """Google search via SerpAPI. Returns list of {title, snippet, link}."""
    if not SERP_API_KEY:
        logger.warning("SERP_API_KEY not set — celebrity style search unavailable")
        return []

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                "https://serpapi.com/search",
                params={
                    "q": query,
                    "api_key": SERP_API_KEY,
                    "num": 8,
                    "gl": "us",
                    "hl": "en",
                },
            )
            resp.raise_for_status()

        data = resp.json()
        results = []
        for item in data.get("organic_results", [])[:8]:
            results.append(
                {
                    "title": item.get("title", ""),
                    "snippet": item.get("snippet", ""),
                    "link": item.get("link", ""),
                }
            )
        return results

    except Exception as e:
        logger.error(f"SerpAPI search failed: {e}")
        return []


async def _tavily_search(query: str) -> list[dict]:
    """Tavily search as fallback for thin SerpAPI results."""
    if not TAVILY_API_KEY:
        logger.warning("TAVILY_API_KEY not set — Tavily fallback unavailable")
        return []

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": TAVILY_API_KEY,
                    "query": query,
                    "max_results": 8,
                    "search_depth": "basic",
                },
            )
            resp.raise_for_status()

        data = resp.json()
        results = []
        for item in data.get("results", [])[:8]:
            results.append(
                {
                    "title": item.get("title", ""),
                    "snippet": item.get("content", ""),
                    "link": item.get("url", ""),
                }
            )
        return results

    except Exception as e:
        logger.error(f"Tavily search failed: {e}")
        return []


async def _haiku_extract(raw_results: list[dict], instruction: str) -> dict:
    """Use gpt-4o-mini to extract structured data from search results."""
    from services.llm import OpenAIClient

    text = "\n\n".join(f"Title: {r['title']}\nSnippet: {r['snippet']}" for r in raw_results if r.get("snippet"))

    if not text.strip():
        return {"error": "No usable content in search results"}

    try:
        client = OpenAIClient(model="gpt-4o-mini")
        response = await client.analyze_with_text_async(
            prompt=f"{instruction}\n\nSearch results:\n{text}",
            max_tokens=500,
            temperature=0.2,
        )

        if isinstance(response, dict) and "response" in response:
            import json

            return json.loads(response["response"])
        return response if isinstance(response, dict) else {"raw": str(response)}

    except Exception as e:
        logger.error(f"Haiku extraction failed: {e}")
        return {"error": f"Extraction failed: {e}"}
