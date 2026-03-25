"""Composition helpers — cross-product, flex candidates, gap detection."""

import logging
import itertools
from typing import List, Dict, Optional, Tuple

from .scoring import score_outfit_against_targets

logger = logging.getLogger(__name__)


def cross_product_required(
    required_slots: List[str],
    layer_candidates: Dict[str, List[Dict]],
    targets: Dict,
    user_profile: Optional[Dict] = None,
    max_per_slot: int = 3,
) -> List[Dict]:
    """
    Phase 1 composition: enumerate all combinations across required layer slots,
    score each combo, return sorted list of outfit cores.

    With max_per_slot=3 and 3 required slots (base x bottom x feet) this is
    at most 3^3 = 27 score calls — well within O(n^3) budget.
    """
    up = user_profile or {}

    slot_pools: Dict[str, List[Dict]] = {}
    filled_slots: List[str] = []
    for slot in required_slots:
        pool = layer_candidates.get(slot, [])[:max_per_slot]
        if pool:
            slot_pools[slot] = pool
            filled_slots.append(slot)
        else:
            logger.warning(f"[CROSS_PRODUCT] required slot '{slot}' has no candidates — gap signal emitted")

    if not filled_slots:
        return []

    outfit_cores: List[Dict] = []
    for combo in itertools.product(*[slot_pools[s] for s in filled_slots]):
        items = list(combo)
        outfit_score = score_outfit_against_targets(items, targets, up)
        outfit_cores.append({
            'items':         [i['item_id'] for i in items],
            'item_details':  items,
            'layer_roles':   {i['item_id']: i.get('layer_position', filled_slots[idx])
                              for idx, i in enumerate(items)},
            'composite_score': outfit_score['composite_score'],
            'target_scores':   outfit_score,
            '_filled_slots':   filled_slots,
            '_missing_slots':  [s for s in required_slots if s not in slot_pools],
        })

    outfit_cores.sort(key=lambda x: x['composite_score'], reverse=True)
    logger.debug(
        f"[CROSS_PRODUCT] {len(outfit_cores)} cores from "
        f"{[len(slot_pools[s]) for s in filled_slots]} pools x slots {filled_slots}"
    )
    return outfit_cores


def get_flex_candidates(
    user_id: str,
    target_slot: str,
    targets: Dict,
    reference_embedding: Optional[list] = None,
    user_profile: Optional[Dict] = None,
    outcome_item_scores: Optional[Dict[str, float]] = None,
    excluded_item_ids: Optional[List[str]] = None,
) -> List[Dict]:
    """
    Find items from adjacent layer positions that can flex into target_slot.
    """
    from services.clothing_taxonomy import FLEX_RULES, NO_FLEX
    from .anchor import get_candidates_for_layer
    from . import MAX_TOP_K

    LAYER_ORDER = ['under', 'base', 'mid', 'outer']
    idx = LAYER_ORDER.index(target_slot) if target_slot in LAYER_ORDER else -1

    flex_sources: List[Tuple[str, float]] = []
    if idx > 0:
        flex_sources.append((LAYER_ORDER[idx - 1], 0.10))
    if idx >= 0 and idx < len(LAYER_ORDER) - 1:
        flex_sources.append((LAYER_ORDER[idx + 1], 0.10))

    flex_candidates: List[Dict] = []
    for source_slot, penalty in flex_sources:
        pool = get_candidates_for_layer(
            user_id=user_id,
            layer_position=source_slot,
            targets=targets,
            reference_embedding=reference_embedding,
            top_k=min(5 + len(excluded_item_ids or []), MAX_TOP_K),
            excluded_item_ids=excluded_item_ids,
            user_profile=user_profile,
            outcome_item_scores=outcome_item_scores,
        )
        for item in pool:
            item_type = (item.get('semantic_data') or {}).get('base_type', '')
            if item_type in NO_FLEX:
                continue
            item = dict(item)  # copy to avoid mutating pool
            item['composite_score'] = round(item.get('composite_score', 0.5) - penalty, 4)
            item['_flex_from'] = source_slot
            item['_flex_penalty'] = penalty
            flex_candidates.append(item)

    flex_candidates.sort(key=lambda x: x.get('composite_score', 0.0), reverse=True)
    logger.debug(
        f"[FLEX] {len(flex_candidates)} flex candidates for slot '{target_slot}' "
        f"from sources {[s for s, _ in flex_sources]}"
    )
    return flex_candidates


# Slot -> (human label, example items, suggested Mart search query)
_GAP_SLOT_META: Dict[str, Tuple[str, str, str]] = {
    'under':  ('Base Layer',       'undershirt, thermal, tank top',          'thermal undershirt long sleeve base layer'),
    'base':   ('Top',              't-shirt, shirt, blouse, henley',          't-shirt shirt casual top'),
    'mid':    ('Mid Layer',        'sweater, hoodie, cardigan',               'sweater cardigan hoodie'),
    'outer':  ('Outer Layer',      'jacket, coat, blazer',                    'jacket coat outer layer'),
    'bottom': ('Bottoms',          'pants, jeans, skirt, shorts',             'pants jeans casual bottoms'),
    'full':   ('Dress / Jumpsuit', 'dress or jumpsuit',                       'casual dress jumpsuit'),
    'feet':   ('Shoes',            'sneakers, boots, loafers',                'shoes sneakers casual footwear'),
    'accent': ('Accessory',        'bag, scarf, hat, belt',                   'accessories bag scarf'),
}


def build_gaps_detected(gap_slots: List[str], weather: str) -> List[Dict]:
    """
    Convert raw gap slot names into structured gap signals suitable for the API
    response and frontend display.
    """
    result = []
    for slot in gap_slots:
        label, examples, mart_query = _GAP_SLOT_META.get(
            slot, (slot.title(), '', slot)
        )
        result.append({
            'slot':       slot,
            'label':      label,
            'examples':   examples,
            'mart_query': mart_query,
            'weather':    weather,
            'message':    (
                f"{'An' if label[0:1].lower() in 'aeiou' else 'A'} {label.lower()} "
                f"would complete this outfit for {weather} weather. Try: {examples}."
            ),
        })
    return result
