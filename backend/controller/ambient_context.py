"""Session-init ambient context (weather + calendar_season), shared by BOTH coaching
entry points — the voice path (api/routes/hume.py CLM) and the text path
(api/routes/conversation.py). Board #319 item 6 + follow-up (both-paths).

load_proactive_context had no production caller, so the authored cold-weather /
seasonal coaching rules never fired: the readers (mira_controller.py outfit scoring +
coaching prompt, rating_handlers) only ever saw the static state.context defaults
("weather":"mild", "calendar_season":"current"). These functions are the missing
writer, resolved once at session init and refreshed on long sessions, and MUST be the
single implementation both doors call so voice and text behave identically.

Never raises — ambient context is a silent enhancement ("Eura was thinking about you"),
not a gate. The live weather API is never called inside build_generation_prompt (that
must stay a pure cache key); resolution happens here, before the turn is processed.
"""

from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

# Weather is per-session with refresh (CD #322 / #314): resolve once at session init,
# re-resolve if the session runs longer than this. calendar_season is a pure
# hemisphere+month function so a stale-refresh is cheap; the API cost is get_weather.
AMBIENT_REFRESH_SEC = 30 * 60
AMBIENT_RESOLVED_KEY = "_ambient_resolved_monotonic"


def parse_location(query_params) -> str | None:
    """Build a "lat,lon" location string from a params-like mapping (e.g. the CLM
    request query params, where the frontend appends lat / lon from useEuraLocation).

    Graceful: missing or non-float params -> None, which makes get_weather a no-op
    (calendar_season still fires from hemisphere + month). Tomorrow.io accepts a
    "lat,lon" location string, so no downstream signature change.
    """
    lat = query_params.get("lat")
    lon = query_params.get("lon")
    if lat is None or lon is None:
        return None
    try:
        return f"{float(lat)},{float(lon)}"
    except (TypeError, ValueError):
        return None


async def load_ambient_context(controller, user_id: str, location: str | None) -> None:
    """Fire proactive ambient context and write it into controller.state.context.

    Writes calendar_season (canonical key per CD #322) + a flattened weather string.
    Silent + non-fatal — a failure leaves the existing defaults in place. Stamps a
    monotonic timestamp so refresh_ambient_if_stale can re-resolve on long sessions.

    - load_proactive_context returns raw tool dicts under "weather" / "current_season";
      the readers expect short STRINGS, so we flatten here ("52°F, light rain").
    - location is a "lat,lon" string (or None). With None, get_weather no-ops and only
      calendar_season fires.
    """
    try:
        from services.agent import load_proactive_context

        ambient = await load_proactive_context(user_id, location=location)

        season_block = ambient.get("current_season") or {}
        season = season_block.get("season") if isinstance(season_block, dict) else None
        if season:
            controller.state.context["calendar_season"] = season

        weather_block = ambient.get("weather") or {}
        if isinstance(weather_block, dict) and not weather_block.get("error"):
            desc = weather_block.get("description")
            temp = weather_block.get("temperature_f")
            if temp is not None and desc:
                controller.state.context["weather"] = f"{round(temp)}°F, {desc}"
            elif desc:
                controller.state.context["weather"] = desc
            elif temp is not None:
                controller.state.context["weather"] = f"{round(temp)}°F"

        controller.state.context[AMBIENT_RESOLVED_KEY] = time.monotonic()
        logger.info(
            f"[{user_id}] proactive ambient context loaded: "
            f"calendar_season={controller.state.context.get('calendar_season')!r} "
            f"weather={controller.state.context.get('weather')!r}"
        )
    except Exception as e:
        logger.warning(f"[{user_id}] proactive ambient context load failed (non-fatal): {e}")


async def refresh_ambient_if_stale(controller, user_id: str, location: str | None) -> None:
    """Resolve ambient context on the first turn, and re-resolve after AMBIENT_REFRESH_SEC.

    Called on every live turn (voice + text). New controller -> no timestamp ->
    resolves. Reused controller within the window -> skips (cheap no-op). Reused past
    the window -> re-resolves (weather drifts over a long session).
    """
    last = controller.state.context.get(AMBIENT_RESOLVED_KEY)
    if last is not None and (time.monotonic() - last) <= AMBIENT_REFRESH_SEC:
        return
    await load_ambient_context(controller, user_id, location)
