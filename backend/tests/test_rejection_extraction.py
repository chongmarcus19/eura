"""
Tests for Rejection Reason Extraction (Plan 3.09).

Tests cover:
- Extraction prompt + post-processing allowlist
- _enforce_allowlist strips disallowed taste signal keys
- _validate_extraction normalizes/clamps fields
- _deep_merge_taste appends to lists, merges dicts
- Voice flow wiring (_log_voice_outcome fires extraction)
- REST flow wiring (record_outfit_outcome fires extraction)
- Confidence threshold gating (>= 0.6 writes taste, < 0.5 audit-only)
- _check_outcome_signal return type unchanged (regression)
- Fire-and-forget failure doesn't block outcome logging
- Cache invalidation is synchronous (before extraction fires)
"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))


# ============================================
# Allowlist / Post-processing Tests
# ============================================


def test_enforce_allowlist_strips_positive_preferences():
    """Allowlist must strip style_preferences and other positive fields."""
    from methods.rejection_extractor import _enforce_allowlist

    signals = {
        "dislikes_constraints.items": ["cargo pants"],
        "dislikes_constraints.attributes": ["too baggy"],
        "dislikes_constraints.stated_reasons": {"cargo pants": "too bulky"},
        "color_preferences.avoids": ["neon"],
        # These should be stripped:
        "style_preferences.formality_range": {"low": "casual"},
        "color_preferences.gravitates_toward": ["navy"],
        "random_key": "should not appear",
    }

    result = _enforce_allowlist(signals)

    assert "dislikes_constraints" in result
    assert result["dislikes_constraints"]["items"] == ["cargo pants"]
    assert result["dislikes_constraints"]["attributes"] == ["too baggy"]
    assert result["dislikes_constraints"]["stated_reasons"] == {"cargo pants": "too bulky"}
    assert "color_preferences" in result
    assert result["color_preferences"]["avoids"] == ["neon"]

    # Positive/disallowed fields must NOT appear
    assert "style_preferences" not in result
    assert "gravitates_toward" not in result.get("color_preferences", {})
    assert "random_key" not in result


def test_enforce_allowlist_handles_nested_dict_format():
    """Allowlist handles LLM returning nested dict instead of dot-paths."""
    from methods.rejection_extractor import _enforce_allowlist

    signals = {
        "dislikes_constraints": {
            "items": ["formal suits"],
            "attributes": ["too formal"],
            "stated_reasons": {"formal suits": "too dressy"},
        },
        "color_preferences": {
            "avoids": ["pastels"],
            "gravitates_toward": ["dark tones"],  # should be stripped
        },
        "style_preferences": {  # entire section should be stripped
            "formality_range": {"high": "casual"},
        },
    }

    result = _enforce_allowlist(signals)

    assert result["dislikes_constraints"]["items"] == ["formal suits"]
    assert result["color_preferences"]["avoids"] == ["pastels"]
    # Positive fields stripped
    assert "gravitates_toward" not in result.get("color_preferences", {})
    assert "style_preferences" not in result


def test_enforce_allowlist_empty_input():
    """Allowlist returns empty dict for empty/None input."""
    from methods.rejection_extractor import _enforce_allowlist

    assert _enforce_allowlist({}) == {}
    assert _enforce_allowlist(None) == {}


def test_validate_extraction_clamps_confidence():
    """Confidence is clamped to [0.0, 1.0]."""
    from methods.rejection_extractor import _validate_extraction

    result = _validate_extraction({"confidence": 1.5, "categories": ["formality"]})
    assert result["confidence"] == 1.0

    result = _validate_extraction({"confidence": -0.3})
    assert result["confidence"] == 0.0


def test_validate_extraction_filters_unknown_categories():
    """Unknown categories are filtered out."""
    from methods.rejection_extractor import _validate_extraction

    result = _validate_extraction(
        {
            "categories": ["formality", "made_up_category", "color"],
            "confidence": 0.8,
        }
    )
    assert result["categories"] == ["formality", "color"]


def test_validate_extraction_caps_reasoning_length():
    """Reasoning is capped at 500 chars."""
    from methods.rejection_extractor import _validate_extraction

    long_reasoning = "x" * 600
    result = _validate_extraction({"reasoning": long_reasoning, "confidence": 0.5})
    assert len(result["reasoning"]) == 500


# ============================================
# Deep Merge Tests (upsert fix)
# ============================================


def test_deep_merge_taste_appends_to_lists():
    """Deep merge appends to list fields instead of replacing."""
    from services.storage.closet_db import ClosetDatabase

    existing = {
        "items": ["cargo pants", "crocs"],
        "attributes": ["too baggy"],
        "stated_reasons": {"cargo pants": "too bulky"},
    }
    incoming = {
        "items": ["formal suits", "cargo pants"],  # cargo pants is duplicate
        "attributes": ["too formal"],
        "stated_reasons": {"formal suits": "too dressy"},
    }

    result = ClosetDatabase._deep_merge_taste(existing, incoming)

    # Lists should be appended (deduplicated)
    assert result["items"] == ["cargo pants", "crocs", "formal suits"]
    assert result["attributes"] == ["too baggy", "too formal"]
    # Dicts should be merged
    assert result["stated_reasons"] == {
        "cargo pants": "too bulky",
        "formal suits": "too dressy",
    }


def test_deep_merge_taste_new_keys_added():
    """Deep merge adds new keys that didn't exist before."""
    from services.storage.closet_db import ClosetDatabase

    existing = {"items": ["cargo pants"]}
    incoming = {"items": ["formal suits"], "attributes": ["shiny"]}

    result = ClosetDatabase._deep_merge_taste(existing, incoming)
    assert result["items"] == ["cargo pants", "formal suits"]
    assert result["attributes"] == ["shiny"]


