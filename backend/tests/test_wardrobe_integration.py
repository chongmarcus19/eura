"""
Wardrobe Integration Tests

Deterministic tests for IntegrationScorer, OrphanDetector, and StrategicGapRecommender
without DB or LLM dependencies.
"""

import sys
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from methods.wardrobe_integration import IntegrationScorer, OrphanDetector, StrategicGapRecommender
from utils.cache import integration_cache


class FakeDB:
    def __init__(self, items_by_category=None, outfit_counts=None, all_items=None):
        self.items_by_category = items_by_category or {}
        self.outfit_counts = outfit_counts or []
        self.all_items = all_items or []
        self.calls = {"get_items_by_category": 0, "get_user_items": 0}

    def get_items_by_category(self, user_id, category, lifecycle_states=None):
        self.calls["get_items_by_category"] += 1
        return self.items_by_category.get(category, [])

    def get_item_outfit_counts(self, user_id):
        return self.outfit_counts

    def get_user_items(self, user_id, lifecycle_states=None):
        self.calls["get_user_items"] += 1
        return self.all_items


class IntegrationScorerStub(IntegrationScorer):
    def __init__(self, score_outfit_fn=None, infer_formality_fn=None):
        self.score_outfit = score_outfit_fn or (lambda items, targets, user_profile: {
            "composite_score": 0.6,
            "coherence_score": 0.6
        })
        self.infer_formality = infer_formality_fn or (lambda semantics: 5)


def make_item(item_id, category, color, formality=5, tone="neutral"):
    return {
        "item_id": item_id,
        "category": category,
        "color": color,
        "semantic_data": {
            "formality": formality,
            "tone": tone,
            "vibes": ["versatile"],
            "pattern": "solid",
            "material": "cotton",
            "base_type": category
        }
    }


def test_dress_returns_standalone_response():
    scorer = IntegrationScorerStub()
    db = FakeDB()
    candidate = make_item("dress-1", "dress", "black")

    result = scorer.score_item_integration(
        candidate_item=candidate,
        user_id="user-1",
        db=db
    )

    assert result["integrationScore"] == 1.0
    assert result["viableOutfitCount"] == 1
    assert "standalone" in result["verdict"].lower()


def test_no_complementary_items_returns_low_score():
    scorer = IntegrationScorerStub()
    db = FakeDB(items_by_category={})
    candidate = make_item("top-1", "top", "navy")

    result = scorer.score_item_integration(
        candidate_item=candidate,
        user_id="user-2",
        db=db
    )

    assert result["integrationScore"] == 0.0
    assert result["viableOutfitCount"] == 0
    assert "no" in result["verdict"].lower()


def test_confidence_uses_total_closet_size():
    scorer = IntegrationScorerStub()
    partners = [make_item(f"pants-{i}", "pants", "gray", formality=5) for i in range(6)]
    all_items = [make_item(f"item-{i}", "top", "navy", formality=5) for i in range(50)]
    db = FakeDB(items_by_category={"pants": partners}, all_items=all_items)
    candidate = make_item("top-2", "top", "navy")

    result = scorer.score_item_integration(
        candidate_item=candidate,
        user_id="user-3",
        db=db
    )

    assert result["confidence"] == "high"


def test_orphan_detection_empty_closet():
    detector = OrphanDetector()
    db = FakeDB(outfit_counts=[])

    result = detector.detect_orphans(
        user_id="user-4",
        db=db,
        threshold=2,
        include_rescue_suggestions=False
    )

    assert result["orphanCount"] == 0
    assert result["totalItems"] == 0
    assert "add items" in result["healthVerdict"].lower()


def test_orphan_detection_threshold_logic():
    detector = OrphanDetector()
    db = FakeDB(outfit_counts=[
        {"item_id": "a", "category": "top", "color": "navy", "semantic_data": {"formality": 5}, "outfit_count": 0},
        {"item_id": "b", "category": "pants", "color": "black", "semantic_data": {"formality": 5}, "outfit_count": 1},
        {"item_id": "c", "category": "top", "color": "white", "semantic_data": {"formality": 5}, "outfit_count": 3},
    ])

    result = detector.detect_orphans(
        user_id="user-5",
        db=db,
        threshold=2,
        include_rescue_suggestions=False
    )

    assert result["orphanCount"] == 2
    assert result["totalItems"] == 3


def test_gap_enrichment_handles_missing_prototype():
    recommender = StrategicGapRecommender()
    recommender.integration_scorer = type("StubScorer", (), {
        "score_item_integration": lambda *args, **kwargs: {"viableOutfitCount": 4, "integrationScore": 0.7, "viableOutfits": []}
    })()

    gap_report = {
        "gaps": [
            {"category": "accessories", "subcategory": "jewelry"},
            {"category": "pants", "subcategory": "formal"},
        ]
    }

    result = recommender.enrich_gaps_with_outfit_projections(
        gap_report=gap_report,
        user_id="user-6",
        db=FakeDB()
    )

    assert result["gaps"][0]["outfitUnlockCount"] == 0
    assert result["gaps"][1]["outfitUnlockCount"] == 4


def test_integration_cache_hits():
    scorer = IntegrationScorerStub()
    partners = [make_item("pants-1", "pants", "gray", formality=5)]
    db = FakeDB(items_by_category={"pants": partners}, all_items=partners)
    candidate = make_item("top-3", "top", "navy")
    user_id = "user-cache"

    # Clear any prior cache for this user
    integration_cache.delete_prefix(f"integration:{user_id}:")

    scorer.score_item_integration(
        candidate_item=candidate,
        user_id=user_id,
        db=db,
        use_cache=True
    )
    scorer.score_item_integration(
        candidate_item=candidate,
        user_id=user_id,
        db=db,
        use_cache=True
    )

    # top category probes 4 complementary categories (pants/skirt/shorts/jeans)
    assert db.calls["get_items_by_category"] == 4
