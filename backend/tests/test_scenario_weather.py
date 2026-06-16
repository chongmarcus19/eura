"""Pass 4A §4A.2 — weather MOCK on the eura_mcp test harness.

Covers the two pure/IO-light seams added for the weather mock:
  - format_weather(): dict -> readable "Weather:" string, with graceful degradation.
  - _write_scenario()/read_scenario() round-trip carrying the optional `weather` field.

The send_message application (state.context["weather"] = format_weather(...)) is a one-line
wiring exercised by the build-loop harness end-to-end; not re-stubbed here.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from eura_mcp import profiles  # noqa: E402
from eura_mcp.profiles import format_weather, read_scenario  # noqa: E402


@pytest.mark.parametrize(
    "weather,expected",
    [
        ({"temp_f": 80, "condition": "clear"}, "80°F, clear"),
        ({"temp_f": 45, "condition": "rainy"}, "45°F, rainy"),
        ({"temp_f": 60}, "60°F"),  # condition omitted
        ({"condition": "windy"}, "windy"),  # temp omitted
        ({}, "unknown"),  # empty dict degrades, never renders "{}"
        ("cold and windy", "cold and windy"),  # plain string passes through
        (None, "unknown"),
        (42, "unknown"),  # non-str/dict degrades, never raises
    ],
)
def test_format_weather(weather, expected):
    assert format_weather(weather) == expected


def test_scenario_round_trip_carries_weather(tmp_path, monkeypatch):
    # Isolate the on-disk sidecar so the test never touches the real _profile_state dir.
    monkeypatch.setattr(profiles, "_STATE_DIR", tmp_path)
    uuid = "00000000-0000-0000-0000-0000000000aa"

    profiles._write_scenario(
        uuid, in_play="burgundy pants", occasion="dinner", weather={"temp_f": 80, "condition": "clear"}
    )
    out = read_scenario(uuid)

    assert out["occasion"] == "dinner"
    assert out["in_play"] == "burgundy pants"
    assert out["weather"] == {"temp_f": 80, "condition": "clear"}
    # the harness formats it at apply time into the prompt's "Weather:" line
    assert format_weather(out["weather"]) == "80°F, clear"


def test_scenario_without_weather_reads_none(tmp_path, monkeypatch):
    # Backward-compatible: occasion-only scenarios carry weather=None (unchanged behavior).
    monkeypatch.setattr(profiles, "_STATE_DIR", tmp_path)
    uuid = "00000000-0000-0000-0000-0000000000bb"

    profiles._write_scenario(uuid, in_play=None, occasion="brunch")
    out = read_scenario(uuid)

    assert out["occasion"] == "brunch"
    assert out["weather"] is None


def test_missing_sidecar_reads_none(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "_STATE_DIR", tmp_path)
    out = read_scenario("00000000-0000-0000-0000-0000000000cc")
    assert out == {"in_play": None, "occasion": None, "weather": None}
