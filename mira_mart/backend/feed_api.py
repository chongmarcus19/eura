"""
Mira Mart - Feed API Extension

Provides item-first feed endpoints with filtering capabilities.
"""

from flask import jsonify, request
import logging
from typing import List, Dict, Any

from gaps import WARDROBE_GAPS, get_gap_by_id
from mock_closet import get_user_closet
from search_service import SearchService
from compatibility import get_compatible_closet_items

logger = logging.getLogger(__name__)


def get_all_items_for_feed(max_items_per_gap: int = 15) -> List[Dict[str, Any]]:
    """
    Fetch all items across all gaps for the feed.
    
    Args:
        max_items_per_gap: Maximum items to fetch per gap (default: 15 for testing)
    
    Returns:
        List of enriched item dictionaries
    """
    search_service = SearchService()
    all_items = []
    closet_items = get_user_closet()
    
    for gap in WARDROBE_GAPS:
        # Search for products
        products = search_service.search_products(
            query=gap.get_search_query(),
            brands=gap.brands,
            max_results=max_items_per_gap
        )
        
        # Enrich each product with gap and compatibility data
        for product in products:
            # Add gap metadata
            product['gap_id'] = gap.gap_id
            product['gap_title'] = gap.title
            product['category'] = gap.category
            product['color'] = gap.color
            
            # Find compatible closet items
            compatible = get_compatible_closet_items(
                product=product,
                closet_items=closet_items,
                max_items=5
            )
            
            # Add compatibility data
            product['closet_matches'] = [
                {
                    'id': item['item_id'],
                    'description': item['description'],
                    'brand': item['brand'],
                    'image_url': item['image_url'],
                    'compatibility_score': item['compatibility_score'],
                    'match_reason': item['match_reason']
                }
                for item in compatible
            ]
            
            # Add tags based on category and style
            tags = []
            if gap.category:
                tags.append(gap.category)
            if gap.color:
                tags.append(gap.color)
            
            # Add style tags based on brand
            if product.get('brand') in ['Nike', 'Adidas', 'Champion']:
                tags.append('casual')
                tags.append('athletic')
            elif product.get('brand') in ['Calvin Klein', "Macy's"]:
                tags.append('formal')
                tags.append('professional')
            else:
                tags.append('casual')
            
            product['tags'] = tags
            product['is_unique'] = False  # Can be enhanced with analysis later
            
            all_items.append(product)
    
    return all_items


def filter_items(
    items: List[Dict[str, Any]],
    gap_ids: List[str] = None,
    brands: List[str] = None,
    unique_only: bool = False
) -> List[Dict[str, Any]]:
    """
    Filter items based on criteria.
    
    Args:
        items: List of items to filter
        gap_ids: Filter by gap IDs
        brands: Filter by brands
        unique_only: Show only unique/statement pieces
    
    Returns:
        Filtered list of items
    """
    filtered = items
    
    # Filter by gap
    if gap_ids:
        filtered = [item for item in filtered if item.get('gap_id') in gap_ids]
    
    # Filter by brand
    if brands:
        filtered = [item for item in filtered if item.get('brand') in brands]
    
    # Filter by unique
    if unique_only:
        filtered = [item for item in filtered if item.get('is_unique')]
    
    return filtered


def register_feed_routes(app):
    """Register feed-related routes with Flask app"""
    
    @app.route('/api/feed', methods=['GET'])
    def api_get_feed():
        """
        Get all items for the feed with optional filters.
        
        Query params:
            gaps: Comma-separated gap IDs
            brands: Comma-separated brand names
            unique: 'true' to show only unique items
            max_per_gap: Maximum items per gap (default: 15)
        
        Returns:
            JSON with items array and metadata
        """
        try:
            # Parse query parameters
            gap_filter = request.args.get('gaps')
            gap_ids = gap_filter.split(',') if gap_filter else None
            
            brand_filter = request.args.get('brands')
            brands = brand_filter.split(',') if brand_filter else None
            
            unique_only = request.args.get('unique', '').lower() == 'true'
            max_per_gap = int(request.args.get('max_per_gap', 15))
            
            # Get all items
            items = get_all_items_for_feed(max_items_per_gap=max_per_gap)
            
            # Apply filters
            filtered_items = filter_items(
                items=items,
                gap_ids=gap_ids,
                brands=brands,
                unique_only=unique_only
            )
            
            # Get unique values for filter options
            all_gaps = list(set(item['gap_id'] for item in items))
            all_brands = list(set(item['brand'] for item in items))
            
            return jsonify({
                "success": True,
                "items": filtered_items,
                "count": len(filtered_items),
                "total_items": len(items),
                "filters": {
                    "available_gaps": all_gaps,
                    "available_brands": sorted(all_brands),
                    "applied_gaps": gap_ids or [],
                    "applied_brands": brands or [],
                    "unique_only": unique_only
                }
            })
        except Exception as e:
            logger.error(f"Error getting feed: {e}")
            return jsonify({
                "success": False,
                "error": str(e)
            }), 500
    
    @app.route('/api/feed/item/<product_id>', methods=['GET'])
    def api_get_feed_item(product_id):
        """
        Get details for a specific item in the feed.
        
        Args:
            product_id: Product identifier
        
        Returns:
            JSON with item details
        """
        try:
            # Get all items and find the matching one
            items = get_all_items_for_feed()
            item = next((i for i in items if i.get('product_id') == product_id), None)
            
            if not item:
                return jsonify({
                    "success": False,
                    "error": "Item not found"
                }), 404
            
            return jsonify({
                "success": True,
                "item": item
            })
        except Exception as e:
            logger.error(f"Error getting item {product_id}: {e}")
            return jsonify({
                "success": False,
                "error": str(e)
            }), 500
