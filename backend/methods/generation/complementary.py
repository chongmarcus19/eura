"""Complementary item suggestions — find items that pair well with a seed item."""

import logging
from typing import List, Dict, Optional

from methods.retrieval import get_matching_items, get_item_by_id
from services.computer_vision import tones_compatible, generate_text_embedding

logger = logging.getLogger(__name__)


def suggest_complementary_items(
    seed_item_id: Optional[str] = None,
    seed_embedding: Optional[List[float]] = None,
    seed_category: Optional[str] = None,
    seed_tone: Optional[str] = None,
    user_id: Optional[str] = None,
    category: Optional[str] = None,
    top_k: int = 5
) -> Dict:
    """
    Find items that complement a seed item.

    Args:
        seed_item_id: UUID of the seed item (if from database)
        seed_embedding: Embedding vector (if from frame analysis)
        seed_category: Category of seed item (required if using seed_embedding)
        seed_tone: Tone of seed item (optional, defaults to 'neutral')
        user_id: User ID (required if using seed_embedding)
        category: Optional category filter ('top', 'pants', etc.)
        top_k: Number of suggestions to return

    Returns:
        {
            'seed_item': {...} or None,
            'suggestions': [
                {
                    'item_id': str,
                    'category': str,
                    'similarity': float,
                    'tone': str,
                    'tone_compatible': bool,
                    ...
                },
                ...
            ]
        }

    Use Cases:
        - "What pants go with this grey hoodie?" (from closet)
        - "What goes well with this?" (holding item to camera)
        - Building outfit piece by piece
    """
    from . import _get_compat_db

    # Determine which mode: database item or frame embedding
    if seed_item_id:
        # Mode 1: Using existing closet item
        logger.info(f"Finding complementary items for {seed_item_id[:8]}...")

        # Get seed item
        seed_item = get_item_by_id(seed_item_id, include_image=True, include_embedding=True)

        if not seed_item:
            logger.error(f"Seed item not found: {seed_item_id}")
            return {
                'seed_item': None,
                'suggestions': [],
                'error': 'Seed item not found'
            }

        # Get seed item properties
        seed_embedding = seed_item['image_embedding']
        seed_tone = seed_item.get('semantic_data', {}).get('tone', 'neutral')
        seed_category = seed_item.get('category', '')
        user_id = seed_item.get('user_id')

        logger.info(f"Seed item: {seed_category}, tone: {seed_tone}")

    elif seed_embedding and seed_category and user_id:
        # Mode 2: Using frame-extracted embedding
        logger.info(f"Finding complementary items for frame-extracted {seed_category}...")

        seed_item = None
        seed_tone = seed_tone or 'neutral'

        logger.info(f"Seed from frame: {seed_category}, tone: {seed_tone}")

    else:
        logger.error("Must provide either seed_item_id OR (seed_embedding + seed_category + user_id)")
        return {
            'seed_item': None,
            'suggestions': [],
            'error': 'Invalid parameters'
        }

    # If seed_item_id is available, use the compatibility graph for real
    # multi-dimensional ranking instead of pure embedding similarity.
    if seed_item_id:
        try:
            from services.compatibility import get_top_partners
            graph_candidates = get_top_partners(
                item_id=seed_item_id,
                user_id=user_id,
                db=_get_compat_db(),
                layer=category,
                k=top_k * 2,
            )
            if graph_candidates:
                # Graph returned results — use them, still score tone below
                candidates = graph_candidates
                logger.info(
                    f"Complementary items via graph: {len(candidates)} candidates"
                )
            else:
                raise ValueError("graph returned no results — falling back")
        except Exception as e:
            logger.warning(f"Graph lookup failed, falling back to embedding search: {e}")
            # Fall back: infer category then use embedding search
            if not category:
                if seed_category == 'top':
                    category = 'pants'
                elif seed_category == 'pants':
                    category = 'top'
            candidates = get_matching_items(
                user_id=user_id,
                target_embedding=seed_embedding,
                top_k=top_k * 2,
                category=category,
            )
    else:
        # Frame-embedding mode: no item_id, use embedding search with category hint
        if not category:
            if seed_category == 'top':
                category = 'pants'
            elif seed_category == 'pants':
                category = 'top'
        candidates = get_matching_items(
            user_id=user_id,
            target_embedding=seed_embedding,
            top_k=top_k * 2,
            category=category,
        )

    # Score candidates by tone compatibility
    scored_suggestions = []
    for item in candidates:
        item_tone = item.get('semantic_data', {}).get('tone', 'neutral')
        tone_compatible = tones_compatible(seed_tone, item_tone)

        scored_suggestions.append({
            **item,
            'tone': item_tone,
            'tone_compatible': tone_compatible,
            'composite_score': item['similarity'] * (1.2 if tone_compatible else 0.8)
        })

    # Sort by composite score and take top K
    scored_suggestions.sort(key=lambda x: x['composite_score'], reverse=True)
    top_suggestions = scored_suggestions[:top_k]

    logger.info(f"Found {len(top_suggestions)} complementary items")

    return {
        'seed_item': seed_item,  # Will be None if using frame embedding
        'seed_category': seed_category,
        'suggestions': top_suggestions
    }


