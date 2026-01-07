#!/usr/bin/env python3
"""
Mira Backend API Server - Mock/Development Server
Provides all endpoints required by the iOS and frontend applications
"""

from flask import Flask, request, jsonify
from flask_cors import CORS
import json
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import os

app = Flask(__name__)
CORS(app)

# In-memory data storage (for development only)
users_db: Dict[str, dict] = {}
closet_items_db: Dict[str, List[dict]] = {}  # user_id -> items
outfits_db: Dict[str, List[dict]] = {}  # user_id -> outfits
scheduled_outfits_db: Dict[str, List[dict]] = {}  # user_id -> scheduled

# Authentication tokens (simple JWT-like mock)
active_tokens: Dict[str, str] = {}  # token -> user_id

def generate_token():
    """Generate a mock JWT token"""
    return f"token_{uuid.uuid4().hex[:32]}"

def require_auth(f):
    """Decorator to require authentication"""
    def decorated(*args, **kwargs):
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            return jsonify({'error': 'Missing or invalid authorization header'}), 401
        
        token = auth_header[7:]  # Remove 'Bearer '
        if token not in active_tokens:
            return jsonify({'error': 'Invalid token'}), 401
        
        # Add user_id to kwargs
        kwargs['user_id'] = active_tokens[token]
        return f(*args, **kwargs)
    
    decorated.__name__ = f.__name__
    return decorated

# ============================================================================
# AUTHENTICATION ENDPOINTS
# ============================================================================

@app.route('/auth/register', methods=['POST'])
def register():
    """Register a new user"""
    data = request.json or {}
    
    if not all(k in data for k in ['email', 'password', 'name']):
        return jsonify({'error': 'Missing required fields: email, password, name'}), 400
    
    email = data['email']
    
    # Check if user already exists
    if any(u['email'] == email for u in users_db.values()):
        return jsonify({'error': 'User already exists'}), 409
    
    # Create user
    user_id = str(uuid.uuid4())
    users_db[user_id] = {
        'id': user_id,
        'email': email,
        'password': data['password'],  # WARNING: Never store plain passwords in production!
        'name': data['name'],
        'profileImage': None,
        'styleProfile': None,
        'createdAt': datetime.now().isoformat(),
    }
    
    # Initialize user's closet and outfits
    closet_items_db[user_id] = []
    outfits_db[user_id] = []
    scheduled_outfits_db[user_id] = []
    
    # Generate token
    token = generate_token()
    active_tokens[token] = user_id
    
    return jsonify({
        'user': users_db[user_id],
        'accessToken': token,
        'refreshToken': f"refresh_{token}",
    }), 201

@app.route('/auth/login', methods=['POST'])
def login():
    """Login a user"""
    data = request.json or {}
    
    if not all(k in data for k in ['email', 'password']):
        return jsonify({'error': 'Missing required fields: email, password'}), 400
    
    # Find user
    user = None
    user_id = None
    for uid, u in users_db.items():
        if u['email'] == data['email'] and u['password'] == data['password']:
            user = u
            user_id = uid
            break
    
    if not user:
        return jsonify({'error': 'Invalid email or password'}), 401
    
    # Generate token
    token = generate_token()
    active_tokens[token] = user_id
    
    return jsonify({
        'user': user,
        'accessToken': token,
        'refreshToken': f"refresh_{token}",
    }), 200

@app.route('/auth/logout', methods=['POST'])
@require_auth
def logout(user_id):
    """Logout a user"""
    # Find and remove user's token
    for token, uid in list(active_tokens.items()):
        if uid == user_id:
            del active_tokens[token]
            break
    
    return jsonify({'message': 'Logged out successfully'}), 200

# ============================================================================
# USER PROFILE ENDPOINTS
# ============================================================================

