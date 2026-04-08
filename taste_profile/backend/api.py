"""
Taste Profile & Style Signals API
Backend for HTML demo - validates concept before iOS implementation
"""

import os
import sys
import logging
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import psycopg2
from psycopg2.extras import RealDictCursor, Json
import jwt
from functools import wraps
import base64
from io import BytesIO
from PIL import Image
import secrets
import requests as http_requests

# Add parent backend to path for shared utilities
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../backend"))

# Load .env from main backend to get JWT secret
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "../../backend/.env"))

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__, static_folder="../web", static_url_path="")
CORS(app)

# Database configuration
DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": os.getenv("DB_PORT", "5432"),
    "database": os.getenv("DB_NAME", "mira_db"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", "mira_db_2025"),
}

# JWT configuration - must match main backend!
JWT_SECRET = os.getenv("JWT_SECRET_KEY", secrets.token_urlsafe(32))
logger.info(f"Using JWT secret from environment: {JWT_SECRET[:10]}...")

# Pinterest API configuration
PINTEREST_ACCESS_TOKEN = os.getenv("PINTEREST_ACCESS_TOKEN", "")
PINTEREST_API_BASE = "https://api.pinterest.com/v5"
logger.info(f"Pinterest token configured: {'yes' if PINTEREST_ACCESS_TOKEN else 'no'}")


def get_db():
    """Get database connection"""
    return psycopg2.connect(**DB_CONFIG, cursor_factory=RealDictCursor)


def get_auth_token():
    """Extract Bearer token from request"""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return None


def get_user_from_token(token):
    """Decode JWT and get user_id"""
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        return payload.get("sub")  # user_id
    except Exception as e:
        logger.error(f"Token decode error: {e}")
        return None


def require_auth(f):
    """Decorator to require authentication"""

    @wraps(f)
    def decorated(*args, **kwargs):
        token = get_auth_token()
        if not token:
            return jsonify({"error": "Authentication required"}), 401

        user_id = get_user_from_token(token)
        if not user_id:
            return jsonify({"error": "Invalid token"}), 401

        return f(user_id, *args, **kwargs)

    return decorated


def compress_thumbnail(image_data, size=(100, 100)):
    """Compress image to thumbnail"""
    img = Image.open(BytesIO(image_data))
    img.thumbnail(size, Image.Resampling.LANCZOS)

    # Convert to RGB if necessary (remove alpha)
    if img.mode in ("RGBA", "LA", "P"):
        background = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        background.paste(img, mask=img.split()[-1] if img.mode == "RGBA" else None)
        img = background

    # Save as compressed JPEG
    buffer = BytesIO()
    img.save(buffer, format="JPEG", quality=75, optimize=True)
    return buffer.getvalue()


# ============================================================================
# Routes
# ============================================================================


@app.route("/")
def index():
    """Serve the HTML demo page"""
    return send_from_directory(app.static_folder, "index.html")


@app.route("/health")
def health():
    """Health check"""
    return jsonify({"status": "ok"})


