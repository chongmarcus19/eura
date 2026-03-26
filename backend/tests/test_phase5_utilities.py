"""Unit tests for Phase 5 quality improvement utilities.

Tests merge_semantic_data, tags_from_semantic_data, and _effective_accent_floor.
Pure functions with no DB or API dependencies.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from utils.semantic_utils import merge_semantic_data, tags_from_semantic_data
from methods.generation import _effective_accent_floor


# =============================================================================
# merge_semantic_data
# =============================================================================


class TestMergeSemanticData:
    def test_enriched_fills_gaps(self):
        enriched = {"formality": 7, "vibes": ["edgy"], "material": "leather"}
        existing = {}
        result = merge_semantic_data(enriched, existing)
        assert result == enriched

    def test_existing_non_empty_wins(self):
        enriched = {"formality": 7, "vibes": ["edgy"], "material": "leather"}
        existing = {"formality": 3, "material": "denim"}
        result = merge_semantic_data(enriched, existing)
        assert result["formality"] == 3  # User's value preserved
        assert result["material"] == "denim"  # User's value preserved
        assert result["vibes"] == ["edgy"]  # Enriched fills gap

    def test_existing_empty_string_does_not_win(self):
        enriched = {"material": "silk"}
        existing = {"material": ""}
        result = merge_semantic_data(enriched, existing)
        assert result["material"] == "silk"

    def test_existing_none_does_not_win(self):
        enriched = {"formality": 6}
        existing = {"formality": None}
        result = merge_semantic_data(enriched, existing)
        assert result["formality"] == 6

    def test_existing_empty_list_does_not_win(self):
        enriched = {"vibes": ["sporty"]}
        existing = {"vibes": []}
        result = merge_semantic_data(enriched, existing)
        assert result["vibes"] == ["sporty"]

    def test_existing_valid_list_wins(self):
        enriched = {"occasions": ["casual"]}
        existing = {"occasions": ["date-night", "dinner"]}
        result = merge_semantic_data(enriched, existing)
        assert result["occasions"] == ["date-night", "dinner"]

    def test_enriched_adds_new_keys(self):
        enriched = {"warmth_rating": 3, "fit": "slim"}
        existing = {"color": "navy"}
        result = merge_semantic_data(enriched, existing)
        assert result["warmth_rating"] == 3
        assert result["fit"] == "slim"
        assert result["color"] == "navy"

    def test_both_empty(self):
        assert merge_semantic_data({}, {}) == {}

    def test_zero_is_valid_value(self):
        """0 is falsy in Python but should be preserved as a user value."""
        enriched = {"formality": 5}
        existing = {"formality": 0}
        result = merge_semantic_data(enriched, existing)
        # 0 is not None, not "", not [] — it should be preserved
        assert result["formality"] == 0


# =============================================================================
# tags_from_semantic_data
# =============================================================================


class TestTagsFromSemanticData:
    def test_extracts_vibes(self):
        sd = {"vibes": ["Edgy", "Urban"]}
        tags = tags_from_semantic_data(sd)
        assert "edgy" in tags
        assert "urban" in tags

    def test_extracts_occasions_list(self):
        sd = {"occasions": ["casual", "date"]}
        tags = tags_from_semantic_data(sd)
        assert "casual" in tags
        assert "date" in tags

    def test_extracts_style_string(self):
        sd = {"style": "Minimalist"}
        tags = tags_from_semantic_data(sd)
        assert "minimalist" in tags

    def test_extracts_season_string(self):
        sd = {"season": "Fall"}
        tags = tags_from_semantic_data(sd)
        assert "fall" in tags

    def test_empty_semantic_data(self):
        assert tags_from_semantic_data({}) == set()

    def test_strips_whitespace(self):
        sd = {"vibes": ["  edgy  ", "bold"]}
        tags = tags_from_semantic_data(sd)
        assert "edgy" in tags

    def test_skips_non_string_values(self):
        sd = {"vibes": ["edgy", 123, None, "bold"]}
        tags = tags_from_semantic_data(sd)
        assert tags == {"edgy", "bold"}


# =============================================================================
# _effective_accent_floor
# =============================================================================


class TestEffectiveAccentFloor:
    def test_tiny_pool_gets_lowest_floor(self):
        assert _effective_accent_floor(1) == 0.15
        assert _effective_accent_floor(2) == 0.15
        assert _effective_accent_floor(3) == 0.15

    def test_small_pool_gets_mid_floor(self):
        assert _effective_accent_floor(4) == 0.20
        assert _effective_accent_floor(5) == 0.20

    def test_normal_pool_gets_default_floor(self):
        assert _effective_accent_floor(6) == 0.4
        assert _effective_accent_floor(10) == 0.4
        assert _effective_accent_floor(50) == 0.4

    def test_zero_pool(self):
        """Edge case: empty pool still returns lowest floor."""
        assert _effective_accent_floor(0) == 0.15
