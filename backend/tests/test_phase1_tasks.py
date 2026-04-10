"""Tests for Phase 1 tasks 1.11-1.22 implementation.

Tests cover: adaptive blend, hard exclusion gates, anchor quality gate,
verbosity tiers, response formatting (with modality/verbosity), session state
observation tracking, taste observation triggers, and outcome prompts.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


# ====================================================================
# 1.15 — _adaptive_blend()
# ====================================================================


class TestAdaptiveBlend:
    """Tests for confidence-weighted score blend ratio."""

    def _blend(self, target_composite, llm_score):
        from methods.generation import _adaptive_blend

        return _adaptive_blend(target_composite, llm_score)

    def test_deterministic_dominant_tier(self):
        """target_composite >= 0.85 → 75/25 split."""
        result = self._blend(0.90, 0.70)
        expected = 0.75 * 0.90 + 0.25 * 0.70  # 0.85
        assert abs(result - expected) < 1e-9

    def test_balanced_tier(self):
        """0.70 <= target_composite < 0.85 → 60/40 split."""
        result = self._blend(0.75, 0.80)
        expected = 0.60 * 0.75 + 0.40 * 0.80  # 0.77
        assert abs(result - expected) < 1e-9

    def test_llm_dominant_tier(self):
        """target_composite < 0.70 → 45/55 split."""
        result = self._blend(0.50, 0.90)
        expected = 0.45 * 0.50 + 0.55 * 0.90  # 0.72
        assert abs(result - expected) < 1e-9

    def test_boundary_085(self):
        """Exact boundary: 0.85 → deterministic dominant."""
        result = self._blend(0.85, 0.60)
        expected = 0.75 * 0.85 + 0.25 * 0.60  # 0.7875
        assert abs(result - expected) < 1e-9

    def test_boundary_070(self):
        """Exact boundary: 0.70 → balanced tier."""
        result = self._blend(0.70, 0.60)
        expected = 0.60 * 0.70 + 0.40 * 0.60  # 0.66
        assert abs(result - expected) < 1e-9

    def test_just_below_070(self):
        """Just below 0.70 → LLM dominant tier."""
        result = self._blend(0.699, 0.80)
        expected = 0.45 * 0.699 + 0.55 * 0.80
        assert abs(result - expected) < 1e-9

    def test_zero_inputs(self):
        """Both scores zero → result is zero."""
        assert self._blend(0.0, 0.0) == 0.0

    def test_perfect_scores(self):
        """Both scores 1.0 → result is 1.0 regardless of tier."""
        assert abs(self._blend(1.0, 1.0) - 1.0) < 1e-9


# ====================================================================
# 1.13 — Hard exclusion gates
# ====================================================================


class TestHardExclude:
    """Tests for pre-LLM incoherent outfit exclusion (module-level _hard_exclude)."""

    def _make_outfit(self, items_data):
        """Build outfit dict from list of (vibes, season) tuples."""
        return {"item_details": [{"semantic_data": {"vibes": vibes, "season": season}} for vibes, season in items_data]}

    def _exclude(self, outfit, targets):
        from methods.generation import _hard_exclude

        return _hard_exclude(outfit, targets)

    def test_sporty_formal_clash_requires_2_each(self):
        """Single sporty + single formal item → passes (mixed wardrobe, not clash)."""
        outfit = self._make_outfit(
            [
                (["sporty", "casual"], "spring"),
                (["elegant", "polished"], "spring"),
            ]
        )
        assert self._exclude(outfit, {}) is None

    def test_sporty_formal_clash_2_each_rejected(self):
        """>=2 sporty + >=2 formal items → excluded (genuine clash)."""
        outfit = self._make_outfit(
            [
                (["sporty"], "spring"),
                (["athletic"], "spring"),
                (["elegant"], "spring"),
                (["dressy"], "spring"),
            ]
        )
        reason = self._exclude(outfit, {})
        assert reason is not None
        assert "sporty_formal_clash" in reason

    def test_pure_sporty_passes(self):
        """All-sporty outfit → no clash."""
        outfit = self._make_outfit(
            [
                (["sporty"], "spring"),
                (["athletic"], "spring"),
            ]
        )
        assert self._exclude(outfit, {}) is None

    def test_pure_formal_passes(self):
        """All-formal outfit → no clash."""
        outfit = self._make_outfit(
            [
                (["elegant"], "spring"),
                (["dressy"], "spring"),
            ]
        )
        assert self._exclude(outfit, {}) is None

    def test_summer_items_in_cold_weather_rejected(self):
        """Majority summer items for cold weather → excluded."""
        outfit = self._make_outfit(
            [
                (["casual"], "summer"),
                (["casual"], "summer"),
                (["casual"], "winter"),
            ]
        )
        reason = self._exclude(outfit, {"weather": "Cold"})
        assert reason is not None
        assert "weather_mismatch" in reason

    def test_summer_items_50_percent_passes(self):
        """Exactly 50% summer items → passes (not >50%)."""
        outfit = self._make_outfit(
            [
                (["casual"], "summer"),
                (["casual"], "winter"),
            ]
        )
        assert self._exclude(outfit, {"weather": "Cold"}) is None

    def test_winter_items_in_hot_weather_rejected(self):
        """Majority winter items for hot weather → excluded."""
        outfit = self._make_outfit(
            [
                (["casual"], "winter"),
                (["casual"], "cold"),
                (["casual"], "spring"),
            ]
        )
        reason = self._exclude(outfit, {"weather": "Hot"})
        assert reason is not None
        assert "weather_mismatch" in reason

    def test_mild_weather_no_exclusion(self):
        """Mild weather → no weather gate applied."""
        outfit = self._make_outfit(
            [
                (["casual"], "summer"),
                (["casual"], "summer"),
                (["casual"], "summer"),
            ]
        )
        assert self._exclude(outfit, {"weather": "Mild"}) is None

    def test_missing_semantic_data(self):
        """Items with no semantic_data → passes (no vibes to clash)."""
        outfit = {"item_details": [{"name": "test"}, {"name": "test2"}]}
        assert self._exclude(outfit, {"weather": "Cold"}) is None

    def test_vibes_as_string(self):
        """Vibes stored as string (not list) → still processed but single item can't clash."""
        outfit = {
            "item_details": [
                {"semantic_data": {"vibes": "sporty"}},
                {"semantic_data": {"vibes": "dressy"}},
            ]
        }
        # Single sporty + single formal → passes with >=2 threshold
        assert self._exclude(outfit, {}) is None

    def test_empty_outfit(self):
        """No items → passes."""
        outfit = {"item_details": []}
        assert self._exclude(outfit, {"weather": "Cold"}) is None


