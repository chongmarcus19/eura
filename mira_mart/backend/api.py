"""
Mira Mart - Flask API Backend (v2)

Connects to the main Mira backend for real closet data, gap analysis,
and integration scoring. Provides two-mode feed (starter / gap).

Endpoints:
  GET  /api/feed              — Main feed (starter or gap mode)
  GET  /api/feed/item/<id>    — Item detail with full integration scoring
  GET  /api/gaps              — Proxy real gaps from main backend
  GET  /api/closet/count      — Closet item count (mode detection)
  GET  /health                — Health check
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
