"""Tests for score_outfits_batch token budget and fallback paths."""
import json
import pytest
import asyncio
from unittest.mock import patch, MagicMock, AsyncMock


class TestTokenBudget:
    """Verify the token budget formula gives sufficient room."""

    def test_budget_for_3_candidates(self):
        """3 candidates should get 700 tokens (not 305)."""
        from methods.generation import _BATCH_TOKENS_PER_CANDIDATE
        budget = min(1200, 100 + 3 * _BATCH_TOKENS_PER_CANDIDATE)
        assert budget == 700

    def test_budget_for_5_candidates(self):
        """5 candidates should get 1100 tokens (not capped at 400)."""
        from methods.generation import _BATCH_TOKENS_PER_CANDIDATE
        budget = min(1200, 100 + 5 * _BATCH_TOKENS_PER_CANDIDATE)
        assert budget == 1100

    def test_budget_never_below_300(self):
        """Even 1 candidate gets 300 tokens."""
        from methods.generation import _BATCH_TOKENS_PER_CANDIDATE
        budget = min(1200, 100 + 1 * _BATCH_TOKENS_PER_CANDIDATE)
        assert budget == 300

    def test_budget_cap_at_1200(self):
        """Cap prevents runaway budget for unlikely high candidate counts."""
        from methods.generation import _BATCH_TOKENS_PER_CANDIDATE
        budget = min(1200, 100 + 10 * _BATCH_TOKENS_PER_CANDIDATE)
        assert budget == 1200


class TestTruncationDetection:
    """A budget that produces finish_reason=length should be caught."""

    def test_truncated_response_recovers_complete_objects(self):
        """Simulates truncation mid-JSON — should recover the 2 complete candidates."""
        from methods.generation import _try_parse_partial_scores

        truncated = {
            'response': '[{"outfit_number": 1, "occasion_fit": 8, "color_harmony": 7, '
                        '"style_coherence": 8, "score": 7.7, "reasoning": "Good match", '
                        '"strengths": ["clean palette", "fits occasion"]}, '
                        '{"outfit_number": 2, "occasion_fit": 7, "color_harmony": 8, '
                        '"style_coherence": 7, "score": 7.3, "reasoning": "Decent combo", '
                        '"strengths": ["color works", "casual vibe"]}, '
                        '{"outfit_number": 3, "occasion_fit": 6, "color_har'
        }
        result = _try_parse_partial_scores(truncated, 3)
        assert result is not None
        assert len(result) == 2
        assert result[0]['outfit_number'] == 1
        assert result[1]['outfit_number'] == 2

    def test_completely_mangled_returns_none(self):
        from methods.generation import _try_parse_partial_scores
        assert _try_parse_partial_scores({'response': 'not json at all'}, 3) is None

    def test_already_parsed_list_passes_through(self):
        from methods.generation import _try_parse_partial_scores
        data = [{'outfit_number': 1, 'score': 8}]
        assert _try_parse_partial_scores(data, 1) is data

    def test_empty_truncation_returns_none(self):
        from methods.generation import _try_parse_partial_scores
        assert _try_parse_partial_scores({'response': '['}, 1) is None

    def test_score_out_of_range_rejected(self):
        """Score outside 1-10 range should be rejected by type validation."""
        from methods.generation import _try_parse_partial_scores
        bad = {'response': '[{"outfit_number": 1, "score": 99}]'}
        assert _try_parse_partial_scores(bad, 1) is None

    def test_score_not_number_rejected(self):
        """Non-numeric score should be rejected."""
        from methods.generation import _try_parse_partial_scores
        bad = {'response': '[{"outfit_number": 1, "score": "high"}]'}
        assert _try_parse_partial_scores(bad, 1) is None

    def test_embedded_brace_in_reasoning(self):
        """Truncation inside a string with embedded } should not produce garbage."""
        from methods.generation import _try_parse_partial_scores
        adversarial = {
            'response': '[{"outfit_number": 1, "score": 8.0, "reasoning": "The navy {blazer works", '
                        '"strengths": ["good"]}, {"outfit_number": 2, "score": 7.0, "reasoning": "De'
        }
        result = _try_parse_partial_scores(adversarial, 2)
        # May recover 0 or 1 valid objects — either is acceptable
        # The key assertion: no object with score outside 1-10 range
        if result:
            for obj in result:
                assert isinstance(obj['score'], (int, float))
                assert 1 <= obj['score'] <= 10