def _get_reference_embedding(seed_items: List[str], context: Dict, model, processor):
    """
    Get reference embedding for outfit search.

    Args:
        seed_items: Optional list of seed item IDs
        context: Extracted context dictionary
        model: FashionCLIP model
        processor: FashionCLIP processor

    Returns:
        reference_embedding: List of floats (512-dim)
    """
    if seed_items:
        seed_item = get_item_by_id(seed_items[0], include_embedding=True)
        if not seed_item:
            logger.error("Seed item not found")
            return None

        reference_embedding = seed_item['image_embedding']
        logger.info(f"Using seed item: {seed_item.get('category')}")
    else:
        context_text = f"{context['style']} {context['mood']} {context['occasion']}"
        reference_embedding = generate_text_embedding(context_text, model, processor)
        if hasattr(reference_embedding, 'tolist'):
            reference_embedding = reference_embedding.tolist()
        logger.info("Generated embedding from prompt context")

    return reference_embedding


def _get_candidate_items(
    user_id: str,
    reference_embedding: List[float],
    seed_items: List[str],
    top_k: int = 3,
    filters: Optional[Dict] = None
) -> Dict[str, List[Dict]]:
    """
    Get candidate items per category with optional filtering.
    """
    categories = {
        'top': [],
        'pants': []
    }

    seed_categories = {}
    if seed_items:
        for seed_id in seed_items:
            seed = get_item_by_id(seed_id, include_image=True, include_embedding=True)
            if seed:
                seed_categories[seed['category']] = seed

    exclude_item_ids = set(filters.get('exclude_items', [])) if filters else set()
    exclude_colors = set(c.lower() for c in filters.get('exclude_colors', [])) if filters else set()

    for category in ['top', 'pants']:
        if category in seed_categories:
            categories[category] = [seed_categories[category]]
            logger.info(f"Using seed {category}")
        else:
            fetch_count = top_k * 2 if filters else top_k
            candidates = get_matching_items(
                user_id=user_id,
                target_embedding=reference_embedding,
                top_k=fetch_count,
                category=category
            )

            if filters and (exclude_item_ids or exclude_colors):
                filtered_candidates = []
                for item in candidates:
                    if item['item_id'] in exclude_item_ids:
                        continue
                    item_color = item.get('color', '').lower()
                    if item_color in exclude_colors:
                        continue
                    filtered_candidates.append(item)
                    if len(filtered_candidates) >= top_k:
                        break
                categories[category] = filtered_candidates
                logger.info(f"Found {len(filtered_candidates)} {category} candidates after filtering")
            else:
                categories[category] = candidates
                logger.info(f"Found {len(candidates)} {category} candidates")

    return categories
