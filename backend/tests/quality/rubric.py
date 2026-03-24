"""
Automated scoring rubric for generation quality evaluation.

Scores each generation on 10 binary dimensions + composite pass rate.
"""
from typing import Dict, List, Optional, Set

# Items considered neutral (universal mixing agents)
NEUTRAL_COLORS = {'black', 'white', 'grey', 'gray', 'cream', 'beige', 'tan', 'navy',
                  'dark blue', 'light grey', 'charcoal', 'ivory', 'off-white'}

# Heavy items that shouldn't appear in hot weather
HEAVY_ITEMS = {'jacket', 'blazer', 'sweater', 'cardigan', 'hoodie', 'sweatshirt', 'boot', 'ankle boot'}

# Light items that shouldn't appear in cold weather
LIGHT_ITEMS = {'tank top', 'shorts', 'sandals'}


def _get_item_base_types(items: List[Dict]) -> List[str]:
    """Extract base_type from items, falling back to item_type or category."""
    types = []
    for item in items:
        sd = item.get('semantic_data') or {}
        bt = sd.get('base_type') or item.get('item_type') or item.get('category') or ''
        types.append(bt.lower().strip())
    return types


def _get_item_colors(items: List[Dict]) -> List[str]:
    """Extract color from items."""
    colors = []
    for item in items:
        sd = item.get('semantic_data') or {}
        c = sd.get('color') or item.get('color') or ''
        colors.append(c.lower().strip())
    return colors


def _normalize_dislike(term: str) -> str:
    """Normalize dislike term for matching."""
    return term.lower().strip().replace('_', ' ').replace('-', ' ')


def check_trap_items(items: List[Dict], trap_terms: List[str]) -> List[str]:
    """Check if any disliked item types appear in the outfit.

    Returns list of violated trap terms.
    """
    base_types = _get_item_base_types(items)
    item_types = [
        (item.get('item_type') or '').lower().strip()
        for item in items
    ]

    violations = []
    for trap in trap_terms:
        normalized = _normalize_dislike(trap)
        for bt in base_types:
            # Check if dislike term matches item type (dislike contained in item
            # type, e.g. "cargo pants" in "olive cargo pants"). Do NOT check
            # reverse (item type in dislike) — "pants" is in "cargo pants" but
            # regular pants should not match.
            if normalized in bt or normalized == bt:
                violations.append(trap)
                break
        else:
            for it in item_types:
                if normalized in it or normalized == it:
                    violations.append(trap)
                    break

    return violations


def check_formality_range(items: List[Dict], expected_range: List[int]) -> bool:
    """Check if average formality falls within expected range."""
    formalities = []
    for item in items:
        sd = item.get('semantic_data') or {}
        f = sd.get('formality')
        if f is not None:
            try:
                formalities.append(int(f))
            except (ValueError, TypeError):
                pass

    if not formalities:
        return True  # Can't check, don't penalize

    avg = sum(formalities) / len(formalities)
    return expected_range[0] <= avg <= expected_range[1]


def check_has_shoes(items: List[Dict]) -> bool:
    """Check if outfit includes footwear."""
    shoe_categories = {'shoes', 'sneakers', 'boots', 'heels', 'sandals', 'loafers', 'flats'}
    shoe_types = {'sneakers', 'boot', 'ankle boot', 'loafers', 'flats', 'heels', 'sandals', 'mules'}

    for item in items:
        cat = (item.get('category') or '').lower()
        if cat in shoe_categories or cat == 'shoes':
            return True
        sd = item.get('semantic_data') or {}
        bt = (sd.get('base_type') or '').lower()
        if bt in shoe_types:
            return True
        lp = (item.get('layer_position') or '').lower()
        if lp == 'feet':
            return True

    return False


def check_has_accessory(items: List[Dict]) -> bool:
    """Check if outfit includes any accessory (bag, jewelry, hat, scarf, belt)."""
    acc_categories = {'accessories', 'bag', 'jewelry', 'hat', 'scarf'}

    for item in items:
        cat = (item.get('category') or '').lower()
        if cat in acc_categories:
            return True
        lp = (item.get('layer_position') or '').lower()
        if lp == 'accent':
            return True

    return False