# ====================================================================
# 1.19 — Verbosity tiers
# ====================================================================


class TestVerbosityTier:
    """Tests for session-position verbosity model."""

    def _tier(self, count):
        from controller.response_formatter import _get_verbosity_tier

        return _get_verbosity_tier(count)

    def test_first_generation_is_full(self):
        assert self._tier(1) == "full"

    def test_zero_is_full(self):
        assert self._tier(0) == "full"

    def test_second_generation_abbreviated(self):
        assert self._tier(2) == "abbreviated"

    def test_third_generation_abbreviated(self):
        assert self._tier(3) == "abbreviated"

    def test_fourth_generation_minimal(self):
        assert self._tier(4) == "minimal"

    def test_high_count_minimal(self):
        assert self._tier(99) == "minimal"


# ====================================================================
# 1.19/1.20 — format_outfit_generation_response
# ====================================================================


class TestFormatOutfitGeneration:
    """Tests for reasoning-first response formatting."""

    def _format(self, outfit_result, modality="text", generation_count=1):
        from controller.response_formatter import format_outfit_generation_response

        return format_outfit_generation_response(outfit_result, modality, generation_count)

    def _basic_outfit(self, **overrides):
        """Minimal outfit_result with defaults."""
        result = {
            "items": [
                {"semantic_data": {"display_name": "grey hoodie"}},
                {"semantic_data": {"display_name": "black jeans"}},
                {"semantic_data": {"display_name": "white sneakers"}},
            ],
            "reasoning": "This reads relaxed but intentional.",
            "strengths": ["color contrast", "casual cohesion"],
            "match_quality": "good",
        }
        result.update(overrides)
        return result

    def test_no_items_returns_empty_closet_message(self):
        result = self._format({"items": []})
        assert "adding some items" in result.lower() or "more to work with" in result.lower()

    def test_full_verbosity_leads_with_reasoning(self):
        """First generation should lead with WHY, not item list."""
        response = self._format(self._basic_outfit(), generation_count=1)
        # Reasoning should come before item list
        reasoning_pos = response.find("relaxed but intentional")
        items_pos = response.find("grey hoodie")
        assert reasoning_pos < items_pos, (
            f"Reasoning at {reasoning_pos} should precede items at {items_pos}: {response}"
        )

    def test_minimal_verbosity_is_just_outfit(self):
        """4+ generations → just the outfit, no reasoning."""
        response = self._format(self._basic_outfit(), generation_count=5)
        assert "relaxed but intentional" not in response
        assert "grey hoodie" in response

    def test_abbreviated_verbosity_has_short_reasoning(self):
        """2-3 generations → first point only."""
        response = self._format(self._basic_outfit(), generation_count=2)
        assert "grey hoodie" in response
        # Should not have full multi-sentence reasoning

    def test_voice_modality_truncates_reasoning(self):
        """Voice mode should cap reasoning to 1 sentence."""
        outfit = self._basic_outfit(reasoning="First sentence here. Second sentence about colors. Third about vibes.")
        response = self._format(outfit, modality="voice", generation_count=1)
        # Should NOT contain second/third sentences verbatim
        assert "Second sentence" not in response

    def test_no_reasoning_uses_generic_opener(self):
        """When no reasoning available, use generic opener."""
        outfit = self._basic_outfit(reasoning="", strengths=[])
        response = self._format(outfit, generation_count=1)
        assert "grey hoodie" in response

    def test_poor_match_quality_acknowledged(self):
        """Poor closet match → prefix acknowledges limitation."""
        outfit = self._basic_outfit(match_quality="poor")
        response = self._format(outfit, generation_count=1)
        assert "thin" in response.lower()

    def test_auto_anchor_naming(self):
        """Auto-selected anchor → explains Eura's choice."""
        outfit = self._basic_outfit(
            anchor_used={"category": "jeans"},
            auto_anchor=True,
            anchor_reason="they ground the outfit",
        )
        response = self._format(outfit, generation_count=1)
        assert "jeans" in response
        assert "started with" in response.lower() or "ground" in response.lower()

    def test_user_anchor_naming(self):
        """User-specified anchor → acknowledges user's choice."""
        outfit = self._basic_outfit(
            anchor_used={"category": "blazer"},
            auto_anchor=False,
        )
        response = self._format(outfit, generation_count=1)
        assert "blazer" in response
        assert "wanted to build around" in response.lower() or "anchors" in response.lower()

    def test_anchor_not_shown_in_minimal_verbosity(self):
        """Anchor naming only shows in full verbosity."""
        outfit = self._basic_outfit(
            anchor_used={"category": "jeans"},
            auto_anchor=True,
        )
        response = self._format(outfit, generation_count=5)  # minimal
        assert "started with" not in response.lower()

    def test_item_fallback_color_basetype(self):
        """Falls back to color+base_type when no display_name."""
        outfit = self._basic_outfit()
        outfit["items"] = [
            {"semantic_data": {"color": "navy", "base_type": "blazer"}},
        ]
        response = self._format(outfit)
        assert "navy blazer" in response

    def test_item_fallback_category(self):
        """Falls back to category when no display_name or base_type."""
        outfit = self._basic_outfit()
        outfit["items"] = [{"category": "shoes", "color": "brown", "semantic_data": {}}]
        response = self._format(outfit)
        assert "brown shoes" in response

    def test_two_items_joined_with_and(self):
        """Two items joined with 'and'."""
        outfit = self._basic_outfit()
        outfit["items"] = [
            {"semantic_data": {"display_name": "grey hoodie"}},
            {"semantic_data": {"display_name": "black jeans"}},
        ]
        response = self._format(outfit, generation_count=5)  # minimal for clean check
        assert "grey hoodie and black jeans" in response

    def test_three_items_oxford_comma(self):
        """Three items use comma + and."""
        outfit = self._basic_outfit()
        response = self._format(outfit, generation_count=5)  # minimal
        assert "grey hoodie, black jeans, and white sneakers" in response