@app.route("/api/style/profile", methods=["GET"])
@require_auth
def get_style_profile(user_id):
    """
    Get user's Taste Profile for their active style card
    Returns: AI summary, color palette, formality range, vibes, etc.
    """
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                # Get active card (or default)
                cur.execute(
                    """
                    SELECT card_id, name 
                    FROM style_cards 
                    WHERE user_id = %s AND (is_active = TRUE OR is_default = TRUE)
                    ORDER BY is_active DESC, is_default DESC
                    LIMIT 1
                """,
                    (user_id,),
                )

                card = cur.fetchone()
                if not card:
                    # Create default card if none exists
                    cur.execute(
                        """
                        INSERT INTO style_cards (user_id, name, is_active, is_default)
                        VALUES (%s, 'My Style', TRUE, TRUE)
                        RETURNING card_id, name
                    """,
                        (user_id,),
                    )
                    conn.commit()
                    card = cur.fetchone()

                card_id = card["card_id"]
                card_name = card["name"]

                # Get closet item count
                cur.execute(
                    "SELECT COUNT(*) as count FROM closet_items WHERE user_id = %s",
                    (user_id,),
                )
                closet_count = cur.fetchone()["count"]

                # Get reference signal count for this card
                cur.execute(
                    "SELECT COUNT(*) as count FROM style_signals WHERE card_id = %s",
                    (card_id,),
                )
                signal_count = cur.fetchone()["count"]

                # Get Style DNA for this card (computed from closet + signals)
                # TODO: Full DNA computation in separate service

                # Get recent signals
                cur.execute(
                    """
                    SELECT signal_id, attributes, created_at
                    FROM style_signals
                    WHERE card_id = %s
                    ORDER BY created_at DESC
                    LIMIT 20
                """,
                    (card_id,),
                )
                signals = cur.fetchall()

                # Analyze closet items
                closet_colors, closet_vibes, closet_formality = analyze_closet_items(
                    user_id
                )

                # Aggregate style attributes from signals
                signal_colors = {}
                signal_vibes = {}
                signal_formality = []

                for signal in signals:
                    attrs = signal["attributes"]
                    # Count colors
                    for color in attrs.get("colors", []):
                        signal_colors[color] = signal_colors.get(color, 0) + 1
                    # Count vibes
                    for vibe in attrs.get("vibes", []):
                        signal_vibes[vibe] = signal_vibes.get(vibe, 0) + 1
                    # Collect formality
                    if "formality" in attrs:
                        signal_formality.append(attrs["formality"])

                # Merge closet + signals (70% closet, 30% signals if both exist)
                colors = {}
                vibes = {}
                formality_vals = []

                if signal_count > 0 and closet_count > 0:
                    # Weighted merge
                    for color, count in closet_colors.items():
                        colors[color] = int(count * 0.7)
                    for color, count in signal_colors.items():
                        colors[color] = colors.get(color, 0) + int(count * 0.3)

                    for vibe, count in closet_vibes.items():
                        vibes[vibe] = int(count * 0.7)
                    for vibe, count in signal_vibes.items():
                        vibes[vibe] = vibes.get(vibe, 0) + int(count * 0.3)

                    formality_vals = closet_formality + signal_formality

                elif signal_count > 0:
                    # Signals only
                    colors = signal_colors
                    vibes = signal_vibes
                    formality_vals = signal_formality
                else:
                    # Closet only
                    colors = closet_colors
                    vibes = closet_vibes
                    formality_vals = closet_formality

                # Sort and get top items
                top_colors = sorted(colors.items(), key=lambda x: x[1], reverse=True)[
                    :8
                ]
                top_vibes = sorted(vibes.items(), key=lambda x: x[1], reverse=True)[:5]

                # Formality range
                formality_range = {
                    "min": min(formality_vals) if formality_vals else 5,
                    "max": max(formality_vals) if formality_vals else 5,
                    "avg": sum(formality_vals) / len(formality_vals)
                    if formality_vals
                    else 5,
                }

                # Generate AI summary (simplified for MVP - TODO: use GPT-4 for real)
                summary = generate_style_summary(
                    top_colors, top_vibes, formality_range, closet_count, signal_count
                )

                return jsonify(
                    {
                        "success": True,
                        "data": {
                            "card_id": card_id,
                            "card_name": card_name,
                            "summary": summary,
                            "colors": [
                                {"name": c[0], "count": c[1]} for c in top_colors
                            ],
                            "vibes": [
                                {
                                    "name": v[0],
                                    "percentage": int(v[1] / signal_count * 100)
                                    if signal_count > 0
                                    else 0,
                                }
                                for v in top_vibes
                            ],
                            "formality": formality_range,
                            "stats": {
                                "closet_items": closet_count,
                                "references": signal_count,
                                "cards": 1,  # MVP: single card only
                            },
                        },
                    }
                )

    except Exception as e:
        logger.error(f"Error getting style profile: {e}", exc_info=True)
        return jsonify({"success": False, "error": str(e)}), 500


def generate_style_summary(colors, vibes, formality, closet_count, signal_count):
    """Generate style summary (simplified - TODO: use GPT-4)"""
    if signal_count == 0 and closet_count == 0:
        return "Add reference images to help Mira understand your style aspirations."

    if signal_count == 0:
        # Only closet data available
        return f"Based on your {closet_count} closet items: " + generate_closet_summary(
            colors, vibes, formality
        )

    top_color = colors[0][0] if colors else "neutral"
    top_vibe = vibes[0][0] if vibes else "casual"

    formality_desc = "casual"
    if formality["avg"] >= 7:
        formality_desc = "formal"
    elif formality["avg"] >= 5:
        formality_desc = "smart-casual"

    summary = f"Your style references lean toward {top_vibe} aesthetics with {top_color} tones. "
    summary += f"Your formality range is {formality_desc} ({int(formality['min'])}-{int(formality['max'])} on a 10-point scale). "

    if signal_count > 5:
        summary += f"Based on {signal_count} references, you're drawn to cohesive, intentional looks."

    if closet_count > 0:
        summary += f" Your {closet_count}-item closet aligns with these preferences."

    return summary


def generate_closet_summary(colors, vibes, formality):
    """Generate summary from closet data only"""
    if not colors and not vibes:
        return "Your closet is ready for analysis. Add reference images to refine your style profile."

    top_color = colors[0][0] if colors else "neutral"
    top_vibe = vibes[0][0] if vibes else "casual"

    formality_desc = "casual"
    if formality["avg"] >= 7:
        formality_desc = "formal"
    elif formality["avg"] >= 5:
        formality_desc = "smart-casual"

    summary = f"Your closet leans {top_vibe} with a preference for {top_color} tones. "
    summary += f"Most items fall in the {formality_desc} range ({int(formality['min'])}-{int(formality['max'])}). "
    summary += "Upload reference images to show Mira your style aspirations."

    return summary