@app.route('/user/profile', methods=['GET'])
@require_auth
def get_profile(user_id):
    """Get current user's profile"""
    user = users_db.get(user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404
    
    return jsonify(user), 200

@app.route('/user/profile', methods=['PUT'])
@require_auth
def update_profile(user_id):
    """Update user's profile"""
    user = users_db.get(user_id)
    if not user:
        return jsonify({'error': 'User not found'}), 404
    
    data = request.json or {}
    
    # Update allowed fields
    if 'name' in data:
        user['name'] = data['name']
    if 'profileImage' in data:
        user['profileImage'] = data['profileImage']
    if 'styleProfile' in data:
        user['styleProfile'] = data['styleProfile']
    
    user['updatedAt'] = datetime.now().isoformat()
    
    return jsonify(user), 200

# ============================================================================
# CLOSET ENDPOINTS
# ============================================================================

@app.route('/closet/items', methods=['GET'])
@require_auth
def get_closet_items(user_id):
    """Get user's closet items with pagination"""
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 20, type=int)
    category = request.args.get('category')
    
    items = closet_items_db.get(user_id, [])
    
    # Filter by category if provided
    if category:
        items = [i for i in items if i['category'] == category]
    
    # Pagination
    total = len(items)
    total_pages = (total + limit - 1) // limit
    start = (page - 1) * limit
    paginated_items = items[start:start + limit]
    
    return jsonify({
        'data': paginated_items,
        'pagination': {
            'page': page,
            'limit': limit,
            'total': total,
            'totalPages': total_pages,
            'hasMore': page < total_pages,
        }
    }), 200

@app.route('/closet/items', methods=['POST'])
@require_auth
def create_closet_item(user_id):
    """Create a new closet item"""
    data = request.json or {}
    
    if 'name' not in data or 'category' not in data:
        return jsonify({'error': 'Missing required fields: name, category'}), 400
    
    item = {
        'id': str(uuid.uuid4()),
        'userId': user_id,
        'name': data['name'],
        'category': data['category'],
        'color': data.get('color', 'unknown'),
        'brand': data.get('brand'),
        'season': data.get('season', []),
        'tags': data.get('tags', []),
        'imageUrl': data.get('image'),  # Base64 image data
        'isFavorite': False,
        'timesWorn': 0,
        'lastWorn': None,
        'createdAt': datetime.now().isoformat(),
        'updatedAt': datetime.now().isoformat(),
    }
    
    if user_id not in closet_items_db:
        closet_items_db[user_id] = []
    
    closet_items_db[user_id].append(item)
    
    return jsonify(item), 201

@app.route('/closet/items/<item_id>', methods=['GET'])
@require_auth
def get_closet_item(user_id, item_id):
    """Get a specific closet item"""
    items = closet_items_db.get(user_id, [])
    item = next((i for i in items if i['id'] == item_id), None)
    
    if not item:
        return jsonify({'error': 'Item not found'}), 404
    
    return jsonify(item), 200

@app.route('/closet/items/<item_id>', methods=['PUT'])
@require_auth
def update_closet_item(user_id, item_id):
    """Update a closet item"""
    items = closet_items_db.get(user_id, [])
    item = next((i for i in items if i['id'] == item_id), None)
    
    if not item:
        return jsonify({'error': 'Item not found'}), 404
    
    data = request.json or {}
    
    # Update allowed fields
    for key in ['name', 'category', 'color', 'brand', 'season', 'tags']:
        if key in data:
            item[key] = data[key]
    
    item['updatedAt'] = datetime.now().isoformat()
    
    return jsonify(item), 200

@app.route('/closet/items/<item_id>', methods=['DELETE'])
@require_auth
def delete_closet_item(user_id, item_id):
    """Delete a closet item"""
    items = closet_items_db.get(user_id, [])
    item = next((i for i in items if i['id'] == item_id), None)
    
    if not item:
        return jsonify({'error': 'Item not found'}), 404
    
    items.remove(item)
    
    return '', 204

@app.route('/closet/items/<item_id>/favorite', methods=['POST'])
@require_auth
def toggle_favorite(user_id, item_id):
    """Toggle favorite status for an item"""
    items = closet_items_db.get(user_id, [])
    item = next((i for i in items if i['id'] == item_id), None)
    
    if not item:
        return jsonify({'error': 'Item not found'}), 404
    
    item['isFavorite'] = not item.get('isFavorite', False)
    
    return jsonify(item), 200

@app.route('/closet/items/<item_id>/wear', methods=['POST'])
@require_auth
def record_wear(user_id, item_id):
    """Record that an item was worn"""
    items = closet_items_db.get(user_id, [])
    item = next((i for i in items if i['id'] == item_id), None)
    
    if not item:
        return jsonify({'error': 'Item not found'}), 404
    
    data = request.json or {}
    item['lastWorn'] = data.get('date', datetime.now().isoformat())
    item['timesWorn'] = item.get('timesWorn', 0) + 1
    
    return jsonify(item), 200