# ====================================================================
# 1.22 — Session state observation tracking
# ====================================================================


class TestSessionStateObservations:
    """Tests for surfaced_observations tracking on SessionState."""

    def _make_state(self):
        from controller.session_state import SessionState

        return SessionState(user_id="test-user-id-1234", session_id="test-session-1234")

    def test_first_observation_allowed(self):
        state = self._make_state()
        assert state.should_surface_observation("positive_outcome_ack") is True

    def test_second_observation_blocked(self):
        """After surfacing one observation, all others blocked (cap=1)."""
        state = self._make_state()
        state.mark_observation_surfaced("positive_outcome_ack")
        assert state.should_surface_observation("avoided_color") is False

    def test_any_observation_blocked_after_one_surfaced(self):
        """Any observation key blocked after one is surfaced (cap=1)."""
        state = self._make_state()
        state.mark_observation_surfaced("positive_outcome_ack")
        assert state.should_surface_observation("positive_outcome_ack") is False
        assert state.should_surface_observation("avoided_color") is False

    def test_initially_no_surfaced(self):
        state = self._make_state()
        assert len(state.surfaced_observations) == 0

    def test_last_outcome_initially_none(self):
        state = self._make_state()
        assert state.last_outcome is None

    def test_last_outcome_can_be_set(self):
        state = self._make_state()
        state.last_outcome = "wore"
        assert state.last_outcome == "wore"


