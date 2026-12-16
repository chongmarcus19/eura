"""Session-init ambient context (weather + calendar_season), shared by BOTH coaching
entry points — the voice path (api/routes/hume.py CLM) and the text path
(api/routes/conversation.py). Board #319 item 6 + follow-up (both-paths).

load_proactive_context had no production caller, so the authored cold-weather /
seasonal coaching rules never fired: the readers (eura_controller.py outfit scoring +
coaching prompt, rating_handlers) only ever saw the static state.context defaults
("weather":"mild", "calendar_season":"current"). These functions are the missing
writer, resolved once at session init and refreshed on long sessions, and MUST be the
single implementation both doors call so voice and text behave identically.

Never raises — ambient context is a silent enhancement ("Eura was thinking about you"),
not a gate. The live weather API is never called inside build_generation_prompt (that
must stay a pure cache key); resolution happens here, before the turn is processed.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time

logger = logging.getLogger(__name__)

# Weather is per-session with refresh (CD #322 / #314): resolve once at session init,
# re-resolve if the session runs longer than this. calendar_season is a pure
# hemisphere+month function so a stale-refresh is cheap; the API cost is get_weather.
AMBIENT_REFRESH_SEC = 30 * 60
AMBIENT_RESOLVED_KEY = "_ambient_resolved_monotonic"

# The location the LAST resolve actually used. The 30-minute window above is about
# not paying a Tomorrow.io call every turn — weather drifts slowly, so re-resolving
# per turn would be waste. A LOCATION CHANGE is different: the cached weather is not
# stale, it is WRONG, and waiting up to half an hour for the user's own edit to take
# effect is indistinguishable from the setting being broken. So the gate compares
# this and re-resolves immediately when it moves, independently of the timer.
AMBIENT_LOCATION_KEY = "_ambient_resolved_location"

# How long a turn will wait for ambient context before proceeding without it.
#
# LIVES HERE, not on either door. The weather call underneath carries its own 10s httpx
# timeout, so an unbudgeted await is ten seconds of silence on the first turn of a
# session — before Eura has begun to think. The voice door has had this budget since
# board #319; the text door awaited bare until 2026-08-25. One definition, because two
# copies of a number that must agree is how the two doors quietly stop agreeing.
AMBIENT_BUDGET_SEC = float(os.getenv("AMBIENT_BUDGET_SEC", "1.5"))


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


def _resolve_location(user_id: str, location: str | None) -> str | None:
    """Decide what to hand get_weather: the transport's location, else the city or
    zip the user set in settings.

    WHY THIS LIVES HERE and not in either route. refresh_ambient_if_stale is called
    from two places — api/routes/conversation.py for text and api/routes/hume.py for
    voice — and resolving in this one function means the stored setting reaches both
    without either transport knowing about it. hume.py is the production CLM endpoint
    and is deliberately not touched.

    The transport's own value still wins when present, so a future GPS or
    per-request override slots in ahead of the setting rather than fighting it. In
    practice nothing supplies one today: expo-location was removed in audit F2, and
    the coordinate cache the phone reads from never had a writer, so &lat=&lon= has
    never been appended in the field. This lookup is what gives Eura weather at all.

    Tomorrow.io accepts a city name or a postal code directly as its location query
    (services/research/research_service.py:118), so a stored "Brooklyn" or "11201"
    needs no geocoding and no format change downstream.

    Never raises: a DB hiccup here must not cost the turn its ambient context.
    """
    if location:
        return location

    try:
        from api.models import UserModel

        stored = UserModel().get_weather_location(user_id)
    except Exception as e:
        logger.warning(f"[{user_id}] weather-location lookup failed (non-fatal): {e}")
        return None

    return stored or None


async def load_ambient_context(controller, user_id: str, location: str | None) -> None:
    """Fire proactive ambient context and write it into controller.state.context.

    Writes calendar_season (canonical key per CD #322) + a flattened weather string.
    Silent + non-fatal — a failure leaves the existing defaults in place. Stamps a
    monotonic timestamp so refresh_ambient_if_stale can re-resolve on long sessions.

    - load_proactive_context returns raw tool dicts under "weather" / "current_season";
      the readers expect short STRINGS, so we flatten here ("52°F, light rain").
    - location is whatever the transport supplied — historically a "lat,lon" string
      from the CLM query params, in practice always None (see _resolve_location).
      With nothing resolvable, get_weather no-ops and only calendar_season fires.
    """
    try:
        from services.agent import load_proactive_context

        resolved_location = _resolve_location(user_id, location)
        ambient = await load_proactive_context(user_id, location=resolved_location)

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

        # Both stamps written LAST, after the weather/season writes — see
        # refresh_ambient_if_stale_budgeted on why a cancelled refresh must not
        # look fresh.
        controller.state.context[AMBIENT_LOCATION_KEY] = resolved_location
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

    ALSO re-resolves the moment the user's location changes, whatever the timer says.
    The alternative — invalidating from the settings route — would have to reach into
    two separate controller registries (conversation.py's TTLCache and hume.py's dict),
    coupling a settings write to both transports and to a protected file, and it would
    still miss under more than one worker process. Comparing here is correct under any
    topology.
    """
    resolved = _resolve_location(user_id, location)

    last = controller.state.context.get(AMBIENT_RESOLVED_KEY)
    within_window = last is not None and (time.monotonic() - last) <= AMBIENT_REFRESH_SEC

    # A changed location beats the timer. Resolving it costs one indexed lookup on
    # users, which is nothing beside the LLM call this turn is already making, and it
    # is what makes "save a new city" take effect on the very next thing Eura says
    # rather than up to thirty minutes later.
    if within_window and resolved == controller.state.context.get(AMBIENT_LOCATION_KEY):
        return

    await load_ambient_context(controller, user_id, resolved)


async def refresh_ambient_if_stale_budgeted(
    controller, user_id: str, location: str | None, *, log_tag: str = ""
) -> None:
    """`refresh_ambient_if_stale` under AMBIENT_BUDGET_SEC. Never raises.

    The budget is safe because of this module's contract: ambient context "never raises
    — a silent enhancement, not a gate", so a timeout lands in exactly the state a
    failure already lands in (defaults stay, the turn proceeds). It re-resolves every
    AMBIENT_REFRESH_SEC anyway, so a skipped resolve self-heals.

    CANCELLATION-SAFE, and that is load-bearing rather than incidental. `wait_for`
    cancels the inner coroutine, so if `load_ambient_context` stamped
    AMBIENT_RESOLVED_KEY before it finished, a timed-out refresh would mark the session
    fresh while holding only defaults — and every later turn would skip the refresh too,
    turning a 1.5s budget into a session-long outage. It writes the stamp LAST (after
    the weather and season writes), so a cancelled refresh leaves it unset and the next
    turn re-resolves. The test asserts that, not just the timeout.

    `except (asyncio.TimeoutError, TimeoutError)`: the two are the same object on 3.11+
    but NOT below, and pyproject's UP017 ignore says at least one deployment target has
    run 3.10. The tuple costs nothing and removes the interpreter assumption.
    """
    try:
        await asyncio.wait_for(
            refresh_ambient_if_stale(controller, user_id, location),
            timeout=AMBIENT_BUDGET_SEC,
        )
    # UP041 is suppressed rather than obeyed: ruff reads target-version = "py311", where
    # the two ARE the same object, but pyproject's own UP017 ignore says "EC2 runs 3.10".
    # Those two lines contradict each other and this is not the change that resolves it.
    except (asyncio.TimeoutError, TimeoutError):  # noqa: UP041
        logger.warning(f"[{log_tag or user_id}] Ambient context exceeded {AMBIENT_BUDGET_SEC}s — proceeding without it")
