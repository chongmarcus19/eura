"""
Retrieval methods for Mira closet system.
Provides atomic functions for fetching items, embeddings, and user preferences.
"""

from typing import List, Dict, Optional
import logging
from pathlib import Path
import sys

# Add backend to path for imports
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from services.storage.closet_db import ClosetDatabase

logger = logging.getLogger(__name__)

# Lazy-loaded DB connection
_db = None

def _get_db():
    """Get or create database connection"""
    global _db
    if _db is None:
        _db = ClosetDatabase()
    return _db


def get_item_by_id(
    item_id: str,
    include_image: bool = False,
    include_embedding: bool = False
) -> Optional[Dict]:
    """
    Retrieve a single item by its ID.
    
    Args:
        item_id: UUID of the closet item
        include_image: If True, includes binary image data (~25KB)
        include_embedding: If True, includes image and text embeddings
    
    Returns:
        Dictionary with item data, or None if not found
    """
    db = _get_db()
    item = db.get_item(item_id, include_image=include_image, include_embedding=include_embedding)
    
    if item is None:
        logger.warning(f"Item not found: {item_id}")
        return None
    
    # Strip heavy data if not requested
    if not include_image:
        item.pop('image_data', None)
    
    if not include_embedding:
        item.pop('image_embedding', None)
        item.pop('text_embedding', None)
    
    return item


def get_closet_items(
    user_id: str,
    lifecycle_states: List[str] = None,
    category: Optional[str] = None,
    color: Optional[str] = None,
    style: Optional[str] = None,
    season: Optional[str] = None,
    material: Optional[str] = None,
    limit: Optional[int] = None,
    include_images: bool = False,
    include_embeddings: bool = False
) -> List[Dict]:
    """
    Retrieve items from user's closet with flexible filtering.
    
    Args:
        user_id: UUID of the user
        lifecycle_states: List of states to include.
                         None = ['ACTIVE', 'ARCHIVED', 'OFFBOARDING'] (excludes REMOVED)
        category: Filter by category (e.g., 'top', 'pants')
        color: Filter by color
        style: Filter by style (e.g., 'casual', 'formal')
        season: Filter by season
        material: Filter by material (e.g., 'cotton', 'denim', 'leather')
        limit: Maximum number of items to return
        include_images: If True, includes binary image data
        include_embeddings: If True, includes embeddings
    
    Returns:
        List of item dictionaries matching filters
    """
    db = _get_db()
    
    # Fetch from database with filters
    items = db.get_user_items(
        user_id=user_id,
        lifecycle_states=lifecycle_states,
        category=category,
        color=color,
        style=style,
        season=season,
        material=material,
        limit=limit,
        include_images=include_images,
        include_embeddings=include_embeddings,
    )
    
    # Strip heavy data if not requested
    if not include_images or not include_embeddings:
        for item in items:
            if not include_images:
                item.pop('image_data', None)
                item.pop('display_image_data', None)
            else:
                # For frontend, use display image (JPG with blurred background)
                # Remove backend image to save bandwidth
                item.pop('image_data', None)
            if not include_embeddings:
                item.pop('image_embedding', None)
                item.pop('text_embedding', None)
    
    return items


def count_active_items(user_id: str) -> int:
    """Return the number of ACTIVE closet items via a lightweight DB count query."""
    db = _get_db()
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) FROM closet_items WHERE user_id = %s AND lifecycle_state = 'ACTIVE'",
            (user_id,)
        )
        result = cursor.fetchone()
        return result['count'] if result else 0