def analyze_closet_items(user_id):
    """Analyze user's closet items to extract style DNA"""
    colors = {}
    vibes = {}
    formality_vals = []

    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                # Get closet items with semantic data
                cur.execute(
                    """
                    SELECT color, formality, style, season, semantic_data
                    FROM closet_items
                    WHERE user_id = %s
                """,
                    (user_id,),
                )

                items = cur.fetchall()

                for item in items:
                    # Count colors
                    if item["color"]:
                        color = item["color"].lower().replace("_", " ")
                        colors[color] = colors.get(color, 0) + 1

                    # Get formality (from column or semantic_data)
                    formality = item["formality"]
                    if formality is None and item["semantic_data"]:
                        formality = item["semantic_data"].get("formality") or item[
                            "semantic_data"
                        ].get("formality_level")

                    if formality is not None:
                        formality_vals.append(formality)

                    # Get style as vibe
                    if item["style"]:
                        style = item["style"].lower().replace("_", " ")
                        vibes[style] = vibes.get(style, 0) + 1

                    # Extract vibes from semantic_data
                    if item["semantic_data"] and "vibes" in item["semantic_data"]:
                        item_vibes = item["semantic_data"]["vibes"]
                        if isinstance(item_vibes, list):
                            for vibe in item_vibes:
                                vibes[vibe.lower()] = vibes.get(vibe.lower(), 0) + 1

                return colors, vibes, formality_vals

    except Exception as e:
        logger.error(f"Error analyzing closet items: {e}")
        return {}, {}, []


@app.route("/api/style/signals", methods=["GET"])
@require_auth
def get_style_signals(user_id):
    """
    Get all style signals for user's active card
    Returns: List of signals with thumbnails (base64 encoded)
    """
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                # Get active card
                cur.execute(
                    """
                    SELECT card_id FROM style_cards 
                    WHERE user_id = %s AND (is_active = TRUE OR is_default = TRUE)
                    ORDER BY is_active DESC, is_default DESC
                    LIMIT 1
                """,
                    (user_id,),
                )

                card = cur.fetchone()
                if not card:
                    return jsonify({"success": True, "data": []})

                card_id = card["card_id"]

                # Get signals
                cur.execute(
                    """
                    SELECT signal_id, attributes, thumbnail, created_at
                    FROM style_signals
                    WHERE card_id = %s
                    ORDER BY created_at DESC
                """,
                    (card_id,),
                )

                signals = cur.fetchall()

                # Convert thumbnails to base64
                result = []
                for signal in signals:
                    thumbnail_b64 = None
                    if signal["thumbnail"]:
                        thumbnail_b64 = base64.b64encode(signal["thumbnail"]).decode(
                            "utf-8"
                        )

                    result.append(
                        {
                            "signal_id": signal["signal_id"],
                            "attributes": signal["attributes"],
                            "thumbnail": f"data:image/jpeg;base64,{thumbnail_b64}"
                            if thumbnail_b64
                            else None,
                            "created_at": signal["created_at"].isoformat(),
                        }
                    )

                return jsonify({"success": True, "data": result})

    except Exception as e:
        logger.error(f"Error getting signals: {e}", exc_info=True)
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/style/signals", methods=["POST"])
@require_auth
def add_style_signal(user_id):
    """
    Add a new style signal from uploaded image
    Extracts style attributes via GPT-4V (or mock for MVP)
    """
    try:
        if "image" not in request.files:
            return jsonify({"error": "No image provided"}), 400

        image_file = request.files["image"]
        image_data = image_file.read()

        with get_db() as conn:
            with conn.cursor() as cur:
                # Get or create active card
                cur.execute(
                    """
                    SELECT card_id FROM style_cards 
                    WHERE user_id = %s AND (is_active = TRUE OR is_default = TRUE)
                    ORDER BY is_active DESC, is_default DESC
                    LIMIT 1
                """,
                    (user_id,),
                )

                card = cur.fetchone()
                if not card:
                    cur.execute(
                        """
                        INSERT INTO style_cards (user_id, name, is_active, is_default)
                        VALUES (%s, 'My Style', TRUE, TRUE)
                        RETURNING card_id
                    """,
                        (user_id,),
                    )
                    conn.commit()
                    card = cur.fetchone()

                card_id = card["card_id"]

                # Extract style attributes
                # TODO: Integrate real GPT-4V - for MVP, use mock extraction
                attributes = extract_style_attributes_mock(image_data)

                # Compress thumbnail
                thumbnail = compress_thumbnail(image_data)

                # Insert signal
                cur.execute(
                    """
                    INSERT INTO style_signals (user_id, card_id, attributes, thumbnail)
                    VALUES (%s, %s, %s, %s)
                    RETURNING signal_id, created_at
                """,
                    (user_id, card_id, Json(attributes), psycopg2.Binary(thumbnail)),
                )

                conn.commit()
                result = cur.fetchone()

                return jsonify(
                    {
                        "success": True,
                        "data": {
                            "signal_id": result["signal_id"],
                            "attributes": attributes,
                            "created_at": result["created_at"].isoformat(),
                        },
                    }
                )

    except Exception as e:
        logger.error(f"Error adding signal: {e}", exc_info=True)
        return jsonify({"success": False, "error": str(e)}), 500


