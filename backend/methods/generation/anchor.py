"""Auto-anchor determination (V1.5) — classify items, determine anchor direction."""

import logging
import re
from typing import List, Dict, Optional, Any

logger = logging.getLogger(__name__)

# Regex patterns for keyword detection with word boundaries
PANTS_PATTERN = re.compile(
    r'\b(jeans?|pants?|trousers?|chinos?|shorts?|slacks?|'
    r'sweatpants?|leggings?|denim)\b',
    re.IGNORECASE
)
UPPER_PATTERN = re.compile(
    r'\b(shirts?|sweaters?|jackets?|blazers?|hoodies?|coats?|'
    r'tops?|t-?shirts?|tees?|blouses?)\b',
    re.IGNORECASE
)

# Occasion keywords for fallback policy
ACTIVITY_PANTS_OCCASIONS = {
    'running', 'workout', 'gym', 'exercise', 'hiking',
    'walking', 'errands', 'travel', 'airport', 'flight'
}

SOCIAL_UPPER_OCCASIONS = {
    'date', 'dinner', 'meeting', 'interview', 'presentation',
    'party', 'event', 'wedding', 'coffee', 'brunch'
}

# Configuration constants
ANCHOR_CONFIDENCE_THRESHOLD = 0.6

# Anchor type classification
# Statement items: Bold, attention-grabbing pieces that define the outfit
STATEMENT_COLORS = {'red', 'yellow', 'pink', 'purple', 'orange', 'bright', 'neon'}
STATEMENT_PATTERNS = {'floral', 'geometric', 'animal print', 'bold stripes', 'graphic'}
STATEMENT_VIBES = {'bold', 'dramatic', 'eye-catching', 'statement', 'unique', 'striking'}

# Base items: Foundation pieces, versatile and neutral
BASE_COLORS = {'black', 'white', 'gray', 'grey', 'navy', 'beige', 'tan', 'brown', 'cream'}
BASE_PATTERNS = {'solid', 'plain', None}
BASE_VIBES = {'classic', 'versatile', 'timeless', 'basic', 'essential'}


def classify_anchor_type(
    item: Dict,
    user_history: Optional[List[Dict]] = None,
    wear_frequency_threshold: float = 0.15
) -> str:
    """
    Classify item's role in outfit composition.

    Types:
    - Statement: Bold, attention-grabbing (patterned blazer, red dress, graphic tee)
    - Base: Foundation, versatile (black pants, white tee, navy blazer)
    - Identity: Personal signature items (worn frequently, user's favorites)

    Args:
        item: Item dict with semantic_data
        user_history: Optional list of past outfit dicts for frequency analysis
        wear_frequency_threshold: Items worn more than this % are considered Identity

    Returns:
        "statement" | "base" | "identity"
    """
    semantics = item.get('semantic_data', {})
    item_id = item.get('item_id')

    # Priority 1: Identity (based on wear history)
    if user_history and item_id:
        wear_count = sum(1 for outfit in user_history
                        if item_id in outfit.get('item_ids', []))
        total_outfits = len(user_history)

        if total_outfits > 5:  # Need meaningful sample size
            wear_frequency = wear_count / total_outfits
            if wear_frequency >= wear_frequency_threshold:
                logger.debug(f"[ANCHOR TYPE] {item_id[:8]} classified as IDENTITY (worn {wear_frequency:.1%})")
                return 'identity'

    # Priority 2: Statement detection (visual dominance)
    color = (semantics.get('color') or '').lower()
    pattern = (semantics.get('pattern') or '').lower()
    vibes = set(v.lower() for v in semantics.get('vibes', []))

    is_statement = (
        any(stmt_color in color for stmt_color in STATEMENT_COLORS) or
        any(stmt_pattern in pattern for stmt_pattern in STATEMENT_PATTERNS) or
        bool(vibes & STATEMENT_VIBES)
    )

    if is_statement:
        logger.debug(f"[ANCHOR TYPE] {item_id[:8] if item_id else 'unknown'} classified as STATEMENT")
        return 'statement'

    # Priority 3: Base (neutrals, solids)
    is_base = (
        any(base_color in color for base_color in BASE_COLORS) and
        pattern in BASE_PATTERNS
    )

    if is_base:
        logger.debug(f"[ANCHOR TYPE] {item_id[:8] if item_id else 'unknown'} classified as BASE")
        return 'base'

    # Default: Base (safe assumption for unclassified items)
    logger.debug(f"[ANCHOR TYPE] {item_id[:8] if item_id else 'unknown'} defaulting to BASE")
    return 'base'


