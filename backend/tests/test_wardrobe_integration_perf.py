"""
Performance-focused tests for wardrobe integration.

These are lightweight checks to ensure scoring stays in a reasonable range
for a 100-item closet without DB or network overhead.
"""

import sys
import time
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from methods.wardrobe_integration import IntegrationScorer


class FakeDB:
    def __init__(self, items_by_category=None, all_items=None):
        self.items_by_category = items_by_category or {}
        self.all_items = all_items or []

    def get_items_by_category(self, user_id, category, lifecycle_states=None):
        return self.items_by_category.get(category, [])

    def get_user_items(self, user_id, lifecycle_states=None):
        return self.all_items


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


def test_integration_scoring_perf_under_500ms():
    scorer = IntegrationScorer()

    pants = [make_item(f"pants-{i}", "pants", "gray", formality=5) for i in range(40)]
    tops = [make_item(f"top-{i}", "top", "navy", formality=5) for i in range(60)]
    all_items = pants + tops

    db = FakeDB(items_by_category={"pants": pants}, all_items=all_items)
    candidate = make_item("top-candidate", "top", "navy", formality=5)

    start = time.perf_counter()
    _ = scorer.score_item_integration(
        candidate_item=candidate,
        user_id="perf-user",
        db=db,
        target_outfit_count=5,
        max_pairs_to_test=50,
        use_cache=False
    )
    elapsed_ms = (time.perf_counter() - start) * 1000

    # Allow headroom in CI; this excludes DB/network cost and should be fast.
    assert elapsed_ms < 500, f"Integration scoring too slow: {elapsed_ms:.1f}ms"