def test_deep_merge_taste_empty_existing():
    """Deep merge handles empty/None existing gracefully."""
    from services.storage.closet_db import ClosetDatabase

    result = ClosetDatabase._deep_merge_taste({}, {"items": ["cargo pants"]})
    assert result["items"] == ["cargo pants"]

    result = ClosetDatabase._deep_merge_taste(None, {"items": ["cargo pants"]})
    assert result["items"] == ["cargo pants"]


# ============================================
# Extraction Function Tests (mocked LLM)
# ============================================


@pytest.mark.asyncio
async def test_extract_rejection_reason_too_formal():
    """'too formal' produces formality category with high confidence."""
    from methods.rejection_extractor import extract_rejection_reason

    mock_client = MagicMock()
    mock_client.analyze_with_text_async = AsyncMock(
        return_value={
            "categories": ["formality"],
            "reasoning": "User finds the outfit too dressy for their style",
            "taste_signals": {
                "dislikes_constraints": {
                    "attributes": ["formal suits for casual occasions"],
                    "stated_reasons": {"formal outfit": "too formal"},
                }
            },
            "confidence": 0.85,
            "_finish_reason": "stop",
        }
    )

    result = await extract_rejection_reason(
        mock_client,
        "that's way too formal",
        outfit_context={
            "outfit_items": [{"name": "navy blazer"}, {"name": "dress pants"}],
            "occasion": "casual friday",
        },
    )

    assert "formality" in result["categories"]
    assert result["confidence"] >= 0.8
    assert "dislikes_constraints" in result["taste_signals"]
    # Positive preferences must not appear
    assert "style_preferences" not in result["taste_signals"]


@pytest.mark.asyncio
async def test_extract_rejection_reason_bare_pass():
    """Bare 'pass' with no reason -> confidence 0.0, empty signals."""
    from methods.rejection_extractor import extract_rejection_reason

    mock_client = MagicMock()
    mock_client.analyze_with_text_async = AsyncMock(
        return_value={
            "categories": [],
            "reasoning": "",
            "taste_signals": {},
            "confidence": 0.0,
            "_finish_reason": "stop",
        }
    )

    result = await extract_rejection_reason(
        mock_client,
        "pass",
        outfit_context={},
    )

    assert result["confidence"] == 0.0
    assert result["taste_signals"] == {}
    assert result["categories"] == []