def get_matching_items(
    user_id: str,
    target_embedding: List[float],
    embedding_type: str = "image",
    category: Optional[str] = None,
    top_k: int = 5,
    min_similarity: float = 0.5
) -> List[Dict]:
    """
    Find items with similar embeddings (visual or semantic similarity).
    
    Args:
        user_id: UUID of the user
        target_embedding: Pre-computed 512-dim FashionCLIP embedding
        embedding_type: Which embedding to search - "image" or "text"
        category: Optional filter by category
        top_k: Maximum number of results to return
        min_similarity: Minimum similarity threshold (0.0 to 1.0)
    
    Returns:
        List of items ranked by similarity, each with 'similarity' score
    
    Use Cases:
        - Image similarity: Upload photo → Find similar looking items
        - Text similarity: "Cozy sweater" → Find semantically similar items
        - Item similarity: Given item → Find more like it
    
    Note: This finds SIMILAR items, not complementary ones.
    Embeddings must be generated externally (see services/computer_vision/)
    """
    db = _get_db()
    
    if embedding_type == "image":
        # Use existing DB image similarity search
        results = db.search_similar_items(
            user_id=user_id,
            query_embedding=target_embedding,
            category=category,
            limit=top_k
        )
    elif embedding_type == "text":
        # Text similarity search (uses text_embedding column)
        results = db.search_similar_items_text(
            user_id=user_id,
            query_embedding=target_embedding,
            category=category,
            limit=top_k
        )
    else:
        raise ValueError(f"Invalid embedding_type: {embedding_type}. Use 'image' or 'text'")
    
    # Filter by minimum similarity threshold
    filtered_results = [r for r in results if r.get('similarity', 0) >= min_similarity]
    
    return filtered_results


# ==================== SEMANTIC RETRIEVAL ====================

def get_semantic_candidates(
    user_id: str,
    category: str = None,
    styles: list = None,
    vibes: list = None,
    formality_min: int = None,
    formality_max: int = None,
    limit: int = 20
) -> List[Dict]:
    """
    Find items matching semantic criteria (style, vibes, formality range).
    Complements get_matching_items() which uses pure embedding similarity.
    """
    db = _get_db()
    return db.search_items_semantic(
        user_id=user_id,
        category=category,
        styles=styles,
        vibes=vibes,
        formality_min=formality_min,
        formality_max=formality_max,
        limit=limit
    )


# ==================== LAYER-AWARE RETRIEVAL ====================
# Mirrors get_matching_items / get_semantic_candidates but filters on
# layer_position instead of category. Used by the layering generation system.

def get_matching_items_by_layer(
    user_id: str,
    layer_position: str,
    target_embedding: List[float] = None,
    embedding_type: str = "image",
    top_k: int = 10,
    min_similarity: float = 0.3,
) -> List[Dict]:
    """
    Find items with similar embeddings filtered by layer_position.

    Mirrors get_matching_items() but queries WHERE layer_position = X
    instead of WHERE category = X. When no target_embedding is provided,
    returns all active items at that layer position (for fallback/flex).

    Args:
        user_id: UUID of the user
        layer_position: One of 'under','base','mid','outer','bottom','full','feet','accent'
        target_embedding: Optional 512-dim FashionCLIP embedding for similarity ranking
        embedding_type: 'image' or 'text' (default 'image')
        top_k: Max results
        min_similarity: Minimum similarity threshold (applied only when embedding provided)

    Returns:
        List of items with 'similarity' score, sorted descending
    """
    db = _get_db()

    if target_embedding is None:
        # No embedding — return all items at this layer position
        return db.search_items_semantic_by_layer(
            user_id=user_id,
            layer_position=layer_position,
            limit=top_k,
        )

    if embedding_type == "image":
        results = db.search_similar_items_by_layer(
            user_id=user_id,
            query_embedding=target_embedding,
            layer_position=layer_position,
            limit=top_k,
        )
    elif embedding_type == "text":
        results = db.search_similar_items_text_by_layer(
            user_id=user_id,
            query_embedding=target_embedding,
            layer_position=layer_position,
            limit=top_k,
        )
    else:
        raise ValueError(f"Invalid embedding_type: {embedding_type}")

    return [r for r in results if r.get('similarity', 0) >= min_similarity]


def get_semantic_candidates_by_layer(
    user_id: str,
    layer_position: str,
    styles: list = None,
    vibes: list = None,
    formality_min: int = None,
    formality_max: int = None,
    limit: int = 20,
) -> List[Dict]:
    """
    Find items matching semantic criteria filtered by layer_position.
    Mirrors get_semantic_candidates() but queries by layer_position.
    """
    db = _get_db()
    return db.search_items_semantic_by_layer(
        user_id=user_id,
        layer_position=layer_position,
        styles=styles,
        vibes=vibes,
        formality_min=formality_min,
        formality_max=formality_max,
        limit=limit,
    )


# ==================== DUPLICATE DETECTION ====================

# Default threshold for duplicate detection
# 0.94 = very high similarity, likely same physical item
# Higher = stricter (fewer false positives, might miss some duplicates)
# Lower = catches more duplicates but more false positives
DUPLICATE_SIMILARITY_THRESHOLD = 0.94


