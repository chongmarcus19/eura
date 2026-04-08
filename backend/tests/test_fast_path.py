"""Tests for pipeline latency optimizations (tasks 2.11-2.14, 2.21)."""

import time

import pytest


class TestFastPathTargets:
    """Task 2.11: Fast-path deterministic targets."""

    def test_casual_match(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit for today", {})
        assert result is not None
        assert result["target_formality"] == 3

    def test_gym_match(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("gym outfit", {})
        assert result is not None
        assert result["target_formality"] == 1
        assert "sporty" in result["target_vibes"]

    def test_date_match(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("date night look", {})
        assert result is not None
        assert result["target_formality"] == 6

    def test_wedding_match(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("what to wear to a wedding", {})
        assert result is not None
        assert result["target_formality"] == 8

    def test_complex_color_disqualified(self):
        from methods.generation import try_fast_path_targets

        assert try_fast_path_targets("red outfit for dinner", {}) is None
        assert try_fast_path_targets("earth tone casual look", {}) is None

    def test_simple_color_not_disqualified(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual black outfit", {})
        assert result is not None
        assert result["explicit_color_requested"] is True
        assert "black" in result["target_palette"]

    def test_complex_qualifier_disqualified(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("something unique but still professional", {})
        assert result is None

    def test_multi_intent_disqualified(self):
        from methods.generation import try_fast_path_targets

        assert try_fast_path_targets("work outfit and something for dinner", {}) is None

    def test_no_match(self):
        from methods.generation import try_fast_path_targets

        assert try_fast_path_targets("make me look amazing", {}) is None

    def test_weather_context_overrides(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {"weather": {"temp_f": 30, "conditions": "snow"}})
        assert result is not None
        assert result["weather"] == "Cold"
        assert result["season"] == "Winter"

    def test_season_derivation_summer(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {"weather": {"temp_f": 90, "conditions": "clear"}})
        assert result["season"] == "Summer"

    def test_season_derivation_spring(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {"weather": {"temp_f": 70, "conditions": "clear"}})
        assert result["season"] == "Spring"

    def test_season_derivation_fall(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {"weather": {"temp_f": 58, "conditions": "cloudy"}})
        assert result["season"] == "Fall"

    def test_season_derivation_winter(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {"weather": {"temp_f": 30, "conditions": "snow"}})
        assert result["season"] == "Winter"

    def test_template_not_mutated(self):
        from methods.generation import FAST_PATH_TARGETS, try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {})
        result["target_formality"] = 99
        assert FAST_PATH_TARGETS["casual"]["target_formality"] == 3

    def test_weather_layer_rules_populated(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {})
        assert "weather_layer_rules" in result
        assert "layers" in result


class TestSimpleColorOverride:
    """Task 2.11 (S1): Two-tier color matching — simple neutrals get palette override."""

    def test_all_black(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("all black casual outfit", {})
        assert result is not None
        assert result["explicit_color_requested"] is True
        assert "black" in result["target_palette"]

    def test_navy_work(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("navy work look", {})
        assert result is not None
        assert result["explicit_color_requested"] is True
        assert "navy" in result["target_palette"]

    def test_gray_gym(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("gray gym clothes", {})
        assert result is not None
        assert result["explicit_color_requested"] is True
        assert "gray" in result["target_palette"]

    def test_grey_spelling_normalizes(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("grey casual outfit", {})
        assert result is not None
        assert "gray" in result["target_palette"]

    def test_white_casual(self):
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("white casual outfit", {})
        assert result is not None
        assert "white" in result["target_palette"]

    def test_complex_color_still_disqualified(self):
        """Complex colors (coral, pastel, earth tone) should still route to LLM."""
        from methods.generation import try_fast_path_targets

        assert try_fast_path_targets("coral dinner outfit", {}) is None
        assert try_fast_path_targets("pastel brunch look", {}) is None


class TestTargetCache:
    """Task 2.12: Cache target inference."""

    def test_basic_put_get(self):
        from methods.generation import _LRUCacheTTL

        c = _LRUCacheTTL(max_items=2, ttl_seconds=10)
        c.put("a", 1)
        c.put("b", 2)
        assert c.get("a") == 1
        assert c.get("b") == 2

    def test_eviction_at_capacity(self):
        from methods.generation import _LRUCacheTTL

        c = _LRUCacheTTL(max_items=2, ttl_seconds=10)
        c.put("a", 1)
        c.put("b", 2)
        c.put("c", 3)  # should evict oldest
        assert c.get("c") == 3
        # One of 'a' or 'b' should be evicted
        remaining = [c.get("a"), c.get("b")]
        assert None in remaining

    def test_miss_returns_none(self):
        from methods.generation import _LRUCacheTTL

        c = _LRUCacheTTL(max_items=10, ttl_seconds=10)
        assert c.get("nonexistent") is None


class TestSkipLLMScoring:
    """Task 2.13: Skip LLM scoring for high-confidence."""

    def test_single_candidate_skips(self):
        from methods.generation import _should_skip_llm_scoring

        assert _should_skip_llm_scoring([{"composite_score": 0.7}]) is True

    def test_high_confidence_big_gap_skips(self):
        from methods.generation import _should_skip_llm_scoring

        assert (
            _should_skip_llm_scoring(
                [
                    {"composite_score": 0.90},
                    {"composite_score": 0.70},
                ]
            )
            is True
        )

    def test_high_confidence_small_gap_no_skip(self):
        from methods.generation import _should_skip_llm_scoring

        assert (
            _should_skip_llm_scoring(
                [
                    {"composite_score": 0.86},
                    {"composite_score": 0.82},
                ]
            )
            is False
        )

    def test_low_confidence_no_skip(self):
        from methods.generation import _should_skip_llm_scoring

        assert (
            _should_skip_llm_scoring(
                [
                    {"composite_score": 0.75},
                    {"composite_score": 0.50},
                ]
            )
            is False
        )

    def test_empty_candidates(self):
        """Empty list -> skip (no candidates means no LLM call needed)."""
        from methods.generation import _should_skip_llm_scoring

        assert _should_skip_llm_scoring([]) is True

    def test_missing_composite_score_defaults_to_zero(self):
        """Candidates without composite_score key should default to 0, not crash."""
        from methods.generation import _should_skip_llm_scoring

        assert _should_skip_llm_scoring([{}, {}]) is False

    def test_boundary_exact_threshold(self):
        """Boundary: top=0.85 is the minimum, gap must be strictly > 0.15."""
        from methods.generation import _should_skip_llm_scoring

        # top=0.84 just below threshold — should NOT skip
        assert (
            _should_skip_llm_scoring(
                [
                    {"composite_score": 0.84},
                    {"composite_score": 0.60},
                ]
            )
            is False
        )
        # top=0.85 with large gap — should skip
        assert (
            _should_skip_llm_scoring(
                [
                    {"composite_score": 0.85},
                    {"composite_score": 0.69},
                ]
            )
            is True
        )


class TestApplyDeterministicScores:
    """Task 2.13: Synthetic scoring when LLM is skipped."""

    def test_output_format_matches_score_outfits_batch(self):
        """Output must have openai_score, reasoning, strengths, llm_skipped keys."""
        from methods.generation import _apply_deterministic_scores

        candidates = [{"composite_score": 0.9, "target_scores": {"formality_score": 0.8}, "item_details": []}]
        targets = {"occasion": "work", "target_vibes": ["polished"]}
        result = _apply_deterministic_scores(candidates, targets)
        assert len(result) == 1
        assert "openai_score" in result[0]
        assert "reasoning" in result[0]
        assert "strengths" in result[0]
        assert result[0]["llm_skipped"] is True

    def test_openai_score_scaled_correctly(self):
        """openai_score should be composite * 10."""
        from methods.generation import _apply_deterministic_scores

        result = _apply_deterministic_scores([{"composite_score": 0.85, "target_scores": {}}], {"occasion": "casual"})
        assert result[0]["openai_score"] == pytest.approx(8.5)

    def test_reasoning_contains_occasion(self):
        """Synthesized reasoning should reference the occasion."""
        from methods.generation import _apply_deterministic_scores

        result = _apply_deterministic_scores(
            [{"composite_score": 0.9, "target_scores": {"formality_score": 0.9}}], {"occasion": "wedding"}
        )
        assert "wedding" in result[0]["reasoning"]

    def test_strengths_from_high_formality(self):
        """High formality_score should produce formality-specific strength."""
        from methods.generation import _apply_deterministic_scores

        result = _apply_deterministic_scores(
            [{"composite_score": 0.9, "target_scores": {"formality_score": 0.8, "vibe_score": 0.5}}],
            {"occasion": "interview", "target_vibes": ["professional"]},
        )
        assert any("Formality" in s for s in result[0]["strengths"])

    def test_strengths_fallback_when_all_scores_low(self):
        """When no sub-score >= 0.7, should use fallback strength."""
        from methods.generation import _apply_deterministic_scores

        result = _apply_deterministic_scores(
            [{"composite_score": 0.9, "target_scores": {"formality_score": 0.5, "vibe_score": 0.5}}],
            {"occasion": "casual", "target_vibes": ["relaxed"]},
        )
        assert result[0]["strengths"] == ["Strong target alignment"]

    def test_empty_target_scores(self):
        """Candidate with no target_scores should not crash."""
        from methods.generation import _apply_deterministic_scores

        result = _apply_deterministic_scores([{"composite_score": 0.9}], {"occasion": "casual"})
        assert len(result) == 1
        assert "overall" in result[0]["reasoning"]

    def test_preserves_candidate_fields(self):
        """Original candidate fields should be preserved in output."""
        from methods.generation import _apply_deterministic_scores

        result = _apply_deterministic_scores(
            [{"composite_score": 0.9, "target_scores": {}, "item_details": [{"item_id": "abc"}], "custom_field": 42}],
            {"occasion": "casual"},
        )
        assert result[0]["custom_field"] == 42
        assert result[0]["item_details"] == [{"item_id": "abc"}]


class TestNormalizeOccasion:
    """Task 2.12: Cache key normalization."""

    def test_strips_filler_words(self):
        from methods.generation import _normalize_occasion

        assert _normalize_occasion("make me a casual outfit") == "casual outfit"
        assert _normalize_occasion("I want a gym look") == "gym look"

    def test_strips_articles(self):
        from methods.generation import _normalize_occasion

        assert _normalize_occasion("the casual outfit") == "casual outfit"

    def test_normalizes_whitespace(self):
        from methods.generation import _normalize_occasion

        assert _normalize_occasion("  casual   outfit  ") == "casual outfit"

    def test_case_insensitive(self):
        from methods.generation import _normalize_occasion

        assert _normalize_occasion("CASUAL OUTFIT") == "casual outfit"


class TestCacheTTLExpiry:
    """Task 2.12: Cache TTL behavior."""

    def test_entry_expires_after_ttl(self):
        from methods.generation import _LRUCacheTTL

        c = _LRUCacheTTL(max_items=10, ttl_seconds=1)
        c.put("key", "value")
        assert c.get("key") == "value"
        time.sleep(1.1)
        assert c.get("key") is None

    def test_overwrite_refreshes_ttl(self):
        from methods.generation import _LRUCacheTTL

        c = _LRUCacheTTL(max_items=10, ttl_seconds=2)
        c.put("key", "v1")
        time.sleep(1)
        c.put("key", "v2")  # refresh
        time.sleep(1.5)
        # Original would have expired at ~2s, refresh at ~1s gives until ~3s
        assert c.get("key") == "v2"


class TestFastPathEdgeCases:
    """Edge cases for fast-path that could cause production issues."""

    def test_empty_string_input(self):
        from methods.generation import try_fast_path_targets

        assert try_fast_path_targets("", {}) is None

    def test_whitespace_only_input(self):
        from methods.generation import try_fast_path_targets

        assert try_fast_path_targets("   ", {}) is None

    def test_none_context(self):
        """Passing None context should not crash."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", None)
        assert result is not None
        assert result["target_formality"] == 3

    def test_string_weather_context(self):
        """Weather as a plain string (the elif branch)."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {"weather": "Hot"})
        assert result is not None
        assert result["weather"] == "Hot"

    def test_weather_dict_without_temp(self):
        """Weather dict with conditions but no temp_f — should use default."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {"weather": {"conditions": "clear"}})
        assert result is not None
        assert result["weather"] == "Mild"  # default

    def test_output_has_all_required_keys(self):
        """Verify fast-path output has every key the downstream pipeline expects."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {})
        required_keys = [
            "target_formality",
            "target_vibes",
            "target_palette",
            "risk_tolerance",
            "occasion",
            "season",
            "weather",
            "anchor_category",
            "anchor_confidence",
            "anchor_reason",
            "explicit_color_requested",
            "weather_layer_rules",
            "layers",
        ]
        for key in required_keys:
            assert key in result, f"Missing required key: {key}"

    def test_layers_dict_has_all_slots(self):
        """Layers dict must have top, bottom, outer, shoes, accessories."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("work outfit", {})
        for slot in ["top", "bottom", "outer", "shoes", "accessories"]:
            assert slot in result["layers"], f"Missing layer slot: {slot}"
            assert isinstance(result["layers"][slot], bool)

    def test_hot_weather_enables_outer_false(self):
        """In hot weather, outer layer should not be required."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {"weather": {"temp_f": 95, "conditions": "clear"}})
        assert result["layers"]["outer"] is False

    def test_cold_weather_enables_outer_true(self):
        """In cold weather, outer layer should be active."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual outfit", {"weather": {"temp_f": 25, "conditions": "snow"}})
        assert result["layers"]["outer"] is True

    def test_specificity_ordering_gym_over_casual(self):
        """'gym' should match before 'casual' when both could match."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("casual gym outfit", {})
        # gym is first in pattern list, should win
        assert result["occasion"] == "gym"

    def test_color_and_occasion_combined(self):
        """'black work outfit' should resolve to work occasion with black palette."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("black work outfit", {})
        assert result is not None
        assert result["occasion"] == "work"
        assert result["explicit_color_requested"] is True
        assert "black" in result["target_palette"]

    def test_plural_errands(self):
        """'running errands' should match the errand pattern."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("running errands", {})
        assert result is not None
        assert result["occasion"] == "casual"  # errand maps to 'casual' occasion

    def test_plural_workouts(self):
        """'workouts' (plural) should still match gym pattern."""
        from methods.generation import try_fast_path_targets

        result = try_fast_path_targets("outfit for workouts", {})
        assert result is not None
        assert result["occasion"] == "gym"