class TestFallbackPath:
    """The serial score_outfit_from_items loop should never fire."""

    @pytest.mark.asyncio
    async def test_exception_uses_deterministic_not_serial(self):
        """When batch scoring raises, fallback should be instant (deterministic),
        not serial LLM calls via score_outfit_from_items."""
        from methods.generation import score_outfits_batch

        mock_candidates = [
            {
                'items': ['a', 'b'],
                'item_details': [{'item_id': 'a'}, {'item_id': 'b'}],
                'composite_score': 0.75,
                'target_scores': {'composite_score': 0.75, 'formality_score': 0.8},
            }
        ]
        targets = {'occasion': 'casual', 'target_vibes': ['casual']}

        with patch('methods.generation.get_openai_client') as mock_client:
            mock_client.return_value.analyze_with_text_async = AsyncMock(side_effect=Exception("API down"))
            result = await score_outfits_batch(
                mock_candidates, 'casual', 'All seasons', 'Mild', targets=targets
            )

        assert len(result) == 1
        assert result[0]['llm_skipped'] is True
        assert result[0]['openai_score'] == 0.75 * 10.0

    @pytest.mark.asyncio
    async def test_circuit_open_uses_deterministic_not_serial(self):
        """When circuit breaker is open, score_outfits_batch falls back to deterministic."""
        from methods.generation import score_outfits_batch
        from services.llm.openai_client import CircuitOpenError

        mock_candidates = [
            {
                'items': ['a', 'b'],
                'item_details': [{'item_id': 'a'}, {'item_id': 'b'}],
                'composite_score': 0.82,
                'target_scores': {'composite_score': 0.82, 'formality_score': 0.9},
            }
        ]
        targets = {'occasion': 'work', 'target_vibes': ['professional']}

        with patch('methods.generation.get_openai_client') as mock_client:
            mock_client.return_value.analyze_with_text_async = AsyncMock(side_effect=CircuitOpenError("Circuit open"))
            result = await score_outfits_batch(
                mock_candidates, 'work', 'All seasons', 'Mild', targets=targets
            )

        assert len(result) == 1
        assert result[0]['llm_skipped'] is True
        assert result[0]['openai_score'] == 0.82 * 10.0

    @pytest.mark.asyncio
    async def test_timeout_uses_deterministic_fallback(self):
        """When LLM scoring exceeds timeout, fallback should be deterministic."""
        from methods.generation import score_outfits_batch, _LLM_SCORING_TIMEOUT

        mock_candidates = [
            {
                'items': ['a', 'b'],
                'item_details': [{'item_id': 'a'}, {'item_id': 'b'}],
                'composite_score': 0.70,
                'target_scores': {'composite_score': 0.70, 'formality_score': 0.7},
            }
        ]
        targets = {'occasion': 'brunch', 'target_vibes': ['casual']}

        async def _slow_llm(*args, **kwargs):
            await asyncio.sleep(_LLM_SCORING_TIMEOUT + 1)
            return {}

        with patch('methods.generation.get_openai_client') as mock_client:
            mock_client.return_value.analyze_with_text_async = _slow_llm
            result = await score_outfits_batch(
                mock_candidates, 'brunch', 'All seasons', 'Mild', targets=targets
            )

        assert len(result) == 1
        assert result[0]['openai_score'] == 0.70 * 10.0
        assert result[0]['reasoning'] == ''
        assert result[0]['llm_skipped'] is True
        assert result[0]['llm_sub_scores']['occasion_fit'] is None