def check_duplicate_item(
    user_id: str,
    image_embedding: List[float],
    threshold: float = DUPLICATE_SIMILARITY_THRESHOLD
) -> Optional[Dict]:
    """
    Check if a new item is a near-duplicate of an existing closet item.
    
    This is DIFFERENT from get_matching_items/search_similar_items:
    - get_matching_items: finds stylistically similar items for outfit building (threshold ~0.5-0.8)
    - check_duplicate_item: finds the SAME physical item to prevent duplicates (threshold ~0.92+)
    
    Args:
        user_id: User's UUID
        image_embedding: 512-dim FashionCLIP embedding of the new item
        threshold: Similarity threshold for duplicate detection (default 0.92)
                  - 0.95+ = extremely strict (almost identical images)
                  - 0.92 = strict (same item, different lighting/angle)
                  - 0.88 = moderate (catches slight variations)
                  - <0.85 = too loose (will flag similar but different items)
    
    Returns:
        Dict with duplicate info if found, None otherwise:
        {
            'is_duplicate': True,
            'item_id': str,
            'similarity': float,
            'similarity_pct': int,        # 0-100 for display
            'display_name': str,
            'category': str,
            'color': str,
            'message': str                # Human-readable message
        }
    
    Example:
        >>> result = check_duplicate_item(user_id, new_embedding)
        >>> if result:
        ...     print(result['message'])
        "This looks like your existing grey hoodie (94% match)"
    """
    db = _get_db()
    
    # Get the single most similar item from DB
    most_similar = db.get_most_similar_item(user_id, image_embedding)
    
    if most_similar is None:
        # No items in closet yet
        return None
    
    similarity = most_similar.get('similarity', 0)
    
    if similarity < threshold:
        # Not similar enough to be a duplicate
        logger.debug(f"Most similar item has {similarity:.2%} similarity, below threshold {threshold:.2%}")
        return None
    
    # It's a duplicate! Format the response
    semantic_data = most_similar.get('semantic_data', {}) or {}
    display_name = semantic_data.get('display_name') or \
                   f"{most_similar.get('color', '')} {most_similar.get('category', 'item')}".strip()
    
    similarity_pct = int(similarity * 100)
    
    logger.info(f"🔄 Duplicate detected: matches '{display_name}' ({similarity_pct}%)")
    
    return {
        'is_duplicate': True,
        'item_id': str(most_similar['item_id']),
        'similarity': similarity,
        'similarity_pct': similarity_pct,
        'display_name': display_name,
        'category': most_similar.get('category'),
        'color': most_similar.get('color'),
        'message': f"This looks like your existing {display_name} ({similarity_pct}% match)"
    }


def get_items_by_ids(
    item_ids: List[str],
    include_images: bool = False,
    include_embeddings: bool = False
) -> List[Dict]:
    """
    Batch fetch multiple items at once (efficient for outfit retrieval).
    
    Args:
        item_ids: List of item UUIDs to fetch
        include_images: If True, includes binary image data
        include_embeddings: If True, includes embeddings
    
    Returns:
        List of items in same order as input IDs (skips missing items)
    
    Use Cases:
        - Retrieve all items in an outfit from junction table
        - Batch operations more efficient than multiple get_item_by_id() calls
    """
    if not item_ids:
        return []

    db = _get_db()
    batch = db.get_items_batch(item_ids, include_embeddings=include_embeddings,
                               include_images=include_images)

    items = []
    for item_id in item_ids:
        item_id_str = str(item_id)
        if item_id_str in batch:
            items.append(batch[item_id_str])
        else:
            logger.warning(f"Item not found in batch fetch: {item_id}")

    return items


def get_outfit_with_items(
    outfit_id: str,
    include_images: bool = False,
    include_embeddings: bool = False
) -> Optional[Dict]:
    """
    Get complete outfit with all item details in one call.
    
    Args:
        outfit_id: UUID of the outfit
        include_images: If True, includes item images
        include_embeddings: If True, includes item embeddings
    
    Returns:
        Dictionary with outfit metadata and full item details:
        {
            'outfit_id': '...',
            'user_id': '...',
            'score': 9.0,
            'event': 'Business Meeting',
            'reasoning': '...',
            'items': [
                {'item_id': '...', 'category': 'top', ...},
                {'item_id': '...', 'category': 'pants', ...},
            ]
        }
    """
    db = _get_db()
    
    # Get outfit metadata
    outfit = db.get_outfit(outfit_id)
    if not outfit:
        logger.warning(f"Outfit not found: {outfit_id}")
        return None
    
    # Get item IDs from junction table
    item_ids = db.get_outfit_items(outfit_id)
    
    # Batch fetch all items
    items = get_items_by_ids(item_ids, include_images, include_embeddings)
    
    # Add items to outfit
    outfit['items'] = items
    outfit['item_count'] = len(items)
    
    return outfit


