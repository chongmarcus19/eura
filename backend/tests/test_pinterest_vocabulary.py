"""Unit tests for services/pinterest/vocabulary.py (PR B, BUG 2).

Pure functions — no DB, no network. Covers each Pinterest->coaching mapping,
the formality parser (including unparseable input -> dropped), malformed input,
the dual-write passthrough, and the DO-NOT-CARRY exclusions.
"""

from __future__ import annotations

import pytest

from services.pinterest.vocabulary import (
    NormalizedPreferences,
    normalize_pinterest_preferences,
    parse_formality_range,
)

# --------------------------------------------------------------------------- #
# Formality parser                                                            #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("casual to smart-casual", {"low": "casual", "high": "smart_casual"}),
        ("casual to formal", {"low": "casual", "high": "formal"}),
        ("smart casual", {"low": "smart_casual", "high": "smart_casual"}),
        ("Casual To Smart-Casual", {"low": "casual", "high": "smart_casual"}),
        ("business casual to business", {"low": "business_casual", "high": "business"}),
        # Reordered onto the scale so low <= high regardless of phrasing order.
        ("formal to casual", {"low": "casual", "high": "formal"}),
        ("casual through formal", {"low": "casual", "high": "formal"}),
        # Aliases.
        ("workwear", {"low": "business", "high": "business"}),
        ("everyday to dressy", {"low": "casual", "high": "formal"}),
    ],
)
def test_parse_formality_range_parses(raw, expected):
    assert parse_formality_range(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        None,
        123,
        ["casual", "formal"],  # non-str
        "anything goes",  # unknown single token
        "party vibes to casual",  # one unknown endpoint
        "casual to smart to formal",  # >2 endpoints -> ambiguous
        "vibes",  # unknown
    ],
)
def test_parse_formality_range_drops_unparseable(raw):
    # A WRONG formality range is worse than none — unparseable input is dropped.
    assert parse_formality_range(raw) is None


# --------------------------------------------------------------------------- #
# Mapping into the coaching vocabulary                                        #
# --------------------------------------------------------------------------- #

FULL_PREFS = {
    "overall_style": "casual minimalist",
    "color_palette": ["navy", "olive", "cream"],
    "style_keywords": ["clean", "understated", "modern"],
    "preferred_fits": ["relaxed", "tailored"],
    "patterns": ["solid", "striped"],
    "formality_range": "casual to smart-casual",
    "seasonal_vibe": "all seasons",
    "brands_similar_to": ["Uniqlo", "COS"],
    "aesthetic_references": ["Scandinavian minimalism", "Japanese workwear"],
    "avoid": ["neon", "heavy branding"],
    "standout_elements": ["clean lines"],
}


def test_preferred_fits_maps_to_silhouette():
    n = normalize_pinterest_preferences(FULL_PREFS)
    assert n.taste_extraction["silhouette_preferences"] == ["relaxed", "tailored"]


def test_patterns_maps_to_pattern_preferences():
    n = normalize_pinterest_preferences(FULL_PREFS)
    assert n.taste_extraction["pattern_preferences"] == ["solid", "striped"]


def test_color_palette_maps_to_color_gravitates_toward():
    n = normalize_pinterest_preferences(FULL_PREFS)
    # COLOR axis — never the style lane.
    assert n.taste_extraction["color_preferences"] == {"gravitates_toward": ["navy", "olive", "cream"]}
    assert "color_palette" not in n.taste_extraction


def test_avoid_maps_to_dislikes_attributes():
    n = normalize_pinterest_preferences(FULL_PREFS)
    assert n.taste_extraction["dislikes_constraints"] == {"attributes": ["neon", "heavy branding"]}


def test_formality_range_parsed_into_taste():
    n = normalize_pinterest_preferences(FULL_PREFS)
    assert n.taste_extraction["formality_range"] == {"low": "casual", "high": "smart_casual"}


