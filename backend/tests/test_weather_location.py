"""User-set weather location — the replacement for GPS (audit F2 follow-through).

expo-location was removed because it injected two boilerplate "Always" purpose
strings into the Info.plist for a permission the app never actually requested.
It was also never wired: the coordinate cache the voice and chat paths read from
had no writer, so parse_location has always returned None in the field and Eura
has never had real weather.

A typed city or zip replaces it. Tomorrow.io accepts either directly as its
location query (research_service.py:118), so nothing downstream changes — the
only question is where the string comes from, which is what these tests pin.
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.routes import profile as profile_routes
from controller import ambient_context as ac

# --- the endpoints ----------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(profile_routes.router)

    users = MagicMock()
    users.get_weather_location.return_value = None
    users.get_weather_location_display.return_value = None
    users.set_weather_location.return_value = True
    monkeypatch.setattr(profile_routes, "user_model", users)
    monkeypatch.setattr(profile_routes, "rate_limiter", MagicMock(is_rate_limited=lambda *a, **k: (False, 30, 0)))

    from api.auth import get_current_user

    app.dependency_overrides[get_current_user] = lambda: {"user_id": "u-1", "email": "a@b.com"}
    return TestClient(app), users


def test_get_returns_null_when_unset(client):
    c, _ = client

    r = c.get("/profile/weather-location")

    assert r.status_code == 200
    assert r.json()["data"] == {"location": None, "label": None}


def test_get_returns_the_query_and_its_label(client):
    """The row displays the label; only the query is ever sent to the weather API."""
    c, users = client
    users.get_weather_location_display.return_value = {
        "location": "40.6501,-73.9496",
        "label": "Brooklyn, New York, United States",
    }

    assert c.get("/profile/weather-location").json()["data"] == {
        "location": "40.6501,-73.9496",
        "label": "Brooklyn, New York, United States",
    }


def test_put_stores_a_city(client):
    c, users = client

    r = c.put("/profile/weather-location", json={"location": "Brooklyn"})

    assert r.status_code == 200
    assert r.json()["data"] == {"location": "Brooklyn", "label": "Brooklyn"}
    users.set_weather_location.assert_called_once_with("u-1", "Brooklyn", None)


def test_put_accepts_a_zip(client):
    c, users = client

    assert c.put("/profile/weather-location", json={"location": "11201"}).status_code == 200
    users.set_weather_location.assert_called_once_with("u-1", "11201", None)


def test_whitespace_is_trimmed(client):
    c, users = client

    c.put("/profile/weather-location", json={"location": "  Brooklyn  "})

    users.set_weather_location.assert_called_once_with("u-1", "Brooklyn", None)


@pytest.mark.parametrize("value", [None, "", "   "])
def test_empty_values_clear_the_setting(client, value):
    """How "remove it" works from the settings field. Clearing puts Eura back to
    season-only coaching rather than leaving stale weather behind."""
    c, users = client

    r = c.put("/profile/weather-location", json={"location": value})

    assert r.json()["data"] == {"location": None, "label": None}
    users.set_weather_location.assert_called_once_with("u-1", None, None)


def test_an_absurdly_long_value_is_rejected(client):
    c, users = client

    r = c.put("/profile/weather-location", json={"location": "x" * 121})

    assert r.status_code == 400
    assert r.headers["X-Error-Code"] == "WEATHER_LOCATION_TOO_LONG"
    users.set_weather_location.assert_not_called()


def test_a_missing_user_is_a_404(client):
    c, users = client
    users.set_weather_location.return_value = False

    assert c.put("/profile/weather-location", json={"location": "Brooklyn"}).status_code == 404


# --- resolution into ambient context ----------------------------------------


def _stub_user_model(monkeypatch, stored):
    import api.models as models

    m = MagicMock()
    m.get_weather_location.return_value = stored
    monkeypatch.setattr(models, "UserModel", lambda *a, **k: m)
    return m


def test_the_stored_setting_is_used_when_the_transport_has_none(monkeypatch):
    """The case that matters: nothing supplies lat/lon in the field, so this
    lookup is what gives Eura weather at all."""
    _stub_user_model(monkeypatch, "Brooklyn")

    assert ac._resolve_location("u-1", None) == "Brooklyn"


def test_the_transport_value_still_wins(monkeypatch):
    """Leaves room for a future GPS or per-request override to slot in ahead of
    the setting rather than fight it."""
    m = _stub_user_model(monkeypatch, "Brooklyn")

    assert ac._resolve_location("u-1", "40.7,-74.0") == "40.7,-74.0"
    m.get_weather_location.assert_not_called()


def test_no_setting_and_no_transport_resolves_to_none(monkeypatch):
    """get_weather no-ops on None; calendar_season still fires."""
    _stub_user_model(monkeypatch, None)

    assert ac._resolve_location("u-1", None) is None


def test_a_blank_stored_value_is_treated_as_unset(monkeypatch):
    _stub_user_model(monkeypatch, "")

    assert ac._resolve_location("u-1", None) is None


def test_a_database_failure_never_costs_the_turn_its_context(monkeypatch):
    import api.models as models

    def _boom(*a, **k):
        raise RuntimeError("pool exhausted")

    monkeypatch.setattr(models, "UserModel", _boom)

    assert ac._resolve_location("u-1", None) is None


def test_load_ambient_context_passes_the_resolved_location(monkeypatch):
    """End to end through the function both transports call: a stored city
    reaches get_weather even though neither route knows about the setting."""
    _stub_user_model(monkeypatch, "Brooklyn")
    seen = {}

    async def _load(user_id, location=None):
        seen["location"] = location
        return {}

    import services.agent as agent

    monkeypatch.setattr(agent, "load_proactive_context", _load)

    ctrl = MagicMock()
    ctrl.state.context = {}
    asyncio.run(ac.load_ambient_context(ctrl, "u-1", None))

    assert seen["location"] == "Brooklyn"


# --- a changed location beats the 30-minute timer ----------------------------
#
# The window exists so we do not pay a Tomorrow.io call every turn. It must not
# apply to the user editing their own setting: cached weather for the old city is
# not stale, it is WRONG, and a half-hour delay on your own edit is
# indistinguishable from the feature being broken.


def _controller_with_context(context):
    ctrl = MagicMock()
    ctrl.state.context = context
    return ctrl


def _patch_load(monkeypatch):
    """Record what load_ambient_context would resolve, without calling the tool."""
    calls = []

    async def _load(controller, user_id, location):
        calls.append(location)
        controller.state.context[ac.AMBIENT_LOCATION_KEY] = location
        controller.state.context[ac.AMBIENT_RESOLVED_KEY] = 1000.0

    monkeypatch.setattr(ac, "load_ambient_context", _load)
    return calls


def test_a_fresh_unchanged_location_still_skips(monkeypatch):
    """The whole point of the window — no weather call per turn."""
    _stub_user_model(monkeypatch, "Brooklyn")
    calls = _patch_load(monkeypatch)
    monkeypatch.setattr(ac.time, "monotonic", lambda: 1000.0)

    ctrl = _controller_with_context({ac.AMBIENT_RESOLVED_KEY: 999.0, ac.AMBIENT_LOCATION_KEY: "Brooklyn"})
    asyncio.run(ac.refresh_ambient_if_stale(ctrl, "u-1", None))

    assert calls == []


def test_a_changed_location_re_resolves_immediately(monkeypatch):
    """Saved a new city one second ago — the next turn must use it."""
    _stub_user_model(monkeypatch, "Lisbon")
    calls = _patch_load(monkeypatch)
    monkeypatch.setattr(ac.time, "monotonic", lambda: 1000.0)

    ctrl = _controller_with_context({ac.AMBIENT_RESOLVED_KEY: 999.0, ac.AMBIENT_LOCATION_KEY: "Brooklyn"})
    asyncio.run(ac.refresh_ambient_if_stale(ctrl, "u-1", None))

    assert calls == ["Lisbon"], "a changed location must beat the refresh window"


def test_clearing_the_location_also_re_resolves(monkeypatch):
    """Removing it should drop Eura back to season-only now, not in 30 minutes."""
    _stub_user_model(monkeypatch, None)
    calls = _patch_load(monkeypatch)
    monkeypatch.setattr(ac.time, "monotonic", lambda: 1000.0)

    ctrl = _controller_with_context({ac.AMBIENT_RESOLVED_KEY: 999.0, ac.AMBIENT_LOCATION_KEY: "Brooklyn"})
    asyncio.run(ac.refresh_ambient_if_stale(ctrl, "u-1", None))

    assert calls == [None]


def test_the_window_still_applies_once_past_it(monkeypatch):
    """Weather drifts over a long session, so the timer keeps its job."""
    _stub_user_model(monkeypatch, "Brooklyn")
    calls = _patch_load(monkeypatch)
    monkeypatch.setattr(ac.time, "monotonic", lambda: 999.0 + ac.AMBIENT_REFRESH_SEC + 1)

    ctrl = _controller_with_context({ac.AMBIENT_RESOLVED_KEY: 999.0, ac.AMBIENT_LOCATION_KEY: "Brooklyn"})
    asyncio.run(ac.refresh_ambient_if_stale(ctrl, "u-1", None))

    assert calls == ["Brooklyn"]


def test_load_stamps_the_location_it_used(monkeypatch):
    """The comparison is only as good as the stamp it compares against."""
    _stub_user_model(monkeypatch, "Brooklyn")

    async def _load(user_id, location=None):
        return {}

    import services.agent as agent

    monkeypatch.setattr(agent, "load_proactive_context", _load)

    ctrl = _controller_with_context({})
    asyncio.run(ac.load_ambient_context(ctrl, "u-1", None))

    assert ctrl.state.context[ac.AMBIENT_LOCATION_KEY] == "Brooklyn"
    assert ac.AMBIENT_RESOLVED_KEY in ctrl.state.context


# --- the city picker --------------------------------------------------------
#
# Typing a place name leaves ambiguity nobody can resolve later: about thirty US
# towns are called Springfield and the weather API silently picks one. The picker
# resolves it once, at selection time, by storing COORDINATES and keeping the name
# as a label. These tests pin that contract.

from services.weather import city_index  # noqa: E402


def test_search_ranks_the_intended_city_first():
    results = city_index.search("new y", limit=3)

    assert results, "expected matches for 'new y'"
    assert results[0]["label"].startswith("New York City")


def test_search_disambiguates_rather_than_guessing():
    """The whole reason the picker exists — the user chooses which Springfield."""
    labels = [r["label"] for r in city_index.search("springfield", limit=5)]

    assert len(labels) >= 3
    assert len({label for label in labels}) == len(labels), "results must be distinguishable"
    assert all(label.startswith("Springfield") for label in labels[:3])
    assert "Missouri" in labels[0]


def test_results_carry_coordinates_not_names():
    result = city_index.search("brooklyn", limit=1)[0]

    lat, _, lon = result["query"].partition(",")
    assert float(lat) and float(lon), "query must be a lat,lon pair"
    assert "Brooklyn" in result["label"]


def test_accents_are_folded_so_plain_typing_works():
    labels = [r["label"] for r in city_index.search("sao paulo", limit=3)]

    assert any("São Paulo" in label for label in labels)


def test_a_too_short_query_returns_nothing():
    """Below two characters the ranking is meaningless — do not pretend."""
    assert city_index.search("b") == []
    assert city_index.search("") == []


def test_labels_name_the_region_that_makes_them_distinct():
    result = city_index.search("springfield", limit=1)[0]

    parts = result["label"].split(", ")
    assert len(parts) >= 3, f"expected city, region, country — got {result['label']!r}"


def test_search_endpoint_returns_results(client):
    c, _ = client

    r = c.get("/profile/weather-location/search", params={"q": "brooklyn"})

    assert r.status_code == 200
    results = r.json()["data"]["results"]
    assert results and "Brooklyn" in results[0]["label"]
    assert "," in results[0]["query"]


def test_search_endpoint_is_quiet_on_a_short_query(client):
    c, _ = client

    r = c.get("/profile/weather-location/search", params={"q": "b"})

    assert r.status_code == 200
    assert r.json()["data"]["results"] == []


def test_a_picked_city_stores_coordinates_and_label(client):
    c, users = client

    r = c.put(
        "/profile/weather-location",
        json={"location": "40.6501,-73.9496", "label": "Brooklyn, New York, United States"},
    )

    assert r.status_code == 200
    users.set_weather_location.assert_called_once_with("u-1", "40.6501,-73.9496", "Brooklyn, New York, United States")
    assert r.json()["data"]["label"] == "Brooklyn, New York, United States"


def test_clearing_drops_the_label_too(client):
    """A label with no location would display a place we cannot resolve."""
    c, users = client

    r = c.put("/profile/weather-location", json={"location": None, "label": "Brooklyn"})

    assert r.json()["data"] == {"location": None, "label": None}
    users.set_weather_location.assert_called_once_with("u-1", None, None)


CREDIT_TEXT = "City data © GeoNames, CC BY 4.0"


def test_the_geonames_attribution_is_present_in_the_app():
    """CC BY 4.0 makes attribution a CONDITION of using the city data, so this is
    a licence check, not a style check. If the credit is deleted while the index
    is still shipped, we are in breach — fail loudly rather than quietly."""
    row = Path(__file__).parent.parent.parent / "frontend" / "src" / "components" / "profile" / "WeatherLocationRow.tsx"
    if not row.exists():  # backend-only checkout
        pytest.skip("frontend not present in this checkout")

    source = row.read_text(encoding="utf-8")

    # Strip comments first. An earlier version of this test passed on the
    # explanatory comment ABOVE the credit while the rendered string had been
    # deleted — which is precisely the state it exists to catch. Only text the
    # user can actually see counts as attribution.
    without_block_comments = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    visible = re.sub(r"^\s*//.*$", "", without_block_comments, flags=re.M)

    assert CREDIT_TEXT in visible, (
        f"the rendered GeoNames credit ({CREDIT_TEXT!r}) is missing from the picker — "
        "CC BY 4.0 makes it a condition of shipping the city index"
    )


def test_the_data_file_carries_its_own_provenance():
    """Second copy of the attribution, so it survives the file being moved or
    copied out of the repo."""
    import gzip
    import json

    with gzip.open(city_index.DATA_PATH, "rt", encoding="utf-8") as fh:
        payload = json.load(fh)

    assert "GeoNames" in payload["_source"]
    assert "CC BY 4.0" in payload["_license"]