def get_user_preferences(user_id: str) -> Optional[Dict]:
    """
    Get user's style and color preferences for personalized recommendations.
    
    Args:
        user_id: UUID of the user
    
    Returns:
        Dictionary with user profile including style_preferences and color_preferences:
        {
            'user_id': '...',
            'name': 'Alice',
            'style_preferences': {'styles': ['minimalist', 'casual'], ...},
            'color_preferences': {'preferred_colors': ['black', 'white'], ...},
            'created_at': '...',
            'updated_at': '...'
        }
        
        Returns None if user not found.
    
    Use Cases:
        - Personalize outfit suggestions based on user's style
        - Filter recommendations by preferred colors
        - Understand user's fashion taste for AI-driven styling
    """
    db = _get_db()
    user = db.get_user(user_id)
    
    if user is None:
        logger.warning(f"User not found: {user_id}")
        return None
    
    # Fetch style preferences from user_style_dna table
    style_data = db.get_user_style_preferences(user_id)
    if style_data:
        user['style_preferences'] = style_data.get('style_preferences', {})
        user['color_preferences'] = style_data.get('color_preferences', {})
    else:
        user['style_preferences'] = {}
        user['color_preferences'] = {}
    
    return user


def get_user_outfits(user_id: str, limit: int = 20) -> List[Dict]:
    """
    Get user's outfit history for analysis (e.g., wear frequency for anchor classification).
    
    Args:
        user_id: UUID of the user
        limit: Maximum number of recent outfits to return
        
    Returns:
        List of outfit dicts with item_ids:
        [
            {
                'outfit_id': '...',
                'user_id': '...',
                'item_ids': ['id1', 'id2', ...],
                'created_at': '...',
                ...
            }
        ]
    """
    db = _get_db()
    return db.get_user_outfits(user_id, limit=limit)


def get_outfits_by_event(
    user_id: str,
    event: str,
    limit: int = 10,
    include_items: bool = False
) -> List[Dict]:
    """
    Find past outfits for a specific event/occasion.
    
    Args:
        user_id: UUID of the user
        event: Event name to filter by (e.g., 'Business Meeting', 'Casual Outing')
        limit: Maximum number of outfits to return
        include_items: If True, includes full item details for each outfit
    
    Returns:
        List of outfit dictionaries matching the event, sorted by most recent first:
        [
            {
                'outfit_id': '...',
                'user_id': '...',
                'score': 9.0,
                'event': 'Business Meeting',
                'reasoning': '...',
                'context': {...},
                'items': [...] (if include_items=True)
            },
            ...
        ]
    
    Use Cases:
        - "Show me what I wore to job interviews before"
        - Find proven outfits for recurring events
        - Learn from past successful outfit choices
        - Avoid repeating the same outfit too frequently
    """
    db = _get_db()
    
    # Get all user outfits
    all_outfits = db.get_user_outfits(user_id, limit=100)  # Get larger batch to filter
    
    # Filter by event (case-insensitive match)
    event_lower = event.lower()
    filtered_outfits = [
        outfit for outfit in all_outfits 
        if outfit.get('event') and event_lower in outfit['event'].lower()
    ]
    
    # Apply limit
    filtered_outfits = filtered_outfits[:limit]
    
    # Add full item details if requested
    if include_items:
        for outfit in filtered_outfits:
            item_ids_raw = outfit.get('item_ids', [])
            
            # Parse PostgreSQL array string to Python list
            if isinstance(item_ids_raw, str):
                # Remove curly braces and split by comma
                item_ids = item_ids_raw.strip('{}').split(',') if item_ids_raw else []
            else:
                item_ids = item_ids_raw if item_ids_raw else []
            
            if item_ids:
                outfit['items'] = get_items_by_ids(item_ids)
    
    return filtered_outfits