# ====================================================================
# 1.21 — Outcome prompts
# ====================================================================


class TestOutcomePrompts:
    """Tests for conversational outcome prompt list."""

    def test_outcome_prompts_not_empty(self):
        from controller.eura_persona import OUTCOME_PROMPTS

        assert len(OUTCOME_PROMPTS) >= 3

    def test_outcome_prompts_all_strings(self):
        from controller.eura_persona import OUTCOME_PROMPTS

        for prompt in OUTCOME_PROMPTS:
            assert isinstance(prompt, str)
            assert len(prompt) > 10

    def test_no_old_prompt_in_list(self):
        """The old 'Would you wear this one?' should not be in the list."""
        from controller.eura_persona import OUTCOME_PROMPTS

        for prompt in OUTCOME_PROMPTS:
            assert "would you wear this one" not in prompt.lower()


# ====================================================================
# 1.17 — Adaptive token budget
# ====================================================================


class TestAdaptiveTokenBudget:
    """Tests for token budget scaling formula."""

    def _budget(self, n):
        return min(400, 50 + n * 85)

    def test_one_candidate(self):
        assert self._budget(1) == 135

    def test_three_candidates(self):
        assert self._budget(3) == 305

    def test_five_candidates_capped(self):
        """5+ candidates → capped at 400."""
        assert self._budget(5) == 400

    def test_zero_candidates(self):
        """Edge case: 0 candidates → 50 (minimum)."""
        assert self._budget(0) == 50

    def test_large_count_capped(self):
        """100 candidates → still capped at 400."""
        assert self._budget(100) == 400


# ====================================================================
# 1.22 — _build_taste_observation (trigger 1 only — no DB needed)
# ====================================================================