@pytest.mark.asyncio
async def test_extract_rejection_reason_multi_category():
    """Multi-category rejection extracts all relevant categories."""
    from methods.rejection_extractor import extract_rejection_reason

    mock_client = MagicMock()
    mock_client.analyze_with_text_async = AsyncMock(
        return_value={
            "categories": ["silhouette", "color"],
            "reasoning": "Too baggy and the colors are off",
            "taste_signals": {
                "dislikes_constraints": {"attributes": ["baggy fit"]},
                "color_preferences": {"avoids": ["olive green"]},
            },
            "confidence": 0.75,
            "_finish_reason": "stop",
        }
    )

    result = await extract_rejection_reason(
        mock_client,
        "too baggy and the colors are off",
        outfit_context={"outfit_items": [{"name": "wide-leg pants"}]},
    )

    assert set(result["categories"]) == {"silhouette", "color"}
    assert result["confidence"] >= 0.7


@pytest.mark.asyncio
async def test_extract_rejection_reason_strips_positive_signals():
    """If LLM returns positive preferences, allowlist strips them."""
    from methods.rejection_extractor import extract_rejection_reason

    mock_client = MagicMock()
    mock_client.analyze_with_text_async = AsyncMock(
        return_value={
            "categories": ["formality"],
            "reasoning": "Too formal",
            "taste_signals": {
                "dislikes_constraints": {"attributes": ["formal"]},
                "style_preferences": {"formality_range": {"high": "casual"}},  # SHOULD BE STRIPPED
            },
            "confidence": 0.8,
            "_finish_reason": "stop",
        }
    )

    result = await extract_rejection_reason(
        mock_client,
        "too formal",
        outfit_context={},
    )

    assert "style_preferences" not in result["taste_signals"]
    assert "dislikes_constraints" in result["taste_signals"]


@pytest.mark.asyncio
async def test_extract_rejection_llm_failure_returns_empty():
    """LLM failure returns safe empty result, doesn't raise."""
    from methods.rejection_extractor import extract_rejection_reason

    mock_client = MagicMock()
    mock_client.analyze_with_text_async = AsyncMock(side_effect=Exception("API timeout"))

    result = await extract_rejection_reason(
        mock_client,
        "too formal",
        outfit_context={},
    )

    assert result["confidence"] == 0.0
    assert result["taste_signals"] == {}


# ============================================
# Voice Flow Wiring Tests
# ============================================


@pytest.mark.asyncio
async def test_check_outcome_signal_returns_optional_str():
    """Regression: _check_outcome_signal must return Optional[str], not dict."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl.state = MagicMock()
    ctrl.state.awaiting_outcome = True

    # Call the real method
    result = MiraController._check_outcome_signal(ctrl, "pass")
    assert result is None or isinstance(result, str)

    result = MiraController._check_outcome_signal(ctrl, "love it")
    assert result is None or isinstance(result, str)


@pytest.mark.asyncio
async def test_log_voice_outcome_invalidates_cache_synchronously():
    """Cache must be invalidated BEFORE any async work starts."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl._taste_context_cache = "stale_data"
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.db.insert_outcome = MagicMock()
    ctrl.db.rebuild_outcomes_summary = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.last_suggested_outfit = None

    # Call the real method
    await MiraController._log_voice_outcome(ctrl, "outfit-123", "saved", "")

    # Cache must be None immediately (synchronous invalidation)
    assert ctrl._taste_context_cache is None
    # DB write should have happened
    ctrl.db.insert_outcome.assert_called_once()