@app.route('/closet/categories', methods=['GET'])
@require_auth
def get_categories(user_id):
    """Get category summary with counts"""
    items = closet_items_db.get(user_id, [])
    
    categories = {}
    for item in items:
        cat = item.get('category', 'other')
        categories[cat] = categories.get(cat, 0) + 1
    
    result = [{'name': name, 'count': count} for name, count in sorted(categories.items())]
    
    return jsonify(result), 200

# ============================================================================
# OUTFIT ENDPOINTS
# ============================================================================

@app.route('/outfits', methods=['GET'])
@require_auth
def get_outfits(user_id):
    """Get user's outfits with pagination"""
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 20, type=int)
    
    outfits = outfits_db.get(user_id, [])
    
    # Pagination
    total = len(outfits)
    total_pages = (total + limit - 1) // limit
    start = (page - 1) * limit
    paginated_outfits = outfits[start:start + limit]
    
    return jsonify({
        'data': paginated_outfits,
        'pagination': {
            'page': page,
            'limit': limit,
            'total': total,
            'totalPages': total_pages,
            'hasMore': page < total_pages,
        }
    }), 200

@app.route('/outfits', methods=['POST'])
@require_auth
def create_outfit(user_id):
    """Create a new outfit"""
    data = request.json or {}
    
    if 'name' not in data or 'itemIds' not in data:
        return jsonify({'error': 'Missing required fields: name, itemIds'}), 400
    
    outfit = {
        'id': str(uuid.uuid4()),
        'userId': user_id,
        'name': data['name'],
        'itemIds': data['itemIds'],
        'items': [],  # Could populate with actual items
        'occasion': data.get('occasion'),
        'season': data.get('season'),
        'tags': data.get('tags', []),
        'isFavorite': False,
        'rating': None,
        'createdAt': datetime.now().isoformat(),
        'updatedAt': datetime.now().isoformat(),
    }
    
    if user_id not in outfits_db:
        outfits_db[user_id] = []
    
    outfits_db[user_id].append(outfit)
    
    return jsonify(outfit), 201

@app.route('/outfits/<outfit_id>', methods=['GET'])
@require_auth
def get_outfit(user_id, outfit_id):
    """Get a specific outfit"""
    outfits = outfits_db.get(user_id, [])
    outfit = next((o for o in outfits if o['id'] == outfit_id), None)
    
    if not outfit:
        return jsonify({'error': 'Outfit not found'}), 404
    
    return jsonify(outfit), 200

@app.route('/outfits/<outfit_id>', methods=['PUT'])
@require_auth
def update_outfit(user_id, outfit_id):
    """Update an outfit"""
    outfits = outfits_db.get(user_id, [])
    outfit = next((o for o in outfits if o['id'] == outfit_id), None)
    
    if not outfit:
        return jsonify({'error': 'Outfit not found'}), 404
    
    data = request.json or {}
    
    for key in ['name', 'itemIds', 'occasion', 'season', 'tags']:
        if key in data:
            outfit[key] = data[key]
    
    outfit['updatedAt'] = datetime.now().isoformat()
    
    return jsonify(outfit), 200

@app.route('/outfits/<outfit_id>', methods=['DELETE'])
@require_auth
def delete_outfit(user_id, outfit_id):
    """Delete an outfit"""
    outfits = outfits_db.get(user_id, [])
    outfit = next((o for o in outfits if o['id'] == outfit_id), None)
    
    if not outfit:
        return jsonify({'error': 'Outfit not found'}), 404
    
    outfits.remove(outfit)
    
    return '', 204

@app.route('/outfits/<outfit_id>/favorite', methods=['POST'])
@require_auth
def toggle_outfit_favorite(user_id, outfit_id):
    """Toggle favorite status for an outfit"""
    outfits = outfits_db.get(user_id, [])
    outfit = next((o for o in outfits if o['id'] == outfit_id), None)
    
    if not outfit:
        return jsonify({'error': 'Outfit not found'}), 404
    
    outfit['isFavorite'] = not outfit.get('isFavorite', False)
    
    return jsonify(outfit), 200

@app.route('/outfits/<outfit_id>/rate', methods=['POST'])
@require_auth
def rate_outfit(user_id, outfit_id):
    """Rate an outfit"""
    outfits = outfits_db.get(user_id, [])
    outfit = next((o for o in outfits if o['id'] == outfit_id), None)
    
    if not outfit:
        return jsonify({'error': 'Outfit not found'}), 404
    
    data = request.json or {}
    outfit['rating'] = data.get('rating')
    
    return jsonify(outfit), 200