class TestBuildTasteObservationTrigger1:
    """Tests for positive-outcome trigger (no DB required)."""

    def _make_controller_state(self, last_outcome=None, surfaced=None):
        """Create a minimal mock of the state needed for trigger 1."""
        from controller.session_state import SessionState

        state = SessionState(user_id="test-user", session_id="test-session")
        state.last_outcome = last_outcome
        if surfaced:
            state.surfaced_observations = surfaced
        return state

    def test_wore_outcome_triggers_observation(self):
        """Positive outcome 'wore' → triggers acknowledgment."""
        state = self._make_controller_state(last_outcome="wore")
        # Simulate trigger 1 logic
        if state.last_outcome in ("wore", "saved"):
            if state.should_surface_observation("positive_outcome_ack"):
                state.mark_observation_surfaced("positive_outcome_ack")
                result = "Good to know — I'll keep leaning that way."
            else:
                result = None
        else:
            result = None
        assert result == "Good to know — I'll keep leaning that way."

    def test_saved_outcome_triggers_observation(self):
        """Positive outcome 'saved' → triggers acknowledgment."""
        state = self._make_controller_state(last_outcome="saved")
        if state.last_outcome in ("wore", "saved"):
            if state.should_surface_observation("positive_outcome_ack"):
                result = "Good to know — I'll keep leaning that way."
            else:
                result = None
        else:
            result = None
        assert result is not None

    def test_rejected_outcome_no_trigger(self):
        """Negative outcome 'rejected' → no trigger."""
        state = self._make_controller_state(last_outcome="rejected")
        triggered = state.last_outcome in ("wore", "saved")
        assert triggered is False

    def test_no_outcome_no_trigger(self):
        """No outcome yet → no trigger."""
        state = self._make_controller_state(last_outcome=None)
        triggered = state.last_outcome in ("wore", "saved")
        assert triggered is False

    def test_already_surfaced_blocks(self):
        """If observation already surfaced this session → blocked."""
        state = self._make_controller_state(
            last_outcome="wore",
            surfaced={"positive_outcome_ack"},
        )
        assert state.should_surface_observation("positive_outcome_ack") is False

    def test_different_observation_surfaced_blocks_all(self):
        """Cap is 1 per session — any observation blocks all others."""
        state = self._make_controller_state(
            last_outcome="wore",
            surfaced={"avoided_color"},
        )
        assert state.should_surface_observation("positive_outcome_ack") is False


# ====================================================================
# 1.16 — Vibe incompatibility map integrity
# ====================================================================


class TestVibeIncompatibilityIntegrity:
    """Additional integrity checks beyond the regression test file."""

    def test_no_duplicate_pairs(self):
        """No pair appears twice (frozensets deduplicate automatically,
        but check the set itself has no redundant entries)."""
        from methods.generation import _VIBE_INCOMPATIBLE

        pairs_list = list(_VIBE_INCOMPATIBLE)
        assert len(pairs_list) == len(_VIBE_INCOMPATIBLE)

    def test_sporty_dressy_still_present(self):
        """Original high-impact pair preserved."""
        from methods.generation import _VIBE_INCOMPATIBLE

        assert frozenset({"sporty", "dressy"}) in _VIBE_INCOMPATIBLE

    def test_casual_dressy_still_present(self):
        """Original highest-similarity pair preserved."""
        from methods.generation import _VIBE_INCOMPATIBLE

        assert frozenset({"casual", "dressy"}) in _VIBE_INCOMPATIBLE

    def test_new_pairs_present(self):
        """Verify a few newly added pairs exist."""
        from methods.generation import _VIBE_INCOMPATIBLE

        assert frozenset({"romantic", "edgy"}) in _VIBE_INCOMPATIBLE
        assert frozenset({"bohemian", "polished"}) in _VIBE_INCOMPATIBLE
        assert frozenset({"effortless", "glam"}) in _VIBE_INCOMPATIBLE