def calculate_item_boldness(item: Dict) -> Dict[str, float]:
    """
    Calculate dimension-aware boldness scores for an item.

    Returns boldness as a dict of dimensions rather than a scalar, enabling:
    - Cross-dimensional reasoning (e.g., "bold color + neutral pattern")
    - Intelligent mixing in Elevated mode ("allow secondary element in DIFFERENT dimension")
    - Tension scoring in Experimental mode (cross-dimensional = 0.8, same = 0.2)

    Dimensions:
    - color: Saturation/brightness (red, yellow vs. black, white, grey)
    - pattern: Visual complexity (floral, geometric vs. solid)
    - silhouette: Shape boldness (oversized, structured vs. relaxed, fitted)
    - material: Texture/finish (leather, sequins, velvet vs. cotton, denim)

    Args:
        item: Item dict with semantic_data

    Returns:
        Dict with keys 'color', 'pattern', 'silhouette', 'material', each 0.0-1.0
        (0 = safe/neutral, 1 = maximum boldness in that dimension)
    """
    semantics = item.get('semantic_data', {})
    color = (semantics.get('color') or item.get('color') or
             semantics.get('primary_color') or '').lower()
    pattern = (semantics.get('pattern') or '').lower()
    vibes = set(v.lower() for v in semantics.get('vibes', []))
    material = (semantics.get('material') or '').lower()

    boldness = {
        'color': 0.0,
        'pattern': 0.0,
        'silhouette': 0.0,
        'material': 0.0
    }

    # Color boldness (0.0-1.0)
    if any(bold_color in color for bold_color in STATEMENT_COLORS):
        boldness['color'] = 1.0
    elif any(neutral in color for neutral in BASE_COLORS):
        boldness['color'] = 0.0
    elif any(mid in color for mid in {'blue', 'green', 'brown', 'burgundy', 'olive'}):
        boldness['color'] = 0.4  # Mid-tone colors
    else:
        boldness['color'] = 0.5  # Unknown colors default to moderate

    # Pattern boldness (0.0-1.0)
    # When pattern field is empty, try to infer from description text.
    if not pattern:
        desc = (semantics.get('description') or semantics.get('display_name') or '').lower()
        _pattern_kw = {
            'graphic': 'graphic', 'print': 'graphic', 'logo': 'graphic',
            'striped': 'stripes', 'stripe': 'stripes',
            'plaid': 'plaid', 'check': 'plaid', 'tartan': 'plaid',
            'floral': 'floral', 'flower': 'floral',
            'multicolor': 'multicolor', 'multi-color': 'multicolor', 'colorblock': 'multicolor',
            'animal': 'animal print', 'leopard': 'animal print', 'camo': 'geometric',
            'geometric': 'geometric', 'abstract': 'geometric',
        }
        for kw, pat in _pattern_kw.items():
            if kw in desc:
                pattern = pat
                break

    if any(bold_pattern in pattern for bold_pattern in STATEMENT_PATTERNS):
        boldness['pattern'] = 1.0
    elif not pattern or pattern in BASE_PATTERNS or 'solid' in pattern or 'plain' in pattern:
        boldness['pattern'] = 0.0  # Unknown defaults to solid/safe
    elif any(subtle in pattern for subtle in {'pinstripe', 'micro', 'subtle', 'tonal'}):
        boldness['pattern'] = 0.3  # Subtle patterns
    else:
        boldness['pattern'] = 0.6  # Moderate patterns (stripes, dots, etc.)

    # Silhouette boldness (0.0-1.0) - inferred from vibes and category
    bold_silhouette_vibes = {'oversized', 'structured', 'dramatic', 'statement', 'voluminous', 'architectural'}
    neutral_silhouette_vibes = {'relaxed', 'fitted', 'tailored', 'slim', 'classic'}

    if vibes & bold_silhouette_vibes:
        boldness['silhouette'] = 1.0
    elif vibes & neutral_silhouette_vibes:
        boldness['silhouette'] = 0.3  # Fitted/tailored is slightly bold
    else:
        boldness['silhouette'] = 0.5  # Default moderate

    # Material boldness (0.0-1.0)
    bold_materials = {'leather', 'sequin', 'velvet', 'silk', 'satin', 'metallic', 'patent', 'fur', 'suede'}
    neutral_materials = {'cotton', 'denim', 'jersey', 'knit', 'linen', 'wool', 'fleece'}

    if any(bold_mat in material for bold_mat in bold_materials):
        boldness['material'] = 1.0
    elif any(neutral_mat in material for neutral_mat in neutral_materials):
        boldness['material'] = 0.2  # Basic materials have slight texture
    else:
        boldness['material'] = 0.5  # Unknown materials default to moderate

    return boldness