def extract_style_attributes_mock(image_data):
    """Mock style extraction - TODO: replace with GPT-4V"""
    import random

    color_pool = ["olive", "cream", "black", "navy", "gray", "white", "brown", "beige"]
    vibe_pool = [
        "minimalist",
        "streetwear",
        "casual",
        "smart-casual",
        "relaxed",
        "layered",
    ]
    tone_pool = ["warm", "cool", "neutral"]
    season_pool = ["spring", "summer", "fall", "winter", "all-season"]

    return {
        "colors": random.sample(color_pool, k=random.randint(2, 4)),
        "formality": random.randint(3, 7),
        "vibes": random.sample(vibe_pool, k=random.randint(1, 3)),
        "tone": random.choice(tone_pool),
        "season": random.choice(season_pool),
        "patterns": ["solid"] if random.random() > 0.3 else ["striped", "plaid"],
        "aesthetic_notes": "Mock extraction - replace with GPT-4V",
    }


@app.route("/api/style/signals/<signal_id>", methods=["DELETE"])
@require_auth
def delete_style_signal(user_id, signal_id):
    """Delete a style signal"""
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                # Verify ownership via card
                cur.execute(
                    """
                    DELETE FROM style_signals
                    WHERE signal_id = %s 
                    AND card_id IN (
                        SELECT card_id FROM style_cards WHERE user_id = %s
                    )
                    RETURNING signal_id
                """,
                    (signal_id, user_id),
                )

                deleted = cur.fetchone()
                conn.commit()

                if not deleted:
                    return jsonify({"error": "Signal not found"}), 404

                return jsonify({"success": True})

    except Exception as e:
        logger.error(f"Error deleting signal: {e}", exc_info=True)
        return jsonify({"success": False, "error": str(e)}), 500


# ============================================================================
# Pinterest Board Sync
# ============================================================================


