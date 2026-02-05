"""
Deterministic Scorecard Tests (No LLM Required)

Tests gates and penalties without LLM calls to verify deterministic logic.
"""

import sys
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from models.scorecard_models import ScorecardItemView
from methods.scorecard_gates import ScorecardGates
from methods.scorecard_penalties import ScorecardPenalties
from methods.scorecard_adapter import build_canonical_targets, normalize_outfit


def create_test_outfit_formality_clash():
    """Formality clash - should trigger formality_spread gate."""
    return [
        {
            'item_id': 'test-blazer-1',
            'category': 'blazer',
            'color': 'black',
            'secondary_color': None,
            'semantic_data': {
                'formality': 5,  # Very formal
                'warmth': 3,
                'style_tags': ['formal', 'business'],
                'weather_tags': []
            }
        },
        {
            'item_id': 'test-shorts-1',
            'category': 'shorts',
            'color': 'gray',
            'secondary_color': None,
            'semantic_data': {
                'formality': 1,  # Very casual - spread of 4!
                'warmth': 1,
                'style_tags': ['athletic', 'casual'],
                'weather_tags': []
            }
        }
    ]


def create_test_outfit_color_overload():
    """5+ non-neutral colors - should trigger color_overload penalty."""
    return [
        {
            'item_id': 'test-top-1',
            'category': 'shirt',
            'color': 'crimson',
            'semantic_data': {
                'formality': 2,
                'warmth': 2,
                'secondary_color': 'coral',  # In semantic_data
                'style_tags': [],
                'weather_tags': []
            }
        },
        {
            'item_id': 'test-bottom-1',
            'category': 'pants',
            'color': 'emerald',
            'semantic_data': {
                'formality': 2,
                'warmth': 3,
                'secondary_color': 'sapphire',  # In semantic_data
                'style_tags': [],
                'weather_tags': []
            }
        },
        {
            'item_id': 'test-jacket-1',
            'category': 'jacket',
            'color': 'violet',
            'semantic_data': {
                'formality': 2,
                'warmth': 3,
                'style_tags': [],
                'weather_tags': []
            }
        }
    ]


def create_test_outfit_perfect_office():
    """Perfect business outfit - no gates or penalties."""
    return [
        {
            'item_id': 'test-blazer-2',
            'category': 'blazer',
            'color': 'navy',
            'secondary_color': None,
            'semantic_data': {'formality': 4, 'warmth': 3, 'style_tags': ['business'], 'weather_tags': []}
        },
        {
            'item_id': 'test-shirt-1',
            'category': 'shirt',
            'color': 'white',
            'secondary_color': None,
            'semantic_data': {'formality': 4, 'warmth': 2, 'style_tags': ['business'], 'weather_tags': []}
        },
        {
            'item_id': 'test-pants-1',
            'category': 'pants',
            'color': 'gray',
            'secondary_color': None,
            'semantic_data': {'formality': 4, 'warmth': 3, 'style_tags': ['business'], 'weather_tags': []}
        }
    ]


def test_formality_spread_gate():
    """Test that formality spread > 3 triggers gate."""
    print("\n" + "="*60)
    print("TEST: Formality Spread Gate")
    print("="*60)
    
    items = create_test_outfit_formality_clash()
    normalized = normalize_outfit(items)
    
    gates = ScorecardGates()
    results = gates.check_all_gates(normalized)
    
    # Find formality_spread gate
    formality_gate = next((g for g in results if g.gate_name.value == 'formality_spread'), None)
    
    assert formality_gate is not None, "Formality spread gate should exist"
    assert formality_gate.triggered, "Gate should be triggered for spread of 4"
    assert formality_gate.score_cap == 3.0, f"Score cap should be 3.0, got {formality_gate.score_cap}"
    
    print(f"✅ Gate triggered: {formality_gate.reason}")
    print(f"✅ Score cap: {formality_gate.score_cap}")
    
    # Check active gate cap
    active_cap = gates.get_active_gate_cap(results)
    assert active_cap == 3.0, f"Active cap should be 3.0, got {active_cap}"
    print(f"✅ Active gate cap: {active_cap}")


