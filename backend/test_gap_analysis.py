"""
Test script for Closet Gap Analysis.

Tests the gap analyzer with mock data to validate functionality.
"""

import sys
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent
sys.path.insert(0, str(backend_path))

from methods.closet_analysis import ClosetGapAnalyzer
from datetime import datetime, timedelta


class MockDB:
    """Mock database for testing."""
    
    def get_user_items(self, user_id, lifecycle_states=None):
        """Return mock closet items."""
        # Simulate a closet with gaps
        return [
            # Lots of tops (no gap here)
            {
                'item_id': '1', 'category': 'tops', 'color': 'black',
                'wear_count': 15, 'last_worn_date': datetime.now(),
                'created_at': datetime.now() - timedelta(days=200),
                'season': 'all-season',
                'semantic_data': {
                    'formality': 3, 'vibes': ['casual', 'relaxed'],
                    'seasonality': 'all-season'
                }
            },
            {
                'item_id': '2', 'category': 'tops', 'color': 'white',
                'wear_count': 12, 'last_worn_date': datetime.now(),
                'created_at': datetime.now() - timedelta(days=180),
                'season': 'all-season',
                'semantic_data': {
                    'formality': 4, 'vibes': ['casual', 'clean'],
                    'seasonality': 'all-season'
                }
            },
            {
                'item_id': '3', 'category': 'tops', 'color': 'blue',
                'wear_count': 8, 'last_worn_date': datetime.now() - timedelta(days=10),
                'created_at': datetime.now() - timedelta(days=150),
                'season': 'summer',
                'semantic_data': {
                    'formality': 5, 'vibes': ['casual', 'fresh'],
                    'seasonality': 'summer'
                }
            },
            
            # Only 2 bottoms (gap!)
            {
                'item_id': '4', 'category': 'bottoms', 'color': 'blue',
                'wear_count': 20, 'last_worn_date': datetime.now(),
                'created_at': datetime.now() - timedelta(days=300),
                'season': 'all-season',
                'semantic_data': {
                    'formality': 4, 'vibes': ['casual', 'classic'],
                    'seasonality': 'all-season'
                }
            },
            {
                'item_id': '5', 'category': 'bottoms', 'color': 'black',
                'wear_count': 18, 'last_worn_date': datetime.now() - timedelta(days=2),
                'created_at': datetime.now() - timedelta(days=250),
                'season': 'all-season',
                'semantic_data': {
                    'formality': 6, 'vibes': ['smart', 'versatile'],
                    'seasonality': 'all-season'
                }
            },
            
            # No professional wear (gap!)
            # All items have formality <= 6, none for work (7+)
            
            # No winter items (gap!)
            # All seasonal items are summer/all-season
            
            # No shoes (gap!)
            
            # One neglected item
            {
                'item_id': '6', 'category': 'tops', 'color': 'red',
                'wear_count': 0, 'last_worn_date': None,
                'created_at': datetime.now() - timedelta(days=90),
                'season': 'summer',
                'semantic_data': {
                    'formality': 5, 'vibes': ['bold', 'bright'],
                    'seasonality': 'summer'
                }
            }
        ]
    
    def get_user_outfits(self, user_id, limit=100):
        """Return mock outfits for versatility analysis."""
        return [
            {'outfit_id': 'outfit1'},
            {'outfit_id': 'outfit2'},
            {'outfit_id': 'outfit3'},
        ]
    
    def get_outfit_items(self, outfit_id):
        """Return items in outfit."""
        # Most outfits use the same bottoms (low versatility)
        return ['4', '1']  # Always jeans + a top


def test_gap_analyzer():
    """Run gap analysis test."""
    print("=" * 70)
    print("CLOSET GAP ANALYSIS TEST")
    print("=" * 70)
    
    # Create analyzer
    analyzer = ClosetGapAnalyzer()
    
    # Mock data
    mock_db = MockDB()
    user_id = "test-user-123"
    
    # Mock style DNA with color preferences
    style_dna = {
        'colorPreferences': {
            'palette': ['burgundy', 'forest green', 'navy', 'cream']
        }
    }
    
    # Mock user preferences
    user_preferences = {
        'lifestyle': 'professional'  # Needs work attire
    }
    
    # Run analysis
    print("\n📊 Running gap analysis...")
    result = analyzer.analyze_closet_gaps(
        user_id=user_id,
        db=mock_db,
        style_dna=style_dna,
        user_preferences=user_preferences
    )
    
    # Display results
    print(f"\n✅ Overall Score: {result['overallScore']}/100")
    print(f"\n📝 Summary: {result['summary']}")
    
    print(f"\n🔴 Gaps Found ({len(result['gaps'])})")
    print("-" * 70)
    for i, gap in enumerate(result['gaps'], 1):
        print(f"\n{i}. [{gap['severity'].upper()}] {gap['type'].capitalize()} - {gap['category']}")
        print(f"   {gap['description']}")
        print(f"   💡 Recommendations: {', '.join(gap['recommendations'])}")
        print(f"   Priority: {gap['priorityScore']}/100")
    
    print(f"\n💪 Strengths ({len(result['strengths'])})")
    print("-" * 70)
    for strength in result['strengths']:
        print(f"   ✓ {strength}")
    
    print(f"\n🛍️  Next Purchases (Top 5)")
    print("-" * 70)
    for i, purchase in enumerate(result['nextPurchases'], 1):
        print(f"   {i}. {purchase}")
    
    print(f"\n📈 Statistics")
    print("-" * 70)
    stats = result['stats']
    print(f"   Total Items: {stats['totalItems']}")
    print(f"   Categories: {stats['categoryBreakdown']}")
    print(f"   Colors: {dict(list(stats['colorBreakdown'].items())[:5])}")
    print(f"   Formality Range: {stats['formalityRange']}")
    print(f"   Occasions Covered: {stats['occasionsCovered']}")
    
    print("\n" + "=" * 70)
    print("✅ TEST COMPLETE")
    print("=" * 70)
    
    # Validate expected gaps
    print("\n🧪 Validating Expected Gaps...")
    gap_types = [g['type'] for g in result['gaps']]
    gap_categories = [g['category'] for g in result['gaps']]
    
    assert 'category' in gap_types, "Should detect category gaps"
    assert 'bottoms' in gap_categories or 'shoes' in gap_categories, "Should detect bottoms/shoes gap"
    assert 'occasion' in gap_types, "Should detect missing professional wear"
    assert 'professional' in gap_categories, "Should need professional items"
    assert result['overallScore'] < 80, "Score should be below 80 with these gaps"
    
    print("✅ All validations passed!")
    
    return result


if __name__ == "__main__":
    try:
        result = test_gap_analyzer()
        print("\n✨ Gap analysis working correctly!")
    except Exception as e:
        print(f"\n❌ Test failed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
