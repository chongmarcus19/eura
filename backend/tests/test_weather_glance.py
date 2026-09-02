"""The ambient weather chip on the live screen — its endpoint, and the cache the
whole weather path now sits behind.

Two things are being pinned here, and the second matters more than the first.

1. GET /profile/weather never fails loudly. It is decoration on a voice screen,
   so no location, no API key, a 429 from Tomorrow.io and a dead database all
   have to come back 200 with a usable body. The season is the floor: a pure
   month + hemisphere function that cannot fail, which is what lets the chip
   degrade to a seasonal icon instead of vanishing.

2. get_weather is cached and de-duplicated. Until this chip, the only caller was
   session-init ambient context — at most twice an hour per session. The chip
   resolves on mount, on foreground and on location change, on the app's main
   screen. Uncached, that is a live Tomorrow.io call per tab switch.

The shield test is the subtle one. Ambient context runs get_weather under
asyncio.wait_for(AMBIENT_BUDGET_SEC=1.5), so the first caller routinely walks
away mid-flight. Without the shield that timeout cancels the shared task out from
under every other waiter — turning the de-duplication into a way to fail two
callers instead of one.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import profile as profile_routes
from services.research import research_service


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(profile_routes.router)

    users = MagicMock()
    users.get_weather_location_display.return_value = None
    monkeypatch.setattr(profile_routes, "user_model", users)
    monkeypatch.setattr(profile_routes, "rate_limiter", MagicMock(is_rate_limited=lambda *a, **k: (False, 60, 0)))

    from api.auth import get_current_user

    app.dependency_overrides[get_current_user] = lambda: {"user_id": "u-1", "email": "a@b.com"}
    return TestClient(app), users


@pytest.fixture(autouse=True)
def _clear_weather_cache():
    """The cache is module-level, so it leaks between tests unless cleared."""
    research_service._weather_cache.clear()
    research_service._weather_inflight.clear()
    yield
    research_service._weather_cache.clear()
    research_service._weather_inflight.clear()


def _weather(**overrides):
    base = {
        "temperature_f": 53.6,
        "feels_like_f": 47.2,
        "weather_code": 4200,
        "description": "Light Rain",
        "precipitation_probability": 70,
        "uv_index": 1,
    }
    base.update(overrides)
    return base


# --- the endpoint -----------------------------------------------------------


def test_no_location_still_returns_a_season(client):
    """The fallback path. A user who skipped the location beat gets a seasonal
    icon, not an empty corner — so the chip is never simply missing."""
    c, _ = client

    r = c.get("/profile/weather")

    assert r.status_code == 200
    data = r.json()["data"]
    assert data["hasLocation"] is False
    assert data["weatherCode"] is None
    assert data["temperatureF"] is None
    assert data["season"]  # always populated


def test_no_location_does_not_call_the_weather_api(client, monkeypatch):
    """Guards the quota: no stored city means there is nothing to ask about."""
    c, _ = client
    called = False

    async def _should_not_run(_location):
        nonlocal called
        called = True
        return _weather()

    monkeypatch.setattr(profile_routes, "get_weather", _should_not_run)
    c.get("/profile/weather")

    assert called is False


def test_happy_path_rounds_and_passes_the_code(client, monkeypatch):
    c, users = client
    users.get_weather_location_display.return_value = {
        "location": "40.6501,-73.9496",
        "label": "Brooklyn, New York, United States",
    }

    async def _fake(location):
        assert location == "40.6501,-73.9496"
        return _weather()

    monkeypatch.setattr(profile_routes, "get_weather", _fake)

    data = c.get("/profile/weather").json()["data"]

    assert data["hasLocation"] is True
    assert data["label"] == "Brooklyn, New York, United States"
    assert data["weatherCode"] == 4200
    assert data["description"] == "Light Rain"
    # Rounded, not truncated — 53.6 reads as 54 on the chip.
    assert data["temperatureF"] == 54
    assert data["feelsLikeF"] == 47


def test_weather_api_error_degrades_to_the_season(client, monkeypatch):
    """An unset API key or a 429 must not take the chip down with it."""
    c, users = client
    users.get_weather_location_display.return_value = {"location": "Brooklyn", "label": "Brooklyn"}

    async def _errors(_location):
        return {"error": "Weather API not configured"}

    monkeypatch.setattr(profile_routes, "get_weather", _errors)

    r = c.get("/profile/weather")

    assert r.status_code == 200
    data = r.json()["data"]
    assert data["weatherCode"] is None
    assert data["season"]
    # hasLocation stays true: the user HAS set one, we just could not resolve it.
    assert data["hasLocation"] is True


def test_weather_lookup_raising_does_not_500(client, monkeypatch):
    c, users = client
    users.get_weather_location_display.return_value = {"location": "Brooklyn", "label": "Brooklyn"}

    async def _raises(_location):
        raise RuntimeError("socket hung up")

    monkeypatch.setattr(profile_routes, "get_weather", _raises)

    r = c.get("/profile/weather")

    assert r.status_code == 200
    assert r.json()["data"]["season"]


def test_database_error_does_not_500(client):
    """The location lookup is the only DB read here, and losing it costs the
    weather, not the response."""
    c, users = client
    users.get_weather_location_display.side_effect = RuntimeError("pool exhausted")

    r = c.get("/profile/weather")

    assert r.status_code == 200
    assert r.json()["data"]["hasLocation"] is False
    assert r.json()["data"]["season"]


# --- hemisphere -------------------------------------------------------------


@pytest.mark.parametrize(
    "location,expected",
    [
        ("40.6501,-73.9496", "northern"),  # Brooklyn
        ("-33.8688,151.2093", "southern"),  # Sydney
        ("-0.5,36.5", "southern"),  # just south of the equator
        ("0.0,36.5", "northern"),  # on it — northern by convention
        ("Brooklyn", "northern"),  # pre-picker row, a typed name
        (None, "northern"),
        ("", "northern"),
        ("not,coords", "northern"),
    ],
)
def test_hemisphere_for(location, expected):
    """Without this, everyone south of the equator sees a snowflake in January."""
    assert profile_routes._hemisphere_for(location) == expected


def test_southern_location_gets_the_opposite_season(client, monkeypatch):
    c, users = client
    users.get_weather_location_display.return_value = {"location": "-33.8688,151.2093", "label": "Sydney"}

    async def _fake(_location):
        return _weather()

    monkeypatch.setattr(profile_routes, "get_weather", _fake)
    south = c.get("/profile/weather").json()["data"]["season"]

    users.get_weather_location_display.return_value = {"location": "40.6501,-73.9496", "label": "Brooklyn"}
    north = c.get("/profile/weather").json()["data"]["season"]

    assert south != north


# --- the cache --------------------------------------------------------------


@pytest.mark.asyncio
async def test_second_call_is_served_from_cache(monkeypatch):
    calls = []

    async def _fetch(location):
        calls.append(location)
        return _weather()

    monkeypatch.setattr(research_service, "_fetch_weather", _fetch)

    first = await research_service.get_weather("Brooklyn")
    second = await research_service.get_weather("Brooklyn")

    assert first == second
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_different_locations_are_different_keys(monkeypatch):
    calls = []

    async def _fetch(location):
        calls.append(location)
        return _weather()

    monkeypatch.setattr(research_service, "_fetch_weather", _fetch)

    await research_service.get_weather("Brooklyn")
    await research_service.get_weather("Sydney")

    assert calls == ["Brooklyn", "Sydney"]


@pytest.mark.asyncio
async def test_expired_entry_refetches(monkeypatch):
    calls = []

    async def _fetch(location):
        calls.append(location)
        return _weather()

    monkeypatch.setattr(research_service, "_fetch_weather", _fetch)
    monkeypatch.setattr(research_service, "WEATHER_CACHE_TTL_SEC", 0.0)

    await research_service.get_weather("Brooklyn")
    await research_service.get_weather("Brooklyn")

    assert len(calls) == 2


@pytest.mark.asyncio
async def test_errors_are_cached_only_briefly(monkeypatch):
    """A broken key costs one call a minute, not one per mount — but it must not
    stick for the full 15 minutes either, or a fixed key stays invisible."""
    calls = []

    async def _fetch(_location):
        calls.append(1)
        return {"error": "Weather API not configured"}

    monkeypatch.setattr(research_service, "_fetch_weather", _fetch)

    await research_service.get_weather("Brooklyn")
    await research_service.get_weather("Brooklyn")
    assert len(calls) == 1  # cached

    expires_at, _ = research_service._weather_cache["Brooklyn"]
    ttl_used = expires_at - __import__("time").monotonic()
    assert ttl_used <= research_service.WEATHER_ERROR_CACHE_TTL_SEC
    assert ttl_used < research_service.WEATHER_CACHE_TTL_SEC


@pytest.mark.asyncio
async def test_concurrent_misses_make_one_upstream_call(monkeypatch):
    """The burst the cache exists for: a cold mount with both transports and the
    chip resolving at once."""
    calls = []

    async def _fetch(location):
        calls.append(location)
        await asyncio.sleep(0.05)
        return _weather()

    monkeypatch.setattr(research_service, "_fetch_weather", _fetch)

    results = await asyncio.gather(*[research_service.get_weather("Brooklyn") for _ in range(8)])

    assert len(calls) == 1
    assert all(r == results[0] for r in results)


@pytest.mark.asyncio
async def test_a_timed_out_caller_does_not_cancel_the_others(monkeypatch):
    """Ambient context calls this under asyncio.wait_for. Without the shield, the
    first caller's 1.5s budget expiring would cancel the shared fetch and fail
    every other waiter with it."""
    calls = []

    async def _fetch(location):
        calls.append(location)
        await asyncio.sleep(0.2)
        return _weather()

    monkeypatch.setattr(research_service, "_fetch_weather", _fetch)

    patient = asyncio.ensure_future(research_service.get_weather("Brooklyn"))
    await asyncio.sleep(0)  # let it register as in-flight

    with pytest.raises((asyncio.TimeoutError, TimeoutError)):
        await asyncio.wait_for(research_service.get_weather("Brooklyn"), timeout=0.05)

    assert (await patient)["weather_code"] == 4200
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_a_timed_out_caller_does_not_strand_the_inflight_slot(monkeypatch):
    """A stranded slot would make every later call await a task that is already
    finished but never cleared — a permanent cache miss that never re-fetches."""

    async def _fetch(_location):
        await asyncio.sleep(0.05)
        return _weather()

    monkeypatch.setattr(research_service, "_fetch_weather", _fetch)

    with pytest.raises((asyncio.TimeoutError, TimeoutError)):
        await asyncio.wait_for(research_service.get_weather("Brooklyn"), timeout=0.01)

    await asyncio.sleep(0.15)  # let the shielded task finish and clean up

    assert "Brooklyn" not in research_service._weather_inflight