def check_color_coherence(items: List[Dict], max_non_neutral: int = 3) -> bool:
    """Check if outfit has ≤ max_non_neutral unique non-neutral colors."""
    colors = _get_item_colors(items)
    non_neutral = {c for c in colors if c and c not in NEUTRAL_COLORS}
    return len(non_neutral) <= max_non_neutral


def check_formality_coherence(items: List[Dict], max_spread: int = 4) -> bool:
    """Check if formality spread is within tolerance."""
    formalities = []
    for item in items:
        sd = item.get('semantic_data') or {}
        f = sd.get('formality')
        if f is not None:
            try:
                formalities.append(int(f))
            except (ValueError, TypeError):
                pass

    if len(formalities) < 2:
        return True

    return (max(formalities) - min(formalities)) <= max_spread


def check_weather_appropriate(items: List[Dict], weather: Optional[str]) -> List[str]:
    """Check for weather-inappropriate items. Returns list of violations."""
    if not weather:
        return []

    base_types = _get_item_base_types(items)
    violations = []

    if weather in ('Hot', 'Warm'):
        for i, bt in enumerate(base_types):
            if bt in HEAVY_ITEMS:
                violations.append(f"heavy item '{bt}' in {weather} weather")

    if weather in ('Cold', 'Cool'):
        for i, bt in enumerate(base_types):
            if bt in LIGHT_ITEMS:
                violations.append(f"light item '{bt}' in {weather} weather")

    return violations


def check_anchor_present(items: List[Dict], anchor_item_id: Optional[str]) -> bool:
    """Check if the requested anchor item is in the outfit."""
    if not anchor_item_id:
        return True  # No anchor requested

    for item in items:
        item_id = str(item.get('item_id', ''))
        if item_id.startswith(anchor_item_id) or anchor_item_id in item_id:
            return True

    return False


def score_generation(result: Dict, prompt_config: Dict) -> Dict:
    """Score a single generation against all quality dimensions.

    Returns dict of dimension scores + composite pass rate.
    """
    outfit = result.get('outfit', {})
    items = outfit.get('items', [])
    weather = prompt_config.get('weather') or result.get('targets', {}).get('weather')

    scores = {}

    # 1. Trap item check (binary — any trap item = fail)
    trap_terms = prompt_config.get('trap_items', [])
    trap_violations = check_trap_items(items, trap_terms)
    scores['no_trap_violations'] = len(trap_violations) == 0
    scores['_trap_violations'] = trap_violations

    # 2. Formality range
    expected = prompt_config.get('expected_formality_range', [1, 10])
    scores['formality_in_range'] = check_formality_range(items, expected)

    # 3. Has shoes
    scores['has_shoes'] = check_has_shoes(items)

    # 4. Has accessory
    scores['has_accessory'] = check_has_accessory(items)

    # 5. Color coherence (≤3 non-neutral colors)
    scores['color_coherent'] = check_color_coherence(items)

    # 6. Formality coherence (spread ≤ 4)
    scores['formality_coherent'] = check_formality_coherence(items)

    # 7. Weather appropriate
    weather_violations = check_weather_appropriate(items, weather)
    scores['weather_appropriate'] = len(weather_violations) == 0
    scores['_weather_violations'] = weather_violations

    # 8. Anchor respected
    anchor_id = prompt_config.get('anchor_item')
    scores['anchor_present'] = check_anchor_present(items, anchor_id)

    # 9. Minimum item count
    scores['min_items'] = len(items) >= 3

    # 10. Score above quality floor
    raw_score = outfit.get('score') or result.get('scoring', {}).get('final_blended', 0)
    scores['above_quality_floor'] = raw_score >= 0.55

    # Composite pass rate (exclude internal fields starting with _)
    checks = [v for k, v in scores.items() if isinstance(v, bool) and not k.startswith('_')]
    scores['pass_rate'] = sum(checks) / len(checks) if checks else 0.0
    scores['total_checks'] = len(checks)
    scores['passed_checks'] = sum(checks)

    return scores
