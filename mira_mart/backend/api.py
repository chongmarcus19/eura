"""
Mira Mart - Flask API Backend

Serves the single-page HTML prototype and provides endpoints for:
- Getting wardrobe gaps
- Searching products for a gap
- Getting compatibility matches
"""

from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
import logging
import os

try:
    from .feed_api import register_feed_routes
    from .mira_client import MiraClient
except ImportError:
    from feed_api import register_feed_routes
    from mira_client import MiraClient

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Initialize Flask app
app = Flask(__name__, static_folder='../static', static_url_path='/static')
CORS(app)

# Register feed routes
register_feed_routes(app)


def get_auth_token():
    """Extract Bearer token from request."""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return None


@app.route('/')
def home():
    """Serve the main HTML page"""
    return send_from_directory('..', 'index.html')


@app.route('/api/closet/count')
def api_get_closet_count():
    token = get_auth_token()
    if not token:
        return jsonify({"error": "Authentication required"}), 401
    try:
        client = MiraClient(token)
        count = client.get_closet_count()
        return jsonify({"success": True, "data": {"count": count}})
    except Exception as e:
        logger.error(f"Error getting closet count: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/gaps', methods=['GET'])
def api_get_gaps():
    token = get_auth_token()
    if not token:
        return jsonify({"error": "Authentication required"}), 401
    try:
        client = MiraClient(token)
        gaps = client.get_gaps()
        return jsonify({"success": True, "data": gaps})
    except Exception as e:
        logger.error(f"Error getting gaps: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/gaps/<gap_id>', methods=['GET'])
def api_get_gap(gap_id):
    """
    Get a specific gap by ID.
    
    Args:
        gap_id: Gap identifier
    
    Returns:
        JSON gap definition
    """
    try:
        gap = get_gap_by_id(gap_id)
        if not gap:
            return jsonify({
                "success": False,
                "error": "Gap not found"
            }), 404
        
        return jsonify({
            "success": True,
            "gap": gap.to_dict()
        })
    except Exception as e:
        logger.error(f"Error getting gap {gap_id}: {e}")
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@app.route('/api/gaps/<gap_id>/products', methods=['GET'])
def api_search_gap_products(gap_id):
    """
    Search for products matching a gap.
    
    Args:
        gap_id: Gap identifier
    
    Query params:
        max_results: Maximum results (default: 10)
    
    Returns:
        JSON with hero item and alternative products
    """
    try:
        gap = get_gap_by_id(gap_id)
        if not gap:
            return jsonify({
                "success": False,
                "error": "Gap not found"
            }), 404
        
        max_results = int(request.args.get('max_results', 10))
        
        # Search for products
        products = search_service.search_products(
            query=gap.get_search_query(),
            brands=gap.brands,
            max_results=max_results
        )
        
        # Add gap metadata to products
        for product in products:
            product['category'] = gap.category
            product['color'] = gap.color
        
        # Separate hero and alternatives
        hero = products[0] if products else None
        alternatives = products[1:] if len(products) > 1 else []
        
        return jsonify({
            "success": True,
            "gap": gap.to_dict(),
            "hero": hero,
            "alternatives": alternatives,
            "total_count": len(products)
        })
    except Exception as e:
        logger.error(f"Error searching products for gap {gap_id}: {e}")
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@app.route('/api/compatibility', methods=['POST'])
def api_get_compatibility():
    """
    Get compatible closet items for a product.
    
    Request body:
        {
            "product": {
                "category": "tops",
                "color": "white",
                ...
            },
            "user_id": "mock-user-001" (optional)
        }
    
    Returns:
        JSON with compatible closet items
    """
    try:
        data = request.json
        product = data.get('product')
        user_id = data.get('user_id', 'mock-user-001')
        
        if not product:
            return jsonify({
                "success": False,
                "error": "Product data required"
            }), 400
        
        # Get user's closet
        closet_items = get_user_closet(user_id)
        
        # Find compatible items
        compatible = get_compatible_closet_items(
            product=product,
            closet_items=closet_items,
            max_items=5
        )
        
        return jsonify({
            "success": True,
            "product": product,
            "compatible_items": compatible,
            "count": len(compatible)
        })
    except Exception as e:
        logger.error(f"Error getting compatibility: {e}")
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@app.route('/api/closet', methods=['GET'])
def api_get_closet():
    """
    Get user's closet items.
    
    Query params:
        user_id: User identifier (default: mock-user-001)
    
    Returns:
        JSON array of closet items
    """
    try:
        user_id = request.args.get('user_id', 'mock-user-001')
        closet_items = get_user_closet(user_id)
        
        return jsonify({
            "success": True,
            "items": closet_items,
            "count": len(closet_items)
        })
    except Exception as e:
        logger.error(f"Error getting closet: {e}")
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({
        "status": "healthy",
        "service": "Mira Mart API",
        "version": "1.0.0"
    })


if __name__ == '__main__':
    port = int(os.getenv('PORT', 5001))
    debug = os.getenv('FLASK_ENV') == 'development'
    
    logger.info(f"Starting Mira Mart API on port {port}")
    logger.info(f"Debug mode: {debug}")
    
    app.run(host='0.0.0.0', port=port, debug=debug)
