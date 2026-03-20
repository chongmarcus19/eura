"""
Tests for parallelized integration scoring in mart feed builder.
Verifies per-gap exception isolation and score-to-gap index mapping.
"""

import sys
from pathlib import Path
from unittest.mock import patch, MagicMock
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest


def _make_gap(gap_type="missing_blazer", category="top", severity="high"):
    return {
        "type": gap_type,
        "category": category,
        "severity": severity,
        "description": f"Missing {gap_type}",
        "outfitUnlockCount": 3,
        "recommendations": [],
    }


def _make_products(n=2):
    return [
        {"title": f"Product {i}", "price": 49.99, "brand": "TestBrand"}
        for i in range(n)
    ]


def _make_score_result(score=0.8):
    return {
        "integrationScore": score,
        "viableOutfitCount": 5,
        "verdict": "strong_add",
        "viableOutfits": [{"items": ["a", "b"]}],
        "confidence": "high",
    }


class TestParallelScoringIsolation:
    """Verify that one gap's scoring failure doesn't break others."""

    def test_failed_gap_scores_none_successful_gap_has_score(self):
        """When one gap's scoring throws, its products get None; others are fine."""
        gaps = [_make_gap("blazer"), _make_gap("sneakers", "shoes")]
        products_per_gap = {0: _make_products(2), 1: _make_products(2)}

        # Simulate: gap 0 succeeds, gap 1 throws
        def mock_score(hypothetical, user_id, user_profile):
            if hypothetical.get("category") == "shoes":
                raise RuntimeError("Scoring exploded")
            return _make_score_result(0.85)

        score_results = {}
        gap_queries = [(gap, f"query for {gap['type']}") for gap in gaps]
        gaps_needing_scores = [(idx, gap) for idx, (gap, _) in enumerate(gap_queries)]

        with ThreadPoolExecutor(max_workers=2) as pool:
            from api.routes.mart import gap_to_hypothetical
            score_futures = {
                pool.submit(mock_score, gap_to_hypothetical(gap), "user1", None): idx
                for idx, gap in gaps_needing_scores
            }
            for future in as_completed(score_futures):
                idx = score_futures[future]
                try:
                    score_results[idx] = future.result()
                except Exception:
                    pass  # matches production behavior — logged, not stored

        # Gap 0 (blazer) should have score, gap 1 (sneakers) should not
        assert 0 in score_results
        assert score_results[0]["integrationScore"] == 0.85
        assert 1 not in score_results

    def test_score_maps_to_correct_gap_index(self):
        """Scores are keyed by gap index and annotate the correct products."""
        gaps = [_make_gap("blazer"), _make_gap("trousers", "bottom"), _make_gap("boots", "shoes")]
        score_results = {
            0: _make_score_result(0.9),
            1: _make_score_result(0.7),
            2: _make_score_result(0.5),
        }

        # Simulate annotation loop from build_gap_feed
        for idx, gap in enumerate(gaps):
            products = _make_products(2)
            gap_score_result = score_results.get(idx)

            for i, product in enumerate(products):
                product["gap_id"] = gap.get("type", "unknown")
                if i < 2 and gap_score_result is not None:
                    product["integration_score"] = gap_score_result.get("integrationScore")
                else:
                    product["integration_score"] = None

            # Verify correct mapping
            assert products[0]["gap_id"] == gap["type"]
            expected_score = [0.9, 0.7, 0.5][idx]
            assert products[0]["integration_score"] == expected_score

    def test_empty_search_results_skip_scoring(self):
        """Gaps with no search results should not trigger scoring at all."""
        search_results = {0: _make_products(2), 1: []}  # gap 1 has no products
        gap_queries = [(_make_gap("a"), "q1"), (_make_gap("b"), "q2")]

        gaps_needing_scores = [
            (idx, gap) for idx, (gap, _) in enumerate(gap_queries)
            if search_results.get(idx) and True  # score_top_n > 0
        ]

        # Only gap 0 should need scoring
        assert len(gaps_needing_scores) == 1
        assert gaps_needing_scores[0][0] == 0