def pinterest_api(endpoint, params=None):
    """Call Pinterest API v5"""
    headers = {"Authorization": f"Bearer {PINTEREST_ACCESS_TOKEN}"}
    resp = http_requests.get(
        f"{PINTEREST_API_BASE}{endpoint}",
        headers=headers,
        params=params or {},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def download_pin_image(image_url):
    """Download image from Pinterest CDN"""
    resp = http_requests.get(image_url, timeout=15)
    resp.raise_for_status()
    return resp.content


def extract_pin_image_url(pin):
    """Get the best image URL from a pin object"""
    media = pin.get("media", {})
    images = media.get("images", {})
    # Prefer 600x, fallback to originals, then any available
    for size_key in ["600x", "1200x", "400x300", "originals"]:
        if size_key in images:
            return images[size_key].get("url")
    # Last resort: check pin image directly
    if pin.get("image", {}).get("original", {}).get("url"):
        return pin["image"]["original"]["url"]
    return None


@app.route("/api/pinterest/boards", methods=["GET"])
@require_auth
def get_pinterest_boards(user_id):
    """List Pinterest boards for the authenticated Pinterest account"""
    if not PINTEREST_ACCESS_TOKEN:
        return jsonify({"error": "Pinterest not configured"}), 400
    try:
        data = pinterest_api("/boards", {"page_size": 50})
        boards = []
        for board in data.get("items", []):
            image_url = None
            if board.get("media", {}).get("image_cover_url"):
                image_url = board["media"]["image_cover_url"]
            elif board.get("image_cover_url"):
                image_url = board["image_cover_url"]
            boards.append(
                {
                    "id": board["id"],
                    "name": board.get("name", "Untitled"),
                    "description": board.get("description", ""),
                    "pin_count": board.get("pin_count", 0),
                    "image_url": image_url,
                }
            )
        return jsonify({"success": True, "data": boards})
    except http_requests.exceptions.HTTPError as e:
        logger.error(f"Pinterest API error: {e.response.status_code} {e.response.text}")
        return jsonify({"error": f"Pinterest API error: {e.response.status_code}"}), 502
    except Exception as e:
        logger.error(f"Error fetching boards: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@app.route("/api/pinterest/onboard", methods=["POST"])
@require_auth
def onboard_pinterest(user_id):
    """
    Onboarding scan: analyze user-selected boards to bootstrap taste profile.
    Scans up to 50 pins per board (max 200 total) and creates style signals.

    Request: {"board_ids": ["board_1", "board_2"], "max_pins_per_board": 50}
    Response: {computed profile, top_pins for seeding Mira board}
    """
    if not PINTEREST_ACCESS_TOKEN:
        return jsonify({"error": "Pinterest not configured"}), 400

    board_ids = request.json.get("board_ids", []) if request.json else []
    max_per_board = request.json.get("max_pins_per_board", 50)
    max_total = 200

    if not board_ids or len(board_ids) > 5:
        return jsonify({"error": "Select 1-5 boards"}), 400

    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                # Get or create active card
                cur.execute(
                    """
                    SELECT card_id FROM style_cards
                    WHERE user_id = %s AND (is_active = TRUE OR is_default = TRUE)
                    ORDER BY is_active DESC, is_default DESC LIMIT 1
                """,
                    (user_id,),
                )
                card = cur.fetchone()
                if not card:
                    cur.execute(
                        """
                        INSERT INTO style_cards (user_id, name, is_active, is_default)
                        VALUES (%s, 'My Style', TRUE, TRUE) RETURNING card_id
                    """,
                        (user_id,),
                    )
                    conn.commit()
                    card = cur.fetchone()
                card_id = card["card_id"]

                # Fetch pins from selected boards
                all_pins = []
                pins_per_board = {bid: 0 for bid in board_ids}
                board_names = {}

                for board_id in board_ids:
                    # Get board info
                    try:
                        board_data = pinterest_api(f"/boards/{board_id}")
                        board_names[board_id] = board_data.get("name", "Untitled")
                    except:
                        board_names[board_id] = "Unnamed Board"

                    # Fetch pins
                    bookmark = None
                    board_pins = []
                    while len(board_pins) < max_per_board and len(all_pins) < max_total:
                        params = {"page_size": 25}
                        if bookmark:
                            params["bookmark"] = bookmark
                        data = pinterest_api(f"/boards/{board_id}/pins", params)
                        batch = data.get("items", [])
                        board_pins.extend(batch)
                        all_pins.extend(batch)
                        bookmark = data.get("bookmark")
                        if not bookmark or len(board_pins) >= max_per_board:
                            break

                    pins_per_board[board_id] = len(board_pins)

                    if len(all_pins) >= max_total:
                        break

                logger.info(
                    f"Onboarding: fetched {len(all_pins)} pins from {len(board_ids)} boards"
                )

                # Process pins: extract attributes and create signals
                processed = []
                failed = 0

                # Map pin_id -> board_id using fetch order (pins were fetched board-by-board)
                pin_board_map = {}
                pin_index = 0
                for board_id in board_ids:
                    count = pins_per_board[board_id]
                    for i in range(count):
                        if pin_index < len(all_pins):
                            pid = all_pins[pin_index].get("id")
                            if pid:
                                pin_board_map[pid] = board_id
                            pin_index += 1

                for pin in all_pins:
                    pin_id = pin.get("id")
                    if not pin_id:
                        failed += 1
                        continue

                    # Get image URL
                    image_url = extract_pin_image_url(pin)
                    if not image_url:
                        logger.warning(f"No image for pin {pin_id}")
                        failed += 1
                        continue

                    # Download and process
                    try:
                        image_data = download_pin_image(image_url)
                        thumbnail = compress_thumbnail(image_data)
                        attributes = extract_style_attributes_mock(image_data)

                        # Tag as onboarding signal
                        attributes["source"] = "pinterest_onboard"
                        attributes["pin_id"] = pin_id
                        attributes["pin_url"] = f"https://pinterest.com/pin/{pin_id}/"

                        # Tag which board this pin came from (known from fetch order)
                        source_board = pin_board_map.get(pin_id)
                        if source_board:
                            attributes["board_id"] = source_board
                            attributes["board_name"] = board_names.get(
                                source_board, "Unknown"
                            )

                        # Insert signal
                        cur.execute(
                            """
                            INSERT INTO style_signals (user_id, card_id, attributes, thumbnail)
                            VALUES (%s, %s, %s, %s)
                            RETURNING signal_id
                        """,
                            (
                                user_id,
                                card_id,
                                Json(attributes),
                                psycopg2.Binary(thumbnail),
                            ),
                        )

                        signal_id = cur.fetchone()["signal_id"]

                        processed.append(
                            {
                                "pin_id": pin_id,
                                "signal_id": signal_id,
                                "attributes": attributes,
                                "image_url": image_url,
                            }
                        )

                    except Exception as e:
                        logger.warning(f"Failed to process pin {pin_id}: {e}")
                        failed += 1

                conn.commit()

                # Compute taste profile from processed signals
                colors = {}
                vibes = {}
                formality_vals = []

                for item in processed:
                    attrs = item["attributes"]
                    for color in attrs.get("colors", []):
                        colors[color] = colors.get(color, 0) + 1
                    for vibe in attrs.get("vibes", []):
                        vibes[vibe] = vibes.get(vibe, 0) + 1
                    if "formality" in attrs:
                        formality_vals.append(attrs["formality"])

                # Top items
                top_colors = sorted(colors.items(), key=lambda x: x[1], reverse=True)[
                    :8
                ]
                top_vibes = sorted(vibes.items(), key=lambda x: x[1], reverse=True)[:5]

                formality_range = {
                    "min": min(formality_vals) if formality_vals else 5,
                    "max": max(formality_vals) if formality_vals else 5,
                    "avg": sum(formality_vals) / len(formality_vals)
                    if formality_vals
                    else 5,
                }

                summary = generate_style_summary(
                    top_colors, top_vibes, formality_range, 0, len(processed)
                )

                # Select top pins for Mira board seeding (diversity-aware)
                top_pins = select_seed_pins(
                    processed, top_colors, top_vibes, formality_range["avg"]
                )

                # Store onboarding completion in pinterest_connections
                cur.execute(
                    """
                    INSERT INTO pinterest_connections (
                        user_id, access_token, onboarding_completed, 
                        boards_scanned, pins_scanned_count
                    )
                    VALUES (%s, %s, TRUE, %s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET
                        onboarding_completed = TRUE,
                        boards_scanned = EXCLUDED.boards_scanned,
                        pins_scanned_count = EXCLUDED.pins_scanned_count,
                        updated_at = CURRENT_TIMESTAMP
                """,
                    (user_id, PINTEREST_ACCESS_TOKEN, Json(board_ids), len(processed)),
                )
                conn.commit()

                return jsonify(
                    {
                        "success": True,
                        "data": {
                            "boards_scanned": len(board_ids),
                            "pins_processed": len(processed),
                            "pins_failed": failed,
                            "profile": {
                                "summary": summary,
                                "colors": [
                                    {"name": c[0], "count": c[1]} for c in top_colors
                                ],
                                "vibes": [
                                    {
                                        "name": v[0],
                                        "percentage": int(v[1] / len(processed) * 100)
                                        if len(processed) > 0
                                        else 0,
                                    }
                                    for v in top_vibes
                                ],
                                "formality": formality_range,
                            },
                            "top_pins": top_pins,
                        },
                    }
                )

    except http_requests.exceptions.HTTPError as e:
        logger.error(
            f"Pinterest API error during onboarding: {e.response.status_code} {e.response.text}"
        )
        return jsonify({"error": f"Pinterest API error: {e.response.status_code}"}), 502
    except Exception as e:
        logger.error(f"Error during onboarding: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


def select_seed_pins(processed_pins, top_colors, top_vibes, avg_formality, count=12):
    """
    Select best pins for seeding Mira board.
    Ranks by alignment to computed profile with diversity constraints.
    """
    top_color_names = set(c[0] for c in top_colors[:5])
    top_vibe_names = set(v[0] for v in top_vibes[:3])

    # Score each pin
    scored = []
    for pin in processed_pins:
        attrs = pin["attributes"]
        score = 0.0

        # Color overlap
        pin_colors = set(attrs.get("colors", []))
        color_overlap = len(pin_colors & top_color_names)
        score += color_overlap * 0.4

        # Vibe overlap
        pin_vibes = set(attrs.get("vibes", []))
        vibe_overlap = len(pin_vibes & top_vibe_names)
        score += vibe_overlap * 0.4

        # Formality proximity
        pin_formality = attrs.get("formality", 5)
        formality_diff = abs(pin_formality - avg_formality)
        score += (5 - formality_diff) * 0.2

        scored.append(
            {
                "pin_id": pin["pin_id"],
                "image_url": pin["image_url"],
                "alignment_score": round(score, 2),
                "dominant_color": next(iter(pin_colors)) if pin_colors else "neutral",
                "formality": pin_formality,
            }
        )

    # Sort by score
    scored.sort(key=lambda x: x["alignment_score"], reverse=True)

    # Apply diversity constraints
    selected = []
    color_counts = {}
    formality_levels = set()

    for pin in scored:
        if len(selected) >= count:
            break

        # Check color diversity
        color = pin["dominant_color"]
        if color_counts.get(color, 0) >= 3:
            continue

        selected.append(pin)
        color_counts[color] = color_counts.get(color, 0) + 1
        formality_levels.add(pin["formality"])

    return selected


@app.route("/api/pinterest/create-board", methods=["POST"])
@require_auth
def create_mira_board(user_id):
    """
    Create Mira Style board on user's Pinterest account and seed with top pins.

    Request: {"board_name": "My Mira Style", "seed_pin_ids": ["pin1", "pin2"]}
    Response: {board_id, board_url, pins_seeded}
    """
    if not PINTEREST_ACCESS_TOKEN:
        return jsonify({"error": "Pinterest not configured"}), 400

    board_name = (
        request.json.get("board_name", "My Mira Style")
        if request.json
        else "My Mira Style"
    )
    seed_pin_ids = request.json.get("seed_pin_ids", []) if request.json else []

    try:
        # Create board
        create_resp = http_requests.post(
            f"{PINTEREST_API_BASE}/boards",
            headers={
                "Authorization": f"Bearer {PINTEREST_ACCESS_TOKEN}",
                "Content-Type": "application/json",
            },
            json={
                "name": board_name,
                "description": "Curated by Mira — add pins to refine your style profile",
                "privacy": "SECRET",
            },
            timeout=15,
        )
        create_resp.raise_for_status()
        board_data = create_resp.json()
        board_id = board_data.get("id")

        logger.info(f"Created Mira board {board_id} for user {user_id}")

        # Re-pin seed pins to the new board
        seeded = 0
        failed_seeds = 0
        for pin_id in seed_pin_ids[:15]:  # Cap at 15
            try:
                repin_resp = http_requests.post(
                    f"{PINTEREST_API_BASE}/pins",
                    headers={
                        "Authorization": f"Bearer {PINTEREST_ACCESS_TOKEN}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "board_id": board_id,
                        "media_source": {"source_type": "pin_id", "pin_id": pin_id},
                    },
                    timeout=15,
                )
                repin_resp.raise_for_status()
                seeded += 1
            except Exception as e:
                logger.warning(f"Failed to seed pin {pin_id}: {e}")
                failed_seeds += 1

        # Store board info in pinterest_connections
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE pinterest_connections
                    SET mira_board_id = %s,
                        mira_board_name = %s,
                        mira_board_url = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE user_id = %s
                """,
                    (
                        board_id,
                        board_name,
                        f"https://pinterest.com/boards/{board_id}",
                        user_id,
                    ),
                )
                conn.commit()

        return jsonify(
            {
                "success": True,
                "data": {
                    "board_id": board_id,
                    "board_url": f"https://pinterest.com/{board_data.get('owner', {}).get('username', 'user')}/{board_data.get('name', board_name).replace(' ', '-').lower()}/",
                    "pins_seeded": seeded,
                    "failed": failed_seeds,
                },
            }
        )

    except http_requests.exceptions.HTTPError as e:
        logger.error(
            f"Pinterest API error creating board: {e.response.status_code} {e.response.text}"
        )
        return jsonify({"error": f"Pinterest API error: {e.response.status_code}"}), 502
    except Exception as e:
        logger.error(f"Error creating Mira board: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@app.route("/api/pinterest/sync", methods=["POST"])
@require_auth
def sync_pinterest_board(user_id):
    """
    Sync the Mira Style board (living sync).
    Two-way: adds new pins, removes unpinned ones.
    Reads mira_board_id from pinterest_connections if not provided.
    """
    if not PINTEREST_ACCESS_TOKEN:
        return jsonify({"error": "Pinterest not configured"}), 400

    # Get board_id from request or stored connection
    board_id = request.json.get("board_id") if request.json else None

    if not board_id:
        # Try to get stored Mira board ID
        try:
            with get_db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT mira_board_id 
                        FROM pinterest_connections 
                        WHERE user_id = %s
                    """,
                        (user_id,),
                    )
                    result = cur.fetchone()
                    if result:
                        board_id = result["mira_board_id"]
        except:
            pass

    if not board_id:
        return jsonify({"error": "board_id required or create Mira board first"}), 400

    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                # Get or create active card
                cur.execute(
                    """
                    SELECT card_id FROM style_cards
                    WHERE user_id = %s AND (is_active = TRUE OR is_default = TRUE)
                    ORDER BY is_active DESC, is_default DESC LIMIT 1
                """,
                    (user_id,),
                )
                card = cur.fetchone()
                if not card:
                    cur.execute(
                        """
                        INSERT INTO style_cards (user_id, name, is_active, is_default)
                        VALUES (%s, 'My Style', TRUE, TRUE) RETURNING card_id
                    """,
                        (user_id,),
                    )
                    conn.commit()
                    card = cur.fetchone()
                card_id = card["card_id"]

                # Fetch pins from the board
                all_pins = []
                bookmark = None
                while True:
                    params = {"page_size": 25}
                    if bookmark:
                        params["bookmark"] = bookmark
                    data = pinterest_api(f"/boards/{board_id}/pins", params)
                    all_pins.extend(data.get("items", []))
                    bookmark = data.get("bookmark")
                    if not bookmark or len(all_pins) >= 50:
                        break

                logger.info(f"Fetched {len(all_pins)} pins from board {board_id}")

                # Get existing pinterest signals for this card (living sync only)
                cur.execute(
                    """
                    SELECT signal_id, attributes->>'pin_id' as pin_id
                    FROM style_signals
                    WHERE card_id = %s AND attributes->>'source' = 'pinterest'
                """,
                    (card_id,),
                )
                existing = {row["pin_id"]: row["signal_id"] for row in cur.fetchall()}

                current_pin_ids = set()
                added = 0
                failed = 0

                for pin in all_pins:
                    pin_id = pin.get("id")
                    if not pin_id:
                        continue
                    current_pin_ids.add(pin_id)

                    # Skip if already synced
                    if pin_id in existing:
                        continue

                    # Get image URL
                    image_url = extract_pin_image_url(pin)
                    if not image_url:
                        logger.warning(f"No image URL for pin {pin_id}")
                        failed += 1
                        continue

                    # Download and process image
                    try:
                        image_data = download_pin_image(image_url)
                        thumbnail = compress_thumbnail(image_data)
                        attributes = extract_style_attributes_mock(image_data)
                        # Tag as pinterest living sync source
                        attributes["source"] = "pinterest"
                        attributes["pin_id"] = pin_id
                        attributes["pin_url"] = f"https://pinterest.com/pin/{pin_id}/"

                        cur.execute(
                            """
                            INSERT INTO style_signals (user_id, card_id, attributes, thumbnail)
                            VALUES (%s, %s, %s, %s)
                        """,
                            (
                                user_id,
                                card_id,
                                Json(attributes),
                                psycopg2.Binary(thumbnail),
                            ),
                        )
                        added += 1
                    except Exception as e:
                        logger.warning(f"Failed to process pin {pin_id}: {e}")
                        failed += 1

                # Remove signals for pins no longer on the board
                removed = 0
                for old_pin_id, signal_id in existing.items():
                    if old_pin_id not in current_pin_ids:
                        cur.execute(
                            "DELETE FROM style_signals WHERE signal_id = %s",
                            (signal_id,),
                        )
                        removed += 1

                # Update last_synced_at in pinterest_connections
                cur.execute(
                    """
                    UPDATE pinterest_connections
                    SET last_synced_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE user_id = %s
                """,
                    (user_id,),
                )

                conn.commit()

                return jsonify(
                    {
                        "success": True,
                        "data": {
                            "added": added,
                            "removed": removed,
                            "failed": failed,
                            "total_pins": len(all_pins),
                            "total_signals": added + len(existing) - removed,
                        },
                    }
                )

    except http_requests.exceptions.HTTPError as e:
        logger.error(
            f"Pinterest API error during sync: {e.response.status_code} {e.response.text}"
        )
        return jsonify({"error": f"Pinterest API error: {e.response.status_code}"}), 502
    except Exception as e:
        logger.error(f"Error syncing board: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@app.route("/api/pinterest/status", methods=["GET"])
@require_auth
def get_pinterest_status(user_id):
    """Get Pinterest connection and sync status"""
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                # Get connection info
                cur.execute(
                    """
                    SELECT 
                        pinterest_username,
                        mira_board_id,
                        mira_board_name,
                        mira_board_url,
                        onboarding_completed,
                        last_synced_at,
                        sync_enabled
                    FROM pinterest_connections
                    WHERE user_id = %s
                """,
                    (user_id,),
                )

                connection = cur.fetchone()
                if not connection:
                    return jsonify({"success": True, "data": {"connected": False}})

                # Count pinterest signals
                cur.execute(
                    """
                    SELECT 
                        COUNT(*) FILTER (WHERE attributes->>'source' = 'pinterest') as sync_count,
                        COUNT(*) FILTER (WHERE attributes->>'source' = 'pinterest_onboard') as onboard_count
                    FROM style_signals
                    WHERE user_id = %s
                """,
                    (user_id,),
                )

                counts = cur.fetchone()

                return jsonify(
                    {
                        "success": True,
                        "data": {
                            "connected": True,
                            "username": connection["pinterest_username"],
                            "onboarding_completed": connection["onboarding_completed"],
                            "mira_board": {
                                "id": connection["mira_board_id"],
                                "name": connection["mira_board_name"],
                                "url": connection["mira_board_url"],
                                "pin_count": counts["sync_count"] or 0,
                            }
                            if connection["mira_board_id"]
                            else None,
                            "last_synced": connection["last_synced_at"].isoformat()
                            if connection["last_synced_at"]
                            else None,
                            "sync_enabled": connection["sync_enabled"],
                            "signal_counts": {
                                "living_sync": counts["sync_count"] or 0,
                                "onboarding": counts["onboard_count"] or 0,
                            },
                        },
                    }
                )

    except Exception as e:
        logger.error(f"Error getting Pinterest status: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@app.route("/api/pinterest/disconnect", methods=["POST"])
@require_auth
def disconnect_pinterest(user_id):
    """Remove all Pinterest-sourced signals and connection"""
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                # Delete all Pinterest signals (both sources)
                cur.execute(
                    """
                    DELETE FROM style_signals
                    WHERE user_id = %s AND (
                        attributes->>'source' = 'pinterest'
                        OR attributes->>'source' = 'pinterest_onboard'
                    )
                    RETURNING signal_id, attributes->>'source' as source
                """,
                    (user_id,),
                )
                deleted = cur.fetchall()

                # Delete connection record
                cur.execute(
                    """
                    DELETE FROM pinterest_connections
                    WHERE user_id = %s
                    RETURNING connection_id
                """,
                    (user_id,),
                )

                conn.commit()

                sync_removed = sum(1 for d in deleted if d["source"] == "pinterest")
                onboard_removed = sum(
                    1 for d in deleted if d["source"] == "pinterest_onboard"
                )

                return jsonify(
                    {
                        "success": True,
                        "removed": {
                            "living_sync": sync_removed,
                            "onboarding": onboard_removed,
                            "total": len(deleted),
                        },
                    }
                )
    except Exception as e:
        logger.error(f"Error disconnecting pinterest: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    logger.info("Starting Taste Profile API on port 5002")
    app.run(host="0.0.0.0", port=5002, debug=True)