def get_overall_boldness(dimensional_boldness: Dict[str, float]) -> float:
    """
    Calculate scalar boldness from dimensional scores for backward compatibility.

    Uses weighted average emphasizing visual impact dimensions (color, pattern).
    """
    weights = {
        'color': 0.35,
        'pattern': 0.30,
        'silhouette': 0.20,
        'material': 0.15
    }

    return sum(dimensional_boldness[dim] * weights[dim] for dim in weights)


def calculate_tension_score(
    anchor_boldness: Dict[str, float],
    candidate_boldness: Dict[str, float]
) -> float:
    """
    Calculate tension score between anchor and candidate items for Experimental mode.

    Tension logic (per spec):
    - Same dimension boldness: Low tension (0.2) - predictable, less interesting
    - Different dimension boldness: High tension (0.8) - creates "legible tension"
    """
    BOLD_THRESHOLD = 0.6

    anchor_bold_dims = {dim for dim, score in anchor_boldness.items() if score > BOLD_THRESHOLD}
    candidate_bold_dims = {dim for dim, score in candidate_boldness.items() if score > BOLD_THRESHOLD}

    if not anchor_bold_dims and not candidate_bold_dims:
        return 0.5

    overlap = len(anchor_bold_dims & candidate_bold_dims)
    total_bold = len(anchor_bold_dims | candidate_bold_dims)

    if total_bold == 0:
        return 0.5

    overlap_ratio = overlap / total_bold
    tension = 0.8 - (overlap_ratio * 0.6)

    return tension


def determine_anchor_direction(
    targets: Dict,
    user_profile: Optional[Dict] = None,
    anchor_type: Optional[str] = None
) -> str:
    """
    Determine how to build around the anchor item.

    Directions:
    - Safe: Everything else neutral, restrained (low risk tolerance, high formality)
    - Elevated: Allow one secondary element of interest (moderate risk, balanced outfit)
    - Experimental: Intentional tension, multiple bold elements (high risk tolerance)
    """
    formality = targets.get('target_formality', 5)
    risk_tolerance = targets.get('risk_tolerance', 0.5)

    if formality >= 8:
        return 'safe'

    if anchor_type:
        if anchor_type == 'statement' and risk_tolerance < 0.7:
            return 'safe'
        elif anchor_type == 'base' and 0.3 <= risk_tolerance <= 0.7:
            return 'elevated'
        elif anchor_type == 'identity':
            return 'safe'

    if risk_tolerance < 0.3:
        return 'safe'
    elif risk_tolerance > 0.7:
        return 'experimental'
    else:
        return 'elevated'