def test_unparseable_formality_is_dropped_from_taste():
    prefs = {**FULL_PREFS, "formality_range": "anything goes"}
    n = normalize_pinterest_preferences(prefs)
    assert "formality_range" not in n.taste_extraction


# --------------------------------------------------------------------------- #
# Dual-write passthrough (keeps the coaching prompt block alive)              #
# --------------------------------------------------------------------------- #


def test_passthrough_preserves_coaching_prompt_keys():
    # eura_coaching_system.py renders overall_style, style_keywords,
    # preferred_fits, aesthetic_references, color_palette — all must survive.
    n = normalize_pinterest_preferences(FULL_PREFS)
    for key in ("overall_style", "style_keywords", "preferred_fits", "aesthetic_references", "color_palette"):
        assert key in n.style_passthrough, f"{key} must be preserved for the coaching prompt"
    assert n.style_passthrough["overall_style"] == "casual minimalist"
    assert n.style_passthrough["aesthetic_references"] == ["Scandinavian minimalism", "Japanese workwear"]


def test_passthrough_excludes_avoid_and_formality_range():
    # `avoid` is routed to dislikes_constraints; the STRING formality_range would
    # clobber the parsed {"low","high"} dict under `||` — both are excluded.
    n = normalize_pinterest_preferences(FULL_PREFS)
    assert "avoid" not in n.style_passthrough
    assert "formality_range" not in n.style_passthrough


def test_do_not_carry_keys_absent_from_coaching_lanes():
    # style_keywords / seasonal_vibe / standout_elements / brands_similar_to must
    # NOT become coaching-vocabulary style terms (they may only survive as
    # original passthrough keys).
    n = normalize_pinterest_preferences(FULL_PREFS)
    for key in ("style_keywords", "seasonal_vibe", "standout_elements", "brands_similar_to"):
        assert key not in n.taste_extraction
    # And crucially they never leak into a coaching style-term lane by another name.
    assert "silhouette_preferences" in n.taste_extraction  # sanity: mapping ran
    style_lane_values = n.taste_extraction.get("silhouette_preferences", []) + n.taste_extraction.get(
        "pattern_preferences", []
    )
    assert "understated" not in style_lane_values  # a style_keyword must not appear as a fit/pattern


def test_overall_style_is_not_a_style_term():
    # overall_style is a taste ANCHOR — it must not be asserted as a coaching
    # style preference (only preserved as a passthrough key).
    n = normalize_pinterest_preferences(FULL_PREFS)
    assert "overall_style" not in n.taste_extraction
    assert "casual minimalist" not in n.taste_extraction.get("silhouette_preferences", [])


# --------------------------------------------------------------------------- #
# Empty / None / malformed                                                    #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("bad", [None, {}, [], "string", 42])
def test_malformed_input_yields_empty(bad):
    n = normalize_pinterest_preferences(bad)
    assert isinstance(n, NormalizedPreferences)
    assert n.is_empty()


def test_partial_prefs_only_map_present_keys():
    n = normalize_pinterest_preferences({"preferred_fits": ["oversized"]})
    assert n.taste_extraction == {"silhouette_preferences": ["oversized"]}
    assert n.style_passthrough == {"preferred_fits": ["oversized"]}


def test_blank_and_nonstr_list_members_dropped():
    n = normalize_pinterest_preferences(
        {"color_palette": ["navy", "", "  ", None, 5, "navy"]}  # dedup + drop blanks/non-str
    )
    assert n.taste_extraction["color_preferences"] == {"gravitates_toward": ["navy"]}


def test_string_valued_list_field_coerced():
    n = normalize_pinterest_preferences({"preferred_fits": "relaxed"})
    assert n.taste_extraction["silhouette_preferences"] == ["relaxed"]


def test_empty_lists_produce_no_keys():
    n = normalize_pinterest_preferences({"preferred_fits": [], "patterns": [], "color_palette": [], "avoid": []})
    assert n.taste_extraction == {}
    assert n.style_passthrough == {}
