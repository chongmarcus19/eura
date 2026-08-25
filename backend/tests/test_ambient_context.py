"""Unit coverage for the shared session-init ambient-context module
(controller/ambient_context.py) — used by BOTH the voice door (api/routes/hume.py)
and the text door (api/routes/conversation.py). Board #319 item 6 + both-paths.

Exercises the three seams:
  - parse_location   : lat/lon params -> "lat,lon" string, graceful None
  - load_ambient_context : load_proactive_context -> calendar_season + a flattened
                          weather string in state.context; silent + non-fatal; stamps
                          a refresh timestamp
  - refresh_ambient_if_stale : resolve on first turn, re-resolve only past the window

load_proactive_context is stubbed (the real one hits Tomorrow.io); the module imports
it lazily from services.agent, so we monkeypatch the module attribute.
"""

import asyncio
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import services.agent as agent_module
from controller import ambient_context as ac

# Default context mirrors controller.session_state.SessionState.context.
_DEFAULT_CONTEXT = {"occasion": "casual", "calendar_season": "current", "weather": "mild", "location": "home"}


class _FakeState:
    def __init__(self):
        self.context = dict(_DEFAULT_CONTEXT)


class _FakeController:
    def __init__(self):
        self.state = _FakeState()


def _stub_load(monkeypatch, result=None, raises=None):
    async def _fake(user_id, location=None):
        if raises is not None:
            raise raises
        return result if isinstance(result, dict) else {}

    monkeypatch.setattr(agent_module, "load_proactive_context", _fake)


# --------------------------------------------------------------------------- #
# parse_location
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "params,expected",
    [
        ({"lat": "40.7128", "lon": "-74.006"}, "40.7128,-74.006"),
        ({"lat": "0", "lon": "0"}, "0.0,0.0"),  # equator/prime-meridian is valid, not falsy-dropped
        ({"lat": "40.7"}, None),  # lon missing
        ({"lon": "-74.0"}, None),  # lat missing
        ({}, None),  # neither
        ({"lat": "abc", "lon": "1.0"}, None),  # non-float
        ({"lat": "", "lon": ""}, None),  # empty strings degrade, never raise
    ],
)
def test_parse_location(params, expected):
    assert ac.parse_location(params) == expected


# --------------------------------------------------------------------------- #
# load_ambient_context — weather flattening
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "weather_block,expected_weather",
    [
        ({"description": "light rain", "temperature_f": 52.4}, "52°F, light rain"),
        ({"description": "clear"}, "clear"),  # temp omitted
        ({"temperature_f": 48.6}, "49°F"),  # description omitted (rounds)
        ({"error": "Weather API not configured"}, "mild"),  # error -> untouched default
        ({}, "mild"),  # empty -> untouched default
    ],
)
async def test_ambient_weather_flatten(monkeypatch, weather_block, expected_weather):
    _stub_load(monkeypatch, {"current_season": {"season": "late_fall"}, "weather": weather_block})
    ctrl = _FakeController()
    await ac.load_ambient_context(ctrl, "u1", "40,-74")
    assert ctrl.state.context["weather"] == expected_weather
    assert ctrl.state.context["calendar_season"] == "late_fall"
    assert ac.AMBIENT_RESOLVED_KEY in ctrl.state.context  # success stamps the timestamp


async def test_ambient_no_season_leaves_default(monkeypatch):
    _stub_load(monkeypatch, {"current_season": {}, "weather": {"description": "sunny"}})
    ctrl = _FakeController()
    await ac.load_ambient_context(ctrl, "u1", "40,-74")
    assert ctrl.state.context["calendar_season"] == "current"  # unchanged default
    assert ctrl.state.context["weather"] == "sunny"


async def test_ambient_provider_exception_is_nonfatal(monkeypatch):
    _stub_load(monkeypatch, raises=RuntimeError("tomorrow.io down"))
    ctrl = _FakeController()
    await ac.load_ambient_context(ctrl, "u1", "40,-74")  # must not raise
    # Defaults intact, and NO timestamp stamped -> the next turn retries immediately.
    assert ctrl.state.context["calendar_season"] == "current"
    assert ctrl.state.context["weather"] == "mild"
    assert ac.AMBIENT_RESOLVED_KEY not in ctrl.state.context


async def test_ambient_no_location_season_only(monkeypatch):
    # load_proactive_context with no location returns just current_season.
    _stub_load(monkeypatch, {"current_season": {"season": "winter"}})
    ctrl = _FakeController()
    await ac.load_ambient_context(ctrl, "u1", None)
    assert ctrl.state.context["calendar_season"] == "winter"
    assert ctrl.state.context["weather"] == "mild"  # no weather without location