def detect_too_many_anchors(items: List[Dict], threshold: int = 2) -> Optional[str]:
    """
    Detect when multiple statement pieces create conflict.
    """
    statement_items = [item for item in items if item.get('anchor_type') == 'statement']

    if len(statement_items) > threshold:
        item_names = [item.get('semantic_data', {}).get('display_name', 'item')
                     for item in statement_items]
        return f"Too many statement pieces: {', '.join(item_names[:3])}. Consider choosing one hero item."

    return None


def _check_explicit_keywords(prompt: str) -> Optional[Dict[str, Any]]:
    """
    Check if user explicitly mentioned a garment category.
    Uses regex to handle punctuation, plurals, and hyphenation.

    Returns category of first-mentioned garment, or None.
    """
    pants_matches = list(PANTS_PATTERN.finditer(prompt))
    upper_matches = list(UPPER_PATTERN.finditer(prompt))

    has_pants = len(pants_matches) > 0
    has_upper = len(upper_matches) > 0

    if has_pants and not has_upper:
        return {
            "category": "pants",
            "reason": f"keyword:{pants_matches[0].group()}",
            "confidence": 1.0,
            "source": "keyword"
        }
    elif has_upper and not has_pants:
        return {
            "category": "top",
            "reason": f"keyword:{upper_matches[0].group()}",
            "confidence": 1.0,
            "source": "keyword"
        }
    elif has_pants and has_upper:
        first_pants_pos = pants_matches[0].start()
        first_upper_pos = upper_matches[0].start()

        if first_pants_pos < first_upper_pos:
            return {
                "category": "pants",
                "reason": f"keyword:{pants_matches[0].group()}_first",
                "confidence": 1.0,
                "source": "keyword"
            }
        else:
            return {
                "category": "top",
                "reason": f"keyword:{upper_matches[0].group()}_first",
                "confidence": 1.0,
                "source": "keyword"
            }

    return None


def _fallback_policy(targets: Dict) -> Dict[str, Any]:
    """
    Fallback anchor determination using occasion + formality.
    """
    occasion = (targets.get("occasion") or "").lower()
    formality = targets.get("target_formality") or 5

    occasion_words = set(occasion.split())

    if occasion_words & ACTIVITY_PANTS_OCCASIONS:
        return {
            "category": "pants",
            "reason": f"activity_occasion:{occasion}",
            "confidence": 0.5,
            "source": "fallback"
        }

    if occasion_words & SOCIAL_UPPER_OCCASIONS:
        return {
            "category": "top",
            "reason": f"social_occasion:{occasion}",
            "confidence": 0.5,
            "source": "fallback"
        }

    if formality >= 6:
        return {
            "category": "top",
            "reason": "formal_default",
            "confidence": 0.5,
            "source": "fallback"
        }
    elif formality <= 4:
        return {
            "category": "pants",
            "reason": "casual_default",
            "confidence": 0.5,
            "source": "fallback"
        }
    else:
        return {
            "category": "top",
            "reason": "neutral_default",
            "confidence": 0.5,
            "source": "fallback"
        }


