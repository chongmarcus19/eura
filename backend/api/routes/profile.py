"""
Styling Profile routes for Mira API.
Handles the user's color palette (selfie-derived seasonal colors).

Note: the manual style-dial / colors-i-like pickers and the /complete
aggregate + duplicate /color-palette/analyze endpoints were removed in the
convergence cleanup (board #313 item 3) — Eura learns taste through
conversation, not manual pickers. Selfie color analysis lives on the
dedicated /color-analysis router; these two routes only read/write the
persisted palette (the post-onboarding bridge + onboarding flow call them).
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from api.auth import get_current_user, rate_limiter
from api.models import UserModel
from api.schemas import ApiResponse
from services.agent.agent_tools import get_current_season
from services.research.research_service import get_weather
from services.weather import city_index

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/profile", tags=["Styling Profile"])


class UpdateWeatherLocationRequest(BaseModel):
    """The location Eura should use for weather.

    `location` is what gets sent to Tomorrow.io — coordinates when the value came
    from the city picker, which is the only way the app writes it now. Plain
    strings are still accepted: rows written before the picker hold a typed city
    name, and Tomorrow.io resolves those too.

    Empty or null clears the setting.
    """

    location: str | None = None
    # Human-readable name for `location`, supplied by the picker alongside the
    # coordinates it resolved. Optional so a plain string still works.
    label: str | None = None


# Initialize model
user_model = UserModel()


# Request/Response Schemas
class ColorPaletteResponse(BaseModel):
    """Response schema for color palette"""

    season: str | None = None
    best_colors: list[str] = []
    avoid_colors: list[str] = []
    undertone: str | None = None
    analyzed_at: str | None = None


class UpdateColorPaletteRequest(BaseModel):
    """Request schema for updating color palette"""

    season: str | None = None
    best_colors: list[str] = []
    avoid_colors: list[str] = []
    undertone: str | None = None
    analyzed_at: str | None = None


# Endpoints


@router.get("/color-palette", response_model=ApiResponse)
async def get_color_palette(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """
    Get user's color palette from selfie analysis.

    Returns their personal color season, best colors, and colors to avoid.
    """
    try:
        user_id = current_user["user_id"]
        palette = user_model.get_color_palette(user_id)

        if not palette:
            return {
                "success": True,
                "data": None,
                "message": "No color palette found. Complete color analysis to set one.",
            }

        return {"success": True, "data": palette, "message": "Color palette retrieved successfully"}

    except Exception as e:
        logger.error(f"Error getting color palette: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to retrieve color palette"
        )


@router.put("/color-palette", response_model=ApiResponse)
async def update_color_palette(
    request: UpdateColorPaletteRequest, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """
    Update user's color palette.

    Typically called after completing the color analyzer tool.
    """
    # Rate limiting: 30 requests per minute per user
    user_id = current_user["user_id"]
    is_limited, remaining, reset_time = rate_limiter.is_rate_limited(
        f"profile_update:{user_id}", limit=30, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many profile update requests",
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_time)},
        )

    try:
        user_id = current_user["user_id"]

        palette = {
            "season": request.season,
            "best_colors": request.best_colors,
            "avoid_colors": request.avoid_colors,
            "undertone": request.undertone,
            "analyzed_at": request.analyzed_at,
        }

        # Use 'manual' source for API updates, 'webcam_analysis' will be set by color analyzer
        success = user_model.update_color_palette(user_id, palette, source="manual")

        if not success:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

        # Also mark onboarding step as completed (manual selection counts)
        user_model.set_color_palette_completed(user_id)

        return {"success": True, "data": palette, "message": "Color palette updated successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating color palette: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update color palette")


# --- weather location -------------------------------------------------------
#
# Replaces GPS. expo-location was removed in audit F2 (two boilerplate "Always"
# purpose strings for a permission the app never requested), and the coordinate
# cache it was meant to fill never had a writer — so this is the first time Eura
# can actually resolve weather.
#
# The stored value is read by controller/ambient_context.py on every ambient
# resolve, which is what makes it reach BOTH transports (the voice CLM and the
# text conversation route) without either of them having to pass it.


@router.get("/weather-location", response_model=ApiResponse)
async def get_weather_location(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """Return the user's stored location and its display label, or nulls if unset."""
    try:
        stored = user_model.get_weather_location_display(current_user["user_id"]) or {}
        return {
            "success": True,
            "data": {"location": stored.get("location"), "label": stored.get("label")},
            "error": None,
        }
    except Exception as e:
        logger.error(f"Error getting weather location: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to retrieve weather location"
        )


@router.put("/weather-location", response_model=ApiResponse)
async def update_weather_location(
    request: UpdateWeatherLocationRequest, current_user: dict = Depends(get_current_user)
) -> dict[str, Any]:
    """Set or clear the user's weather location.

    Persists until they edit it — there is no expiry here, unlike the 30-day
    staleness the old GPS cache carried. A typed city does not go stale.
    """
    user_id = current_user["user_id"]

    is_limited, _remaining, reset_time = rate_limiter.is_rate_limited(
        f"profile_update:{user_id}", limit=30, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many profile update requests",
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_time)},
        )

    # Length is capped rather than validated: no city or postal code is 120
    # characters, and the cap is about not storing an essay, not about deciding
    # whether the place exists.
    location = (request.location or "").strip()
    if len(location) > 120:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Location is too long",
            headers={"X-Error-Code": "WEATHER_LOCATION_TOO_LONG"},
        )

    # A label without a location would name a place we cannot resolve. The model
    # guards this too; nulling it here keeps the call site honest rather than
    # relying on a correction one layer down.
    label = ((request.label or "").strip() or None) if location else None

    try:
        updated = user_model.set_weather_location(user_id, location or None, label)
        if not updated:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

        logger.info(f"Weather location {'set' if location else 'cleared'} for user {user_id}")
        return {
            "success": True,
            # Echo the label the row will actually display, so the client does not
            # have to guess what happens when one is absent.
            "data": {"location": location or None, "label": (label or location) if location else None},
            "error": None,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating weather location: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update weather location"
        )