# --------------------------------------------------------------------------- #
# refresh_ambient_if_stale — the 30-min window
# --------------------------------------------------------------------------- #
async def test_refresh_resolves_on_fresh_controller(monkeypatch):
    _stub_load(monkeypatch, {"current_season": {"season": "spring"}})
    ctrl = _FakeController()  # no timestamp yet
    await ac.refresh_ambient_if_stale(ctrl, "u1", None)
    assert ctrl.state.context["calendar_season"] == "spring"


async def test_refresh_skips_within_window(monkeypatch):
    _stub_load(monkeypatch, {"current_season": {"season": "spring"}})
    ctrl = _FakeController()
    ctrl.state.context[ac.AMBIENT_RESOLVED_KEY] = time.monotonic()  # fresh
    await ac.refresh_ambient_if_stale(ctrl, "u1", None)
    # Not re-resolved: calendar_season stays at the default, not "spring".
    assert ctrl.state.context["calendar_season"] == "current"


async def test_refresh_reresolves_past_window(monkeypatch):
    _stub_load(monkeypatch, {"current_season": {"season": "summer"}})
    ctrl = _FakeController()
    ctrl.state.context[ac.AMBIENT_RESOLVED_KEY] = time.monotonic() - (ac.AMBIENT_REFRESH_SEC + 1)
    await ac.refresh_ambient_if_stale(ctrl, "u1", None)
    assert ctrl.state.context["calendar_season"] == "summer"


# --------------------------------------------------------------------------- #
# refresh_ambient_if_stale_budgeted — the 1.5s ceiling both doors share
# --------------------------------------------------------------------------- #
async def test_a_slow_upstream_is_abandoned_at_the_budget(monkeypatch):
    """The weather call underneath carries its own 10s httpx timeout, so an unbudgeted
    await is ten seconds of silence on the first turn of a session. The voice door has
    had this ceiling since board #319; the text door awaited bare until 2026-08-25."""

    async def _hang(user_id, location=None):
        await asyncio.sleep(30)

    monkeypatch.setattr(agent_module, "load_proactive_context", _hang)
    monkeypatch.setattr(ac, "AMBIENT_BUDGET_SEC", 0.05)
    ctrl = _FakeController()

    t0 = time.monotonic()
    await ac.refresh_ambient_if_stale_budgeted(ctrl, "u1", "40,-74", log_tag="conv-1")
    elapsed = time.monotonic() - t0

    assert elapsed < 1.0, f"budget not enforced ({elapsed:.2f}s)"
    # Defaults survive — a timeout lands where a failure already lands.
    assert ctrl.state.context["weather"] == "mild"
    assert ctrl.state.context["calendar_season"] == "current"


async def test_a_timed_out_refresh_does_not_mark_the_session_fresh(monkeypatch):
    """CANCELLATION SAFETY, and it is load-bearing rather than incidental.

    wait_for cancels the inner coroutine. If load_ambient_context stamped
    AMBIENT_RESOLVED_KEY before it finished, a timed-out refresh would mark the session
    resolved while holding only defaults — and every later turn would skip the refresh
    too, turning a 1.5s budget into a session-long ambient outage. The stamp is written
    LAST for exactly this reason; this test is what keeps it there."""

    async def _hang(user_id, location=None):
        await asyncio.sleep(30)

    monkeypatch.setattr(agent_module, "load_proactive_context", _hang)
    monkeypatch.setattr(ac, "AMBIENT_BUDGET_SEC", 0.05)
    ctrl = _FakeController()

    await ac.refresh_ambient_if_stale_budgeted(ctrl, "u1", "40,-74")
    assert ac.AMBIENT_RESOLVED_KEY not in ctrl.state.context, "a cancelled refresh marked the session fresh"

    # ...and the very next turn really does try again.
    _stub_load(monkeypatch, {"current_season": {"season": "spring"}})
    await ac.refresh_ambient_if_stale_budgeted(ctrl, "u1", "40,-74")
    assert ctrl.state.context["calendar_season"] == "spring"


async def test_the_budget_never_raises_into_the_turn(monkeypatch):
    """Contract: ambient context is a silent enhancement, not a gate. A caller that
    awaits this bare must never see an exception — including TimeoutError, which on
    Python 3.10 is NOT the same object as asyncio.TimeoutError."""

    async def _hang(user_id, location=None):
        await asyncio.sleep(30)

    monkeypatch.setattr(agent_module, "load_proactive_context", _hang)
    monkeypatch.setattr(ac, "AMBIENT_BUDGET_SEC", 0.05)
    await ac.refresh_ambient_if_stale_budgeted(_FakeController(), "u1", "40,-74")  # must not raise


def test_both_doors_read_one_budget():
    """hume.py used to declare its own copy of this constant. Two definitions of a
    number that must agree is how the two doors quietly stop agreeing."""
    from api.routes import hume

    assert hume.AMBIENT_BUDGET_SEC is ac.AMBIENT_BUDGET_SEC