def determine_anchor(
    user_prompt: str,
    targets: Dict,
    user_profile: Optional[Dict] = None
) -> Optional[Dict]:
    """
    Determine outfit anchor using hybrid 3-tier approach.

    Tier 1: Explicit keywords (highest priority) - user said "jeans" or "sweater"
    Tier 2: LLM suggestion (if confident >= 0.6) - contextual understanding
    Tier 3: Deterministic fallback - occasion + formality rules
    """
    direction = determine_anchor_direction(targets, user_profile)

    # Tier 1: Check explicit keywords (highest priority)
    keyword_result = _check_explicit_keywords(user_prompt)
    if keyword_result:
        keyword_result['preferred_type'] = _infer_preferred_anchor_type(targets, user_profile)
        keyword_result['direction'] = direction
        logger.info(f"[ANCHOR] Tier 1 (keyword): {keyword_result['category']} - {keyword_result['reason']} "
                   f"(prefer: {keyword_result['preferred_type']}, direction: {direction})")
        return keyword_result

    # Tier 2: Validate and use LLM suggestion if confident
    llm_confidence = targets.get("anchor_confidence", 0)
    llm_category = targets.get("anchor_category")
    llm_reason = targets.get("anchor_reason", "unknown")

    if (
        isinstance(llm_confidence, (int, float)) and
        llm_confidence >= ANCHOR_CONFIDENCE_THRESHOLD and
        llm_category in ["top", "pants"]
    ):
        result = {
            "category": llm_category,
            "reason": f"llm:{llm_reason}",
            "confidence": llm_confidence,
            "source": "llm",
            "preferred_type": _infer_preferred_anchor_type(targets, user_profile),
            "direction": direction
        }
        logger.info(f"[ANCHOR] Tier 2 (LLM): {result['category']} - confidence={llm_confidence:.2f}, "
                   f"reason={llm_reason} (prefer: {result['preferred_type']}, direction: {direction})")
        return result

    # Tier 3: Fallback to deterministic rules
    result = _fallback_policy(targets)
    result['preferred_type'] = _infer_preferred_anchor_type(targets, user_profile)
    result['direction'] = direction
    logger.info(f"[ANCHOR] Tier 3 (fallback): {result['category']} - {result['reason']} "
               f"(prefer: {result['preferred_type']}, direction: {direction})")
    return result


def _infer_preferred_anchor_type(
    targets: Dict,
    user_profile: Optional[Dict] = None
) -> Optional[str]:
    """
    Infer whether a statement or base anchor is more appropriate.
    """
    formality = targets.get('target_formality', 5)
    risk_tolerance = targets.get('risk_tolerance', 0.5)

    style_prefs = user_profile.get('style_preferences', {}) if user_profile else {}
    overall_style = style_prefs.get('overall_style', '').lower()

    if formality >= 8:
        return 'base'

    if risk_tolerance < 0.3:
        return 'base'

    if risk_tolerance > 0.7 and formality <= 4:
        return 'statement'

    if 'minimalist' in overall_style or 'classic' in overall_style:
        return 'base'

    if 'bold' in overall_style or 'eclectic' in overall_style:
        return 'statement'

    return None


# =============================================================================
# LAYER SYSTEM HELPERS (Day 3)
# Functions for slot-based outfit composition using WEATHER_LAYER_RULES
# =============================================================================