@router.get("/weather-location/search", response_model=ApiResponse)
async def search_weather_locations(q: str = "", current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """Cities matching `q`, best first, for the settings picker.

    Exists so the user PICKS a place rather than typing one. Typing carries
    ambiguity we cannot resolve later — about thirty US towns are called
    Springfield — so each result carries the coordinates to store, and the name
    is only ever a label.

    Authenticated to match the rest of this router; the data is public, but an
    open endpoint is a free CPU sink.
    """
    user_id = current_user["user_id"]

    is_limited, _remaining, reset_time = rate_limiter.is_rate_limited(
        f"city_search:{user_id}", limit=120, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many searches",
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_time)},
        )

    try:
        results = city_index.search(q)
        return {"success": True, "data": {"results": results}, "error": None}
    except Exception as e:
        logger.error(f"City search failed for {q!r}: {e}")
        # An empty list is a better failure than a 500 here: the sheet shows "no
        # matches" and the user can try another spelling.
        return {"success": True, "data": {"results": []}, "error": None}


# --- weather glance ---------------------------------------------------------
#
# The one place weather crosses the wire to the app. Everywhere else it is
# resolved server-side and handed straight to the coaching prompt
# (controller/ambient_context.py) — Eura uses it, she does not report it.
#
# This exists for the ambient weather glance on the live screen: a single icon in the
# top-left saying what it is like outside, which is the smallest possible way to
# show that Eura already knows. It is READ-ONLY and derives nothing new — the
# location is the one the user already picked, and the weather is the same
# Tomorrow.io call the coaching path makes, sharing its cache.
#
# ALWAYS 200 with a body, never an error status. The chip is decoration on a
# voice screen; a failed weather lookup must degrade to "show the season" or
# "show nothing", never to a red state or a retry storm. `season` is therefore
# always present — it is a pure month+hemisphere function with no upstream — and
# the weather fields are the ones that may be null.


@router.get("/weather", response_model=ApiResponse)
async def get_current_weather(current_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """Current conditions for the user's stored location, plus the calendar season."""
    user_id = current_user["user_id"]

    # Generous: the client caches and refreshes on foreground, so a normal user
    # spends a handful of calls an hour. The limit is here to stop a broken build
    # looping, not to ration ordinary use. Tomorrow.io itself is protected by the
    # service-level cache, so a burst that passes this costs nothing upstream.
    is_limited, _remaining, reset_time = rate_limiter.is_rate_limited(
        f"weather_glance:{user_id}", limit=60, window_seconds=60
    )
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many weather requests",
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset_time)},
        )

    stored: dict[str, Any] = {}
    try:
        stored = user_model.get_weather_location_display(user_id) or {}
    except Exception as e:
        # A DB hiccup costs the weather, not the response: season still resolves.
        logger.warning(f"[{user_id}] weather glance location lookup failed (non-fatal): {e}")

    location = stored.get("location")

    payload: dict[str, Any] = {
        "hasLocation": bool(location),
        "label": stored.get("label"),
        "weatherCode": None,
        "description": None,
        "temperatureF": None,
        "feelsLikeF": None,
        # Filled in below once the hemisphere is known.
        "season": None,
    }

    payload["season"] = get_current_season(_hemisphere_for(location)).get("season")

    if not location:
        return {"success": True, "data": payload, "error": None}

    try:
        weather = await get_weather(location)
    except Exception as e:
        # get_weather returns {"error": ...} rather than raising, so this is the
        # belt to that braces. Either way the client falls back to the season.
        logger.warning(f"[{user_id}] weather glance lookup failed (non-fatal): {e}")
        return {"success": True, "data": payload, "error": None}

    if weather.get("error"):
        logger.info(f"[{user_id}] weather glance unavailable: {weather['error']}")
        return {"success": True, "data": payload, "error": None}

    temp = weather.get("temperature_f")
    feels = weather.get("feels_like_f")
    payload.update(
        {
            "weatherCode": weather.get("weather_code"),
            "description": weather.get("description"),
            "temperatureF": round(temp) if temp is not None else None,
            "feelsLikeF": round(feels) if feels is not None else None,
        }
    )
    return {"success": True, "data": payload, "error": None}


def _hemisphere_for(location: str | None) -> str:
    """Southern when the stored location is a "lat,lon" south of the equator.

    Fixes the `# TODO: derive from location` in services/agent/proactive_context.py
    for this one surface. It matters more than it looks: with the hemisphere
    hardcoded north, the whole southern hemisphere sees a snowflake in January,
    which is the single most obviously-wrong thing this chip could do.

    Anything that is not a coordinate pair (rows written before the city picker
    hold a typed city name) falls back to northern, which is where the users are.
    """
    if not location:
        return "northern"
    try:
        lat_str, _lon_str = location.split(",", 1)
        return "southern" if float(lat_str) < 0 else "northern"
    except (ValueError, AttributeError):
        return "northern"