def test_color_overload_penalty():
    """Test that 5+ non-neutral colors triggers penalty."""
    print("\n" + "="*60)
    print("TEST: Color Overload Penalty")
    print("="*60)
    
    items = create_test_outfit_color_overload()
    normalized = normalize_outfit(items)
    
    penalties = ScorecardPenalties()
    results = penalties.check_all_penalties(normalized)
    
    # Find color_overload penalty
    color_penalty = next((p for p in results if p.penalty_name.value == 'color_overload'), None)
    
    assert color_penalty is not None, "Color overload penalty should exist"
    assert color_penalty.triggered, "Penalty should be triggered for 5 non-neutral colors"
    assert color_penalty.penalty_amount == 1.5, f"Penalty should be 1.5 for 5 colors, got {color_penalty.penalty_amount} (metadata: {color_penalty.metadata})"
    
    print(f"✅ Penalty triggered: {color_penalty.reason}")
    print(f"✅ Penalty amount: -{color_penalty.penalty_amount}")
    
    # Check total penalty
    total = penalties.get_total_penalty(results)
    assert total >= 1.5, f"Total penalty should be >= 1.5, got {total}"
    print(f"✅ Total penalty: -{total}")


def test_perfect_outfit_no_issues():
    """Test that a perfect outfit has no gates or penalties."""
    print("\n" + "="*60)
    print("TEST: Perfect Office Outfit (No Issues)")
    print("="*60)
    
    items = create_test_outfit_perfect_office()
    normalized = normalize_outfit(items)
    targets = build_canonical_targets("Business", "Fall", "mild", formality=4)
    
    # Check gates
    gates = ScorecardGates()
    gate_results = gates.check_all_gates(normalized, targets)
    triggered_gates = [g for g in gate_results if g.triggered]
    
    assert len(triggered_gates) == 0, f"No gates should trigger, but {len(triggered_gates)} did"
    print(f"✅ No gates triggered")
    
    active_cap = gates.get_active_gate_cap(gate_results)
    assert active_cap == 10.0, f"Active cap should be 10.0 (no limits), got {active_cap}"
    print(f"✅ Active gate cap: {active_cap} (no limits)")
    
    # Check penalties
    penalties = ScorecardPenalties()
    penalty_results = penalties.check_all_penalties(normalized)
    triggered_penalties = [p for p in penalty_results if p.triggered]
    
    assert len(triggered_penalties) == 0, f"No penalties should trigger, but {len(triggered_penalties)} did"
    print(f"✅ No penalties triggered")
    
    total_penalty = penalties.get_total_penalty(penalty_results)
    assert total_penalty == 0.0, f"Total penalty should be 0.0, got {total_penalty}"
    print(f"✅ Total penalty: {total_penalty}")


def test_build_canonical_targets():
    """Test target building for various weather conditions."""
    print("\n" + "="*60)
    print("TEST: Canonical Targets Building")
    print("="*60)
    
    # Test hot weather
    targets_hot = build_canonical_targets("Casual", "Summer", "hot", formality=2)
    assert targets_hot['weather'] == 'hot'  # Simple string
    assert targets_hot['weather_struct']['temperature'] == 'Hot'  # Structured dict
    assert targets_hot['weather_struct']['precipitation'] == False
    print(f"✅ Hot weather: {targets_hot['weather']} / {targets_hot['weather_struct']}")
    
    # Test rainy weather
    targets_rainy = build_canonical_targets("Business", "Fall", "rainy", formality=4)
    assert targets_rainy['weather'] == 'rainy'
    assert targets_rainy['weather_struct']['precipitation'] == True
    print(f"✅ Rainy weather: {targets_rainy['weather']} / {targets_rainy['weather_struct']}")
    
    # Test cold weather
    targets_cold = build_canonical_targets("Formal", "Winter", "cold", formality=5)
    assert targets_cold['weather'] == 'cold'
    assert targets_cold['weather_struct']['temperature'] == 'Cold'
    print(f"✅ Cold weather: {targets_cold['weather']} / {targets_cold['weather_struct']}")


def main():
    """Run all deterministic tests."""
    print("\n" + "="*60)
    print("SCORECARD DETERMINISTIC TESTS")
    print("="*60)
    
    try:
        test_formality_spread_gate()
        test_color_overload_penalty()
        test_perfect_outfit_no_issues()
        test_build_canonical_targets()
        
        print("\n" + "="*60)
        print("✅ ALL TESTS PASSED")
        print("="*60)
        
    except AssertionError as e:
        print(f"\n❌ TEST FAILED: {e}")
        return 1
    except Exception as e:
        print(f"\n❌ ERROR: {e}")
        import traceback
        traceback.print_exc()
        return 1
    
    return 0


if __name__ == '__main__':
    exit(main())