def merge_and_score_candidates(
    clip_candidates: List[Dict],
    semantic_candidates: List[Dict],
    targets: Dict,
    excluded_ids: Optional[List[str]] = None,
    user_profile: Optional[Dict] = None,
    outcome_item_scores: Optional[Dict[str, float]] = None,
) -> List[Dict]:
    """
    Union and dedup CLIP + semantic candidates, then score each against targets.
    """
    from .scoring import score_item_against_targets

    excluded = set(str(i) for i in (excluded_ids or []))

    clip_sims = sorted([item.get('similarity', 0.0) for item in clip_candidates])
    median_sim = clip_sims[len(clip_sims) // 2] if clip_sims else 0.5

    seen_ids: set = {str(item.get('item_id', '')) for item in clip_candidates}
    candidates = list(clip_candidates)
    for item in semantic_candidates:
        iid = str(item.get('item_id', ''))
        if iid not in seen_ids:
            item['similarity'] = median_sim
            candidates.append(item)
            seen_ids.add(iid)

    if excluded:
        candidates = [c for c in candidates if str(c.get('item_id', '')) not in excluded]

    up = user_profile or {}
    for item in candidates:
        ts = score_item_against_targets(item, targets, up)
        item['target_score'] = ts
        sim = item.get('similarity', 0.5)
        base_composite = (0.2 * sim) + (0.8 * ts['composite_score'])

        if outcome_item_scores:
            iid = str(item.get('item_id', ''))
            outcome_adj = outcome_item_scores.get(iid, 0.0)
            base_composite += outcome_adj
            if outcome_adj != 0.0:
                item['_outcome_adjustment'] = outcome_adj

        item['composite_score'] = round(max(0.0, min(1.0, base_composite)), 4)

    candidates.sort(key=lambda x: x.get('composite_score', 0.0), reverse=True)
    return candidates


def get_candidates_for_layer(
    user_id: str,
    layer_position: str,
    targets: Dict,
    reference_embedding: Optional[list] = None,
    top_k: int = 10,
    excluded_item_ids: Optional[List[str]] = None,
    item_types: Optional[List[str]] = None,
    user_profile: Optional[Dict] = None,
    locked_items: Optional[Dict] = None,
    outcome_item_scores: Optional[Dict[str, float]] = None,
) -> List[Dict]:
    """
    Retrieve and score candidate items for a specific layer slot.
    """
    from methods.retrieval import get_matching_items_by_layer, get_semantic_candidates_by_layer
    from .profiles import _get_preferred_styles_for_occasion
    from .scoring import _USE_SEMANTIC_RETRIEVAL
    from . import MAX_TOP_K, _get_compat_db

    target_formality = targets.get('target_formality', 5)
    target_vibes = targets.get('target_vibes', [])
    occasion_str = targets.get('occasion', '')
    preferred_styles = _get_preferred_styles_for_occasion(occasion_str)

    _clip_top_k = min(top_k + len(excluded_item_ids or []), MAX_TOP_K)
    if not _USE_SEMANTIC_RETRIEVAL:
        _clip_top_k = min(_clip_top_k + 5, MAX_TOP_K)

    clip_candidates: List[Dict] = []
    if reference_embedding is not None:
        clip_candidates = get_matching_items_by_layer(
            user_id=user_id,
            layer_position=layer_position,
            target_embedding=reference_embedding,
            embedding_type='image',
            top_k=_clip_top_k,
        )
        for item in clip_candidates:
            item['_retrieval_source'] = 'clip'

    semantic_candidates: List[Dict] = []
    if _USE_SEMANTIC_RETRIEVAL:
        semantic_candidates = get_semantic_candidates_by_layer(
            user_id=user_id,
            layer_position=layer_position,
            styles=preferred_styles,
            vibes=target_vibes,
            formality_min=max(1, target_formality - 2),
            formality_max=min(10, target_formality + 2),
            limit=20,
        )
        for item in semantic_candidates:
            item['_retrieval_source'] = 'semantic'

    logger.debug(
        f"[LAYER:{layer_position}] {len(clip_candidates)} clip + "
        f"{len(semantic_candidates)} semantic candidates"
    )

    candidate_pool = merge_and_score_candidates(
        clip_candidates, semantic_candidates, targets,
        excluded_ids=excluded_item_ids,
        user_profile=user_profile,
        outcome_item_scores=outcome_item_scores,
    )

    # ---- Dislike enforcement ----
    _disliked_items = ((user_profile or {}).get('dislikes_constraints') or {}).get('items') or []
    if _disliked_items and candidate_pool:
        _norm_dislikes = {d.lower().strip().replace('_', ' ').replace('-', ' ') for d in _disliked_items}
        def _matches_dislike(item: Dict) -> bool:
            sd = item.get('semantic_data') or {}
            fields = [
                (sd.get('base_type') or '').lower().strip(),
                (item.get('item_type') or '').lower().strip(),
            ]
            for field_val in fields:
                if not field_val:
                    continue
                for dl in _norm_dislikes:
                    if dl in field_val:
                        return True
            return False
        _filtered = [c for c in candidate_pool if not _matches_dislike(c)]
        if len(_filtered) >= 2:
            if len(_filtered) < len(candidate_pool):
                logger.info(
                    f"[LAYER:{layer_position}] Dislike filter: {len(candidate_pool)} → {len(_filtered)} "
                    f"(removed {len(candidate_pool) - len(_filtered)} disliked items)"
                )
            candidate_pool = _filtered

    # ---- Compatibility graph boost ----
    if locked_items and candidate_pool:
        try:
            from services.compatibility import compute_context_boost, MIN_GRAPH_EDGES_FOR_BOOST
            locked_ids = [str(i['item_id']) for i in locked_items.values() if i]
            candidate_ids = [str(c['item_id']) for c in candidate_pool]
            edge_data = _get_compat_db().get_batch_compatibility(candidate_ids, locked_ids, user_id)

            if len(edge_data) >= MIN_GRAPH_EDGES_FOR_BOOST:
                for candidate in candidate_pool:
                    cid = str(candidate['item_id'])
                    edges = edge_data.get(cid)
                    if edges:
                        candidate['_graph_boost'] = compute_context_boost(edges, targets)

                candidate_pool = [
                    c for c in candidate_pool if c.get('_graph_boost', 1.0) >= 0.15
                ]

                graph_weight = 0.15
                original_weight = 1.0 - graph_weight
                for candidate in candidate_pool:
                    if '_graph_boost' in candidate:
                        candidate['composite_score'] = (
                            original_weight * candidate.get('composite_score', 0.0)
                            + graph_weight * candidate['_graph_boost']
                        )
                candidate_pool.sort(key=lambda x: x.get('composite_score', 0.0), reverse=True)
                logger.debug(
                    f"[LAYER:{layer_position}] Graph boost applied to "
                    f"{len(edge_data)} / {len(candidate_pool)} candidates"
                )
            else:
                logger.debug(
                    f"[LAYER:{layer_position}] Graph boost skipped — "
                    f"{len(edge_data)} candidates with edges "
                    f"(need {MIN_GRAPH_EDGES_FOR_BOOST})"
                )
        except Exception as e:
            logger.warning(f"Graph boost failed (non-blocking): {e}")

    return candidate_pool


def resolve_pick_one(
    pick_one_slots: List[str],
    layer_candidates: Dict[str, List[Dict]],
    targets: Dict,
) -> Optional[str]:
    """
    From a mutually-exclusive slot group, return the one whose top candidate
    has the highest composite_score.
    """
    best_slot: Optional[str] = None
    best_score: float = -1.0
    for slot in pick_one_slots:
        pool = layer_candidates.get(slot, [])
        if pool:
            top_score = pool[0].get('composite_score', 0.0)
            if top_score > best_score:
                best_score = top_score
                best_slot = slot
    if best_slot:
        logger.debug(f"[PICK_ONE] winner={best_slot!r} (score={best_score:.3f}) "
                     f"from {pick_one_slots}")
    return best_slot


def resolve_anchor_with_layers(
    anchor_item: Dict,
    layer_candidates: Dict[str, List[Dict]],
    rules: Dict,
) -> tuple:
    """
    Lock an anchor item into its layer slot so Phase 1 cross-product treats it
    as the fixed choice for that position.

    Returns:
        updated_candidates: layer_candidates with anchor's slot replaced by [anchor_item].
        updated_rules:      rules with anchor's slot removed from required/suggested/optional
    """
    from typing import Tuple

    anchor_layer = anchor_item.get('layer_position', 'base')

    if 'composite_score' not in anchor_item:
        anchor_item['composite_score'] = anchor_item.get('anchor_score', 0.5)

    updated_candidates = dict(layer_candidates)
    updated_candidates[anchor_layer] = [anchor_item]

    def _remove(slot_list: List[str]) -> List[str]:
        return [s for s in slot_list if s != anchor_layer]

    updated_rules = {
        'required':  rules.get('required', [])[:],
        'suggested': _remove(rules.get('suggested', [])),
        'optional':  _remove(rules.get('optional', [])),
        'pick_one':  _remove(rules.get('pick_one', [])),
        'excluded':  rules.get('excluded', []),
        '_anchor_slot': anchor_layer,
    }

    logger.debug(
        f"[ANCHOR→LAYERS] locked {anchor_item.get('item_id', 'unknown')[:8]} "
        f"into slot={anchor_layer!r}, updated required={updated_rules['required']}"
    )
    return updated_candidates, updated_rules