@pytest.mark.asyncio
async def test_log_voice_outcome_fires_extraction_for_rejection_with_reason():
    """Rejection with reason text fires async extraction task."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl._taste_context_cache = "stale"
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.db.insert_outcome = MagicMock()
    ctrl.db.rebuild_outcomes_summary = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.last_suggested_outfit = {"items": [{"name": "blazer"}], "occasion": "work"}
    ctrl._get_rejection_context = MiraController._get_rejection_context.__get__(ctrl)
    ctrl._extract_and_store_rejection = AsyncMock()

    with patch("controller.taste_context.asyncio") as mock_asyncio:
        mock_asyncio.create_task = MagicMock()
        await MiraController._log_voice_outcome(ctrl, "outfit-123", "rejected", "that's way too formal")

        # Should have called create_task for extraction
        mock_asyncio.create_task.assert_called_once()


@pytest.mark.asyncio
async def test_log_voice_outcome_skips_extraction_for_bare_pass():
    """Bare 'pass' should NOT fire extraction (no useful signal)."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl._taste_context_cache = "stale"
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.db.insert_outcome = MagicMock()
    ctrl.db.rebuild_outcomes_summary = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.last_suggested_outfit = None

    with patch("controller.taste_context.asyncio") as mock_asyncio:
        mock_asyncio.create_task = MagicMock()
        await MiraController._log_voice_outcome(ctrl, "outfit-123", "rejected", "pass")

        # Should NOT have fired extraction
        mock_asyncio.create_task.assert_not_called()


@pytest.mark.asyncio
async def test_log_voice_outcome_skips_db_for_generated_outfits():
    """generated_* outfit IDs skip DB persistence but still fire extraction."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl._taste_context_cache = "stale"
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.state = MagicMock()
    ctrl.state.last_suggested_outfit = {"items": [{"name": "blazer"}]}
    ctrl._get_rejection_context = MiraController._get_rejection_context.__get__(ctrl)
    ctrl._extract_and_store_rejection = AsyncMock()

    with patch("controller.taste_context.asyncio") as mock_asyncio:
        mock_asyncio.create_task = MagicMock()
        await MiraController._log_voice_outcome(ctrl, "generated_abc123", "rejected", "too formal")

        # DB insert should NOT have been called (generated_ prefix)
        ctrl.db.insert_outcome.assert_not_called()
        # But extraction should still fire (taste signal is still valuable)
        mock_asyncio.create_task.assert_called_once()


# ============================================
# Confidence Threshold Tests
# ============================================


@pytest.mark.asyncio
async def test_extract_and_store_rejection_above_threshold_writes_taste():
    """Confidence >= 0.6 should write to taste ledger."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.db.get_taste_context = MagicMock(return_value=None)
    ctrl.db.update_outcome_rejection_reason = MagicMock()
    ctrl.db.upsert_taste_extraction = MagicMock()
    ctrl.llm_client = MagicMock()
    ctrl._taste_context_cache = None

    mock_extraction = {
        "categories": ["formality"],
        "reasoning": "Too formal",
        "taste_signals": {"dislikes_constraints": {"attributes": ["formal"]}},
        "confidence": 0.8,
    }

    with patch(
        "methods.rejection_extractor.extract_rejection_reason", new_callable=AsyncMock, return_value=mock_extraction
    ):
        await MiraController._extract_and_store_rejection(ctrl, "outfit-123", "too formal", {}, False)

    ctrl.db.update_outcome_rejection_reason.assert_called_once()
    ctrl.db.upsert_taste_extraction.assert_called_once()


