"""
Unit tests for 1A dislike enforcement in the generation pipeline.

Tests the filtering logic that removes items matching
dislikes_constraints.items from candidate pools.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


def _apply_dislike_filter(candidates, dislikes_constraints):
    """Replicate the dislike filtering logic from get_candidates_for_layer().

    This mirrors the inline filter at generation.py ~line 3790.
    """
    disliked_items = (dislikes_constraints or {}).get("items") or []
    if not disliked_items or not candidates:
        return candidates

    norm_dislikes = {d.lower().strip().replace("_", " ").replace("-", " ") for d in disliked_items}

    def matches_dislike(item):
        sd = item.get("semantic_data") or {}
        fields = [
            (sd.get("base_type") or "").lower().strip(),
            (item.get("item_type") or "").lower().strip(),
        ]
        for field_val in fields:
            if not field_val:
                continue
            for dl in norm_dislikes:
                if dl in field_val:
                    return True
        return False

    filtered = [c for c in candidates if not matches_dislike(c)]
    # Pool preservation: never reduce below 2
    if len(filtered) >= 2:
        return filtered
    return candidates


class TestDislikeEnforcement:
    """Tests for dislike constraint enforcement in candidate filtering."""

    def test_filters_matching_items(self):
        """Disliked items are removed from the candidate pool."""
        candidates = [
            {
                "item_id": "cargo-1",
                "semantic_data": {"base_type": "cargo pants", "color": "olive"},
                "item_type": "cargo pants",
                "composite_score": 0.90,
            },
            {
                "item_id": "jeans-1",
                "semantic_data": {"base_type": "jeans", "color": "black"},
                "item_type": "jeans",
                "composite_score": 0.85,
            },
            {
                "item_id": "chinos-1",
                "semantic_data": {"base_type": "chinos", "color": "khaki"},
                "item_type": "chinos",
                "composite_score": 0.80,
            },
        ]
        dislikes = {"items": ["cargo pants"]}

        filtered = _apply_dislike_filter(candidates, dislikes)

        assert len(filtered) == 2
        assert not any(c["item_id"] == "cargo-1" for c in filtered)
        assert any(c["item_id"] == "jeans-1" for c in filtered)
        assert any(c["item_id"] == "chinos-1" for c in filtered)

    def test_filters_highest_scoring_item(self):
        """Disliked item is removed even when it's the top candidate."""
        candidates = [
            {
                "item_id": "graphic-1",
                "semantic_data": {"base_type": "graphic tee"},
                "item_type": "graphic tee",
                "composite_score": 0.95,
            },
            {
                "item_id": "plain-1",
                "semantic_data": {"base_type": "t-shirt"},
                "item_type": "t-shirt",
                "composite_score": 0.70,
            },
            {
                "item_id": "henley-1",
                "semantic_data": {"base_type": "henley"},
                "item_type": "henley",
                "composite_score": 0.65,
            },
        ]
        dislikes = {"items": ["graphic tee"]}

        filtered = _apply_dislike_filter(candidates, dislikes)

        assert len(filtered) == 2
        assert filtered[0]["item_id"] == "plain-1"

    def test_preserves_minimum_pool(self):
        """Pool is NOT reduced below 2 candidates even if all match."""
        candidates = [
            {
                "item_id": "cargo-1",
                "semantic_data": {"base_type": "cargo pants"},
                "item_type": "cargo pants",
                "composite_score": 0.90,
            },
            {
                "item_id": "cargo-2",
                "semantic_data": {"base_type": "cargo shorts"},
                "item_type": "cargo shorts",
                "composite_score": 0.85,
            },
        ]
        dislikes = {"items": ["cargo"]}

        filtered = _apply_dislike_filter(candidates, dislikes)

        # Both match "cargo" but filtering would leave 0 — preserve pool
        assert len(filtered) == 2

    def test_empty_dislikes_no_filtering(self):
        """Empty dislikes don't filter anything."""
        candidates = [
            {"item_id": "x", "semantic_data": {"base_type": "cargo pants"}, "composite_score": 0.90},
        ]

        assert len(_apply_dislike_filter(candidates, {})) == 1
        assert len(_apply_dislike_filter(candidates, {"items": []})) == 1
        assert len(_apply_dislike_filter(candidates, None)) == 1

    def test_none_dislikes_no_filtering(self):
        """None dislikes don't filter anything."""
        candidates = [
            {"item_id": "x", "semantic_data": {"base_type": "cargo pants"}, "composite_score": 0.90},
        ]
        assert len(_apply_dislike_filter(candidates, None)) == 1

    def test_case_insensitive_matching(self):
        """Matching is case-insensitive."""
        candidates = [
            {
                "item_id": "1",
                "semantic_data": {"base_type": "Cargo Pants"},
                "item_type": "Cargo Pants",
                "composite_score": 0.90,
            },
            {"item_id": "2", "semantic_data": {"base_type": "jeans"}, "item_type": "jeans", "composite_score": 0.85},
            {"item_id": "3", "semantic_data": {"base_type": "chinos"}, "item_type": "chinos", "composite_score": 0.80},
        ]
        dislikes = {"items": ["cargo pants"]}

        filtered = _apply_dislike_filter(candidates, dislikes)
        assert len(filtered) == 2

    def test_underscore_normalization(self):
        """Underscores in dislike terms are normalized to spaces."""
        candidates = [
            {
                "item_id": "1",
                "semantic_data": {"base_type": "cargo pants"},
                "item_type": "cargo pants",
                "composite_score": 0.90,
            },
            {"item_id": "2", "semantic_data": {"base_type": "jeans"}, "item_type": "jeans", "composite_score": 0.85},
            {"item_id": "3", "semantic_data": {"base_type": "chinos"}, "item_type": "chinos", "composite_score": 0.80},
        ]
        dislikes = {"items": ["cargo_pants"]}

        filtered = _apply_dislike_filter(candidates, dislikes)
        assert len(filtered) == 2

    def test_does_not_match_substring_of_dislike(self):
        """'pants' should NOT match dislike 'cargo pants' — only the full
        dislike term contained in the item type triggers removal."""
        candidates = [
            {"item_id": "1", "semantic_data": {"base_type": "pants"}, "item_type": "pants", "composite_score": 0.90},
            {
                "item_id": "2",
                "semantic_data": {"base_type": "track pants"},
                "item_type": "track pants",
                "composite_score": 0.85,
            },
        ]
        dislikes = {"items": ["cargo pants"]}

        filtered = _apply_dislike_filter(candidates, dislikes)
        # Neither "pants" nor "track pants" contains "cargo pants"
        assert len(filtered) == 2

    def test_matches_via_item_type_fallback(self):
        """Matches against item_type when base_type is missing."""
        candidates = [
            {"item_id": "1", "semantic_data": {}, "item_type": "cargo pants", "composite_score": 0.90},
            {"item_id": "2", "semantic_data": {"base_type": "jeans"}, "item_type": "jeans", "composite_score": 0.85},
            {"item_id": "3", "semantic_data": {"base_type": "chinos"}, "item_type": "chinos", "composite_score": 0.80},
        ]
        dislikes = {"items": ["cargo pants"]}

        filtered = _apply_dislike_filter(candidates, dislikes)
        assert len(filtered) == 2
        assert not any(c["item_id"] == "1" for c in filtered)

    def test_multiple_dislikes(self):
        """Multiple dislike terms all get filtered."""
        candidates = [
            {
                "item_id": "1",
                "semantic_data": {"base_type": "cargo pants"},
                "item_type": "cargo pants",
                "composite_score": 0.90,
            },
            {
                "item_id": "2",
                "semantic_data": {"base_type": "graphic tee"},
                "item_type": "graphic tee",
                "composite_score": 0.85,
            },
            {"item_id": "3", "semantic_data": {"base_type": "jeans"}, "item_type": "jeans", "composite_score": 0.80},
            {"item_id": "4", "semantic_data": {"base_type": "henley"}, "item_type": "henley", "composite_score": 0.75},
        ]
        dislikes = {"items": ["cargo pants", "graphic tee"]}

        filtered = _apply_dislike_filter(candidates, dislikes)
        assert len(filtered) == 2
        assert {c["item_id"] for c in filtered} == {"3", "4"}
