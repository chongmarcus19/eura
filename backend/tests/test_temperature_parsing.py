"""Weather-string temperature parsing (board #530 item 2).

The bug: extract_temperature_f required a FAHRENHEIT unit token, so "9C and windy" parsed as no
temperature at all. The ambient producer always writes Fahrenheit, so the resolved path was fine —
but `weather` is ALSO free text a caller passes straight through (rating_handlers reads
`params.get("weather", ...)`), which the MMS and harness paths do. A Celsius string therefore
DISABLED every cold-weather rule silently rather than failing loudly, which is the worst shape a
prompt-gate bug can take: nothing errors, she just stops mentioning a coat.

The deliberate NON-fix is as important as the fix. Descriptive words ("mild", "cold") now have a
representative temperature available via weather_band_f, but that is NOT wired into the 16.1 tier,
because "what temperature is cold" IS the cold-weather threshold question CD deferred to Marcus and
Wahab at #530. A guess must not be able to trip a tier that exists to guarantee behaviour.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.coaching_keywords import (  # noqa: E402
    extract_temperature_f,
    resolve_temperature_f,
    weather_band_f,
)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("58°F, clear", 58),  # the rendered ambient form
        ("58F", 58),
        ("42 degrees", 42),
        ("-5°F", -5),
        ("0°F", 0),
    ],
)
def test_fahrenheit_still_parses_exactly_as_before(text, expected):
    """The regression guard. Celsius support must not disturb the path that actually runs in prod."""
    assert extract_temperature_f(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("9C and windy", 48),  # THE reported case
        ("9°C", 48),
        ("0C", 32),
        ("-10°C", 14),
        ("21 celsius", 70),
        ("100C", 212),
    ],
)
def test_celsius_now_parses_and_converts(text, expected):
    assert extract_temperature_f(text) == expected


def test_fahrenheit_wins_when_both_units_could_match():
    """ "9°F" must never be read as Celsius. F is tried first for exactly this reason — misreading a
    freezing reading as 48°F would suppress the coat on the coldest turns."""
    assert extract_temperature_f("9°F") == 9
    assert extract_temperature_f("30F, feels like 0C") == 30


@pytest.mark.parametrize("text", ["mild", "cold", "sunny", "", None, "a 32 inch waist", "size 10"])
def test_no_temperature_still_means_none(text):
    """A bare number must not false-match — the unit token is required. "a 32 inch waist" reading as
    32°F would put her in a parka indoors."""
    assert extract_temperature_f(text) is None


# --- the descriptive band: available, deliberately not authoritative ---------


@pytest.mark.parametrize(
    "text,expected",
    [("mild", 68), ("cold", 47), ("freezing and snowy", 30), ("hot", 88), ("chilly out", 52)],
)
def test_descriptive_words_get_a_representative_temperature(text, expected):
    assert weather_band_f(text) == expected


def test_a_vague_word_never_reaches_the_most_aggressive_tier():
    """ "cold" maps INSIDE the 45-49 band, not below 45 where the scarf/gloves/beanie prescription
    lives. That tier exists because warmth accessories went 0/4 across Round 6 cold scenes — it is a
    fix for a MEASURED failure, and a vocabulary word should not be able to trigger it."""
    assert weather_band_f("cold") >= 45
    assert weather_band_f("freezing") < 45, "an unambiguous word may still reach it"


@pytest.mark.parametrize("text", ["sunny", "windy", "raining", "", None])
def test_a_non_temperature_word_yields_no_band(text):
    """ "sunny" says nothing about temperature. Inventing one would be worse than saying nothing."""
    assert weather_band_f(text) is None


# --- the source tag, which is the whole point of resolve_temperature_f -------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("58°F, clear", (58, "measured")),
        ("9C and windy", (48, "measured")),
        ("mild", (68, "descriptive")),
        ("cold", (47, "descriptive")),
        ("sunny", (None, "unknown")),
        ("", (None, "unknown")),
    ],
)
def test_resolve_reports_where_the_number_came_from(text, expected):
    """A caller holding a GUARANTEE can require "measured"; a caller wanting a hint takes either.
    Collapsing both into a bare int is how thresholds end up firing on vocabulary."""
    assert resolve_temperature_f(text) == expected


def test_a_real_reading_always_beats_a_word_in_the_same_string():
    """ "cold, 58°F" is 58 measured, not 47 descriptive. The measurement is the fact; the word is
    someone's impression of it."""
    assert resolve_temperature_f("cold, 58°F") == (58, "measured")


