"""Convergence — the ambient SEASON lever into the mart feed.

The feed selection ignored the ambient season signal that coaching's ambient context already uses
(#354/#355 wired weather+calendar_season to COACHING only). This wires the same hemisphere+month
signal into need-gen: `build_mart` (the one construction point both the app REST door and the
mart_mcp door share, §6) stamps `calendar_season` onto the profile, and `build_generation_prompt`
renders a SOFT seasonal lean. Lever/pipe only — a prompt hint, not a hard filter or a score.
"""

from __future__ import annotations

from services.mart.harness.need_generator import build_generation_prompt


def test_season_less_profile_prompt_is_byte_identical():
    # No calendar_season -> no SEASON line, so pre-existing prompts / frozen fixtures are untouched.
    p = {"gender": "men", "taste_identity": "old money"}
    assert "SEASON" not in build_generation_prompt(p)


def test_season_line_renders_when_present():
    p = {"gender": "men", "taste_identity": "old money", "calendar_season": "late_fall"}
    out = build_generation_prompt(p)
    assert "SEASON (soft" in out
    assert "late fall" in out  # underscores humanized


def test_unknown_or_blank_season_renders_no_line():
    for bad in ("unknown", "", "   ", None, 123):
        p = {"gender": "men", "calendar_season": bad}
        assert "SEASON" not in build_generation_prompt(p), f"bad season {bad!r} must not render"


def test_build_mart_stamps_calendar_season_for_both_doors():
    # build_mart is the shared construction point -> the app REST feed and the mart_mcp feed both
    # get the season stamped here, so they cannot diverge.
    from services.mart.mart_factory import build_mart

    mart = build_mart({"gender": "men", "taste_identity": "streetwear"}, looks=[])
    season = mart.profile.get("calendar_season")
    assert isinstance(season, str) and season and season != "unknown"


def test_build_mart_does_not_override_a_preset_season():
    # An MCP scenario (or a test) that pre-sets calendar_season keeps control — the live resolver
    # only fills an ABSENT key, so a fixed-season feed stays reproducible.
    from services.mart.mart_factory import build_mart

    mart = build_mart(
        {"gender": "men", "taste_identity": "streetwear", "calendar_season": "winter"}, looks=[]
    )
    assert mart.profile["calendar_season"] == "winter"


def test_preset_season_flows_through_effective_profile_to_the_prompt():
    # calendar_season must survive effective_profile()'s ledger projection and reach the prompt.
    from services.mart.mart_factory import build_mart

    mart = build_mart(
        {"gender": "men", "taste_identity": "streetwear", "calendar_season": "summer"}, looks=[]
    )
    prompt = build_generation_prompt(mart.effective_profile())
    assert "it is currently summer" in prompt