@pytest.mark.asyncio
async def test_extract_and_store_rejection_audit_tier_no_taste_write():
    """Confidence 0.5-0.6 should store rejection_reason but NOT write taste."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.db.get_taste_context = MagicMock(return_value=None)
    ctrl.db.update_outcome_rejection_reason = MagicMock()
    ctrl.db.upsert_taste_extraction = MagicMock()
    ctrl.llm_client = MagicMock()
    ctrl._taste_context_cache = None

    mock_extraction = {
        "categories": ["style"],
        "reasoning": "Not really my style",
        "taste_signals": {"dislikes_constraints": {"attributes": ["generic"]}},
        "confidence": 0.55,
    }

    with patch(
        "methods.rejection_extractor.extract_rejection_reason", new_callable=AsyncMock, return_value=mock_extraction
    ):
        await MiraController._extract_and_store_rejection(ctrl, "outfit-123", "not really my style", {}, False)

    # Should store rejection_reason for auditing (above 0.5 floor)
    ctrl.db.update_outcome_rejection_reason.assert_called_once()
    # But NOT write to taste ledger (below 0.6 threshold)
    ctrl.db.upsert_taste_extraction.assert_not_called()


@pytest.mark.asyncio
async def test_extract_and_store_rejection_below_audit_floor_skips_db():
    """Confidence < 0.5 should skip DB storage entirely (too noisy)."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.db.get_taste_context = MagicMock(return_value=None)
    ctrl.db.update_outcome_rejection_reason = MagicMock()
    ctrl.db.upsert_taste_extraction = MagicMock()
    ctrl.llm_client = MagicMock()
    ctrl._taste_context_cache = None

    mock_extraction = {
        "categories": ["style"],
        "reasoning": "Not really my style",
        "taste_signals": {"dislikes_constraints": {"attributes": ["generic"]}},
        "confidence": 0.4,
    }

    with patch(
        "methods.rejection_extractor.extract_rejection_reason", new_callable=AsyncMock, return_value=mock_extraction
    ):
        await MiraController._extract_and_store_rejection(ctrl, "outfit-123", "not really my style", {}, False)

    # Below audit floor — no DB storage at all
    ctrl.db.update_outcome_rejection_reason.assert_not_called()
    ctrl.db.upsert_taste_extraction.assert_not_called()


@pytest.mark.asyncio
async def test_extract_and_store_rejection_failure_is_non_fatal():
    """Extraction failure must not propagate — non-fatal warning only."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl.user_id = "test-user"
    ctrl.db = MagicMock()
    ctrl.db.get_taste_context = MagicMock(side_effect=Exception("DB down"))
    ctrl.llm_client = MagicMock()
    ctrl._taste_context_cache = None

    # Should not raise
    await MiraController._extract_and_store_rejection(ctrl, "outfit-123", "too formal", {}, False)


# ============================================
# get_rejection_context Tests
# ============================================


def test_get_rejection_context_with_last_suggested_outfit():
    """Context includes outfit items from session state."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl.state = MagicMock()
    ctrl.state.last_suggested_outfit = {
        "items": [{"name": "navy blazer"}, {"name": "chinos"}],
        "occasion": "date night",
    }

    result = MiraController._get_rejection_context(ctrl, "too formal")

    assert result["outfit_items"] == [{"name": "navy blazer"}, {"name": "chinos"}]
    assert result["occasion"] == "date night"


def test_get_rejection_context_without_outfit():
    """Context is minimal when no outfit in session state."""
    from controller.mira_controller import MiraController

    ctrl = MagicMock(spec=MiraController)
    ctrl.state = MagicMock()
    ctrl.state.last_suggested_outfit = None
    ctrl.state.current_session_context = None

    result = MiraController._get_rejection_context(ctrl, "too formal")

    assert result["raw_input"] == "too formal"
    assert "outfit_items" not in result


# ============================================
# Build Outfit Summary Tests
# ============================================


def test_build_outfit_summary_with_dict_items():
    """Outfit summary handles dict items with name/category."""
    from methods.rejection_extractor import _build_outfit_summary

    summary, occasion = _build_outfit_summary(
        {
            "outfit_items": [{"name": "blazer"}, {"name": "chinos"}],
            "occasion": "work meeting",
        }
    )

    assert "blazer" in summary
    assert "chinos" in summary
    assert occasion == "work meeting"


def test_build_outfit_summary_empty_context():
    """Empty context produces fallback strings."""
    from methods.rejection_extractor import _build_outfit_summary

    summary, occasion = _build_outfit_summary({})
    assert "not available" in summary
    assert "not specified" in occasion