# --- the end-to-end consequence, and the deliberate non-fix ------------------


def _fires(weather: str):
    import controller.eura_persona as ep

    p = ep.get_system_prompt(
        "rating", "text", coaching_context={"transcript": "how does this look", "modality": "text", "weather": weather}
    )
    return "WEATHER NOTE" in p, "scarf, gloves" in p


def test_the_16_1_weather_rule_now_fires_on_a_celsius_string():
    """The bug, at the surface that was broken. Before this fix "9C and windy" produced no tier and
    she said nothing about a layer."""
    fired, _ = _fires("9C and windy")
    assert fired


def test_a_descriptive_string_still_does_NOT_fire_the_tier():
    """THE DELIBERATE NON-FIX, pinned so nobody "completes" it by accident. Wiring weather_band_f
    into the tier would let the word "cold" trigger a guarantee, and where the tiers sit given what
    he is already wearing is the founder-tuning question CD deferred at #530. The parser is
    plumbing; the threshold is a product decision."""
    fired, _ = _fires("mild")
    assert not fired, "a descriptive word must not drive the deterministic tier without a ruling"


def test_fahrenheit_tiers_are_untouched():
    fired_cold, accessories = _fires("40°F")
    assert fired_cold and accessories, "the sub-45 accessory prescription must be intact"
    fired_mild, acc_mild = _fires("58F")
    assert fired_mild and not acc_mild


# --- board #530 item 3: THE ROOM's setting facts ------------------------------


def test_the_allowlist_admits_setting_and_excludes_identity():
    """known_facts is a blob distillation keeps adding keys to. THE ROOM gets an ALLOWLIST, so a new
    key cannot widen the diet by accident — and body_notes in particular is about his BODY, which
    the reasoner is forbidden to judge at all."""
    from controller.handlers.rating_handlers import _setting_facts

    kf = {
        "name": "Marcus",
        "pronouns": "he/him",
        "occupation": "software engineer",
        "body_notes": "prefers relaxed through the chest",
        "location": "Brooklyn",
        "relationship_status": "single",
    }
    got = _setting_facts(kf)
    assert got == {"occupation": "software engineer", "location": "Brooklyn"}
    for leaked in ("name", "pronouns", "body_notes", "relationship_status"):
        assert leaked not in got


@pytest.mark.parametrize("kf", [None, {}, {"occupation": ""}, {"occupation": "   "}, {"unrelated": "x"}])
def test_nothing_worth_saying_renders_nothing(kf):
    """An empty section must be ABSENT, not an empty header. A "(none on file)" line invites the
    model to remark on the absence — the same reasoning the advisor block already documents."""
    from controller.handlers.rating_handlers import _setting_facts
    from services.reasoner.prompts import _setting_facts_section

    assert _setting_facts(kf) == {}
    assert _setting_facts_section(_setting_facts(kf)) == ""


def test_the_facts_reach_the_room_and_carry_the_do_not_ask_instruction():
    from services.reasoner.prompts import build_situation_prompt

    _, user = build_situation_prompt({"garments": []}, "the office", "58F", None, {"occupation": "software engineer"})
    assert "software engineer" in user
    assert "do NOT ask again" in user


def test_the_room_is_told_an_occupation_is_a_room_not_a_taste():
    """The failure mode this guards: reading "construction" as "he likes workwear". Occupation tells
    THE ROOM what the setting expects; his taste is another stage's job entirely."""
    from services.reasoner.prompts import SITUATION_SYSTEM

    assert "never about his taste" in SITUATION_SYSTEM
    assert "workplace formality" in SITUATION_SYSTEM  # the ONE question, when it genuinely doesn't know


def test_setting_facts_are_situation_only():
    """Same invariant as situational_context: THE READ stays taste-blind and THE TASTE owns taste, so
    a setting fact must not appear in either prompt. If it did, occupation would start moving the
    garment verdict."""
    import services.reasoner.schema as RS
    from services.reasoner.prompts import build_fit_prompt, build_verdict_prompt

    subject = RS.SubjectBlock(
        subject_type="worn_outfit",
        provenance="camera",
        occasion="the office",
        setting_facts={"occupation": "software engineer"},
    )
    _, verdict_user = build_verdict_prompt(subject, {"garments": [], "palette": [], "framing": {}}, "")
    assert "software engineer" not in verdict_user

    _, fit_user = build_fit_prompt(
        {"direction_read": "d", "breaks": [], "mechanics": {}}, closet_matches=[], taste_identity_text="old money"
    )
    assert "software engineer" not in fit_user