@app.route('/outfits/generate', methods=['POST'])
@require_auth
def generate_outfit(user_id):
    """Generate an outfit with AI (mock)"""
    data = request.json or {}
    
    items = closet_items_db.get(user_id, [])
    if len(items) < 3:
        return jsonify({'error': 'Not enough items in closet to generate outfit'}), 400
    
    # Just return a random selection of items
    selected_items = items[:min(3, len(items))]
    
    outfit = {
        'id': str(uuid.uuid4()),
        'userId': user_id,
        'name': f"Generated - {data.get('occasion', 'Casual')}",
        'itemIds': [item['id'] for item in selected_items],
        'items': selected_items,
        'occasion': data.get('occasion'),
        'season': data.get('season'),
        'tags': ['generated'],
        'isFavorite': False,
        'rating': None,
        'createdAt': datetime.now().isoformat(),
        'updatedAt': datetime.now().isoformat(),
    }
    
    return jsonify(outfit), 200

@app.route('/outfits/randomize', methods=['POST'])
@require_auth
def randomize_outfit(user_id):
    """Get a random outfit suggestion"""
    items = closet_items_db.get(user_id, [])
    if len(items) < 2:
        return jsonify({'error': 'Not enough items in closet'}), 400
    
    import random
    num_items = random.randint(2, min(5, len(items)))
    selected_items = random.sample(items, num_items)
    
    outfit = {
        'id': str(uuid.uuid4()),
        'userId': user_id,
        'name': 'Random Suggestion',
        'itemIds': [item['id'] for item in selected_items],
        'items': selected_items,
        'occasion': None,
        'season': None,
        'tags': ['random'],
        'isFavorite': False,
        'rating': None,
        'createdAt': datetime.now().isoformat(),
        'updatedAt': datetime.now().isoformat(),
    }
    
    return jsonify(outfit), 200

@app.route('/outfits/scheduled', methods=['GET'])
@require_auth
def get_scheduled_outfits(user_id):
    """Get scheduled outfits for a date range"""
    start_date = request.args.get('startDate')
    end_date = request.args.get('endDate')
    
    scheduled = scheduled_outfits_db.get(user_id, [])
    
    # Filter by date range if provided
    if start_date and end_date:
        scheduled = [
            s for s in scheduled 
            if start_date <= s.get('date', '') <= end_date
        ]
    
    return jsonify(scheduled), 200

@app.route('/outfits/schedule', methods=['POST'])
@require_auth
def schedule_outfit(user_id):
    """Schedule an outfit for a specific date"""
    data = request.json or {}
    
    if not all(k in data for k in ['outfitId', 'date']):
        return jsonify({'error': 'Missing required fields: outfitId, date'}), 400
    
    scheduled = {
        'id': str(uuid.uuid4()),
        'outfitId': data['outfitId'],
        'userId': user_id,
        'date': data['date'],
        'occasion': data.get('occasion'),
        'notes': data.get('notes'),
        'createdAt': datetime.now().isoformat(),
    }
    
    if user_id not in scheduled_outfits_db:
        scheduled_outfits_db[user_id] = []
    
    scheduled_outfits_db[user_id].append(scheduled)
    
    return jsonify(scheduled), 201

@app.route('/outfits/schedule/<schedule_id>', methods=['DELETE'])
@require_auth
def remove_scheduled_outfit(user_id, schedule_id):
    """Remove a scheduled outfit"""
    scheduled_list = scheduled_outfits_db.get(user_id, [])
    scheduled = next((s for s in scheduled_list if s['id'] == schedule_id), None)
    
    if not scheduled:
        return jsonify({'error': 'Scheduled outfit not found'}), 404
    
    scheduled_list.remove(scheduled)
    
    return '', 204

# ============================================================================
# HEALTH CHECK
# ============================================================================

@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.now().isoformat(),
        'users': len(users_db),
    }), 200

# ============================================================================
# ERROR HANDLERS
# ============================================================================

@app.errorhandler(404)
def not_found(e):
    return jsonify({'error': 'Endpoint not found'}), 404

@app.errorhandler(500)
def internal_error(e):
    return jsonify({'error': 'Internal server error'}), 500

if __name__ == '__main__':
    print("Starting Mira Backend API Server...")
    print("API running on http://localhost:8888")
    print("Health check: http://localhost:8888/health")
    
    app.run(
        host='0.0.0.0',
        port=8888,
        debug=True,
        use_reloader=True,
    )
