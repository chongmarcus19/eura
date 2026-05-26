"""
Configuration for Mira backend.
Loads settings from environment variables.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Load environment variables from .env file
env_path = Path(__file__).parent.parent / ".env"
load_dotenv(env_path)

# =============================================================================
# Database Configuration
# =============================================================================
# Support Railway's DATABASE_URL or individual DB_ vars (local dev)
_database_url = os.getenv("DATABASE_URL", "")

if _database_url:
    # Parse DATABASE_URL (postgresql://user:password@host:port/database)
    from urllib.parse import urlparse

    _parsed = urlparse(_database_url)
    DATABASE_CONFIG = {
        "host": _parsed.hostname or "localhost",
        "port": str(_parsed.port or 5432),
        "database": (_parsed.path or "/railway").lstrip("/"),
        "user": _parsed.username or "postgres",
        "password": _parsed.password or "",
    }
    DATABASE_URL = _database_url
else:
    DATABASE_CONFIG = {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": os.getenv("DB_PORT", "5432"),
        "database": os.getenv("DB_NAME", "mira_db"),
        "user": os.getenv("DB_USER", "postgres"),
        "password": os.getenv("DB_PASSWORD", ""),
    }
    DATABASE_URL = (
        f"postgresql://{DATABASE_CONFIG['user']}:{DATABASE_CONFIG['password']}"
        f"@{DATABASE_CONFIG['host']}:{DATABASE_CONFIG['port']}/{DATABASE_CONFIG['database']}"
    )

# =============================================================================
# Pinterest OAuth Configuration
# =============================================================================
# Get these from: https://developers.pinterest.com/apps/
PINTEREST_CONFIG = {
    "app_id": os.getenv("PINTEREST_APP_ID", ""),
    "app_secret": os.getenv("PINTEREST_APP_SECRET", ""),
    "redirect_uri": os.getenv("PINTEREST_REDIRECT_URI", ""),
    # OAuth scopes required for style DNA extraction
    "scopes": ["boards:read", "pins:read", "user_accounts:read"],
}

# Pinterest Access Token (for development/testing without full OAuth flow)
# Generate at: https://developers.pinterest.com/apps/ -> Generate Access Token
PINTEREST_ACCESS_TOKEN = os.getenv("PINTEREST_ACCESS_TOKEN", os.getenv("PINTEREST_SANDBOX_TOKEN", ""))


# Validate Pinterest config is set (will be needed before using Pinterest features)
def is_pinterest_configured() -> bool:
    """Check if Pinterest OAuth credentials are configured"""
    return bool(PINTEREST_CONFIG["app_id"] and PINTEREST_CONFIG["app_secret"] and PINTEREST_CONFIG["redirect_uri"])


def has_pinterest_access_token() -> bool:
    """Check if a Pinterest access token is available for testing"""
    return bool(PINTEREST_ACCESS_TOKEN)


# =============================================================================
# Style DNA Configuration
# =============================================================================
STYLE_DNA_CONFIG = {
    # Maximum pins to process per Pinterest board
    "max_pins_per_board": int(os.getenv("STYLE_DNA_MAX_PINS_PER_BOARD", "100")),
    # Maximum boards to process per user
    "max_boards": int(os.getenv("STYLE_DNA_MAX_BOARDS", "20")),
    # Minimum confidence for fashion board detection
    "min_board_confidence": float(os.getenv("STYLE_DNA_MIN_BOARD_CONFIDENCE", "0.3")),
    # Batch size for FashionCLIP processing
    "embedding_batch_size": int(os.getenv("STYLE_DNA_BATCH_SIZE", "10")),
}

# =============================================================================
# Computer Vision Configuration (FASHN Migration)
# =============================================================================


def get_cv_config():
    """
    Load CV config from environment variables.

    NOT cached - reads from environment every call for runtime flexibility.
    For LaunchDarkly integration, replace environment reads with LD client calls.

    Returns:
        dict: CV configuration with segmentation model settings and validation thresholds
    """
    return {
        # Model Selection
        "segmentation_model": os.getenv("CV_SEGMENTATION_MODEL", "fashn"),  # Switched to FASHN
        "enable_fallback": os.getenv("CV_ENABLE_FALLBACK", "true").lower() == "true",
        # Classes to Extract
        "extract_classes": [3, 4, 5, 6],  # FASHN: TOP, DRESS, SKIRT, PANTS (or B2 equivalents)
        # Validation Thresholds (relative to person region if available)
        "min_mask_area_ratio_person": float(os.getenv("CV_MIN_AREA_RATIO_PERSON", "0.05")),  # 5% of person bbox
        "max_mask_area_ratio_person": float(os.getenv("CV_MAX_AREA_RATIO_PERSON", "0.70")),  # 70% of person bbox
        # Validation Thresholds (fallback to frame if no person bbox)
        "min_mask_area_ratio_frame": float(os.getenv("CV_MIN_AREA_RATIO_FRAME", "0.01")),  # 1% of frame
        "max_mask_area_ratio_frame": float(os.getenv("CV_MAX_AREA_RATIO_FRAME", "0.50")),  # 50% of frame
        # Mask Quality Thresholds
        "max_connected_components": int(os.getenv("CV_MAX_COMPONENTS", "5")),
        "max_hole_fill_ratio": float(os.getenv("CV_MAX_HOLE_FILL", "0.30")),
        "min_absolute_pixels": int(os.getenv("CV_MIN_PIXELS", "500")),
        # Aspect Ratio Bounds
        "min_aspect_ratio": float(os.getenv("CV_MIN_ASPECT", "0.2")),
        "max_aspect_ratio": float(os.getenv("CV_MAX_ASPECT", "5.0")),
    }


# Initialize CV config (call get_cv_config() to get fresh values)
CV_CONFIG = get_cv_config()

# =============================================================================
# Non-Worn Segmentation Configuration (Background Removal)
# =============================================================================
# When set, non-worn items (handheld, laid_flat, hanger) use rembg background
# removal instead of FASHN human parsing. FASHN fails on non-worn items because
# it needs a body to parse against.
# Valid values: None (FASHN only), "u2net", "isnet-general-use"
CV_NONWORN_MODEL = os.getenv("CV_NONWORN_MODEL", None)

# =============================================================================
# Research Stack Configuration (N4)
# =============================================================================
TOMORROW_IO_API_KEY = os.getenv("TOMORROW_IO_API_KEY", "")
# GEMINI_API_KEY already loaded by visualization service — research reuses it

# =============================================================================
# Hume Octave TTS Configuration (bridge voice + pre-rendered audio)
# =============================================================================
# Same account key as EXPO_PUBLIC_HUME_API_KEY on the frontend (used by EVI
# WebSocket). Required for runtime bridge TTS and one-time audio pre-rendering.
HUME_API_KEY = os.getenv("HUME_API_KEY", "")

# =============================================================================
# Tavily Live-Search Enrichment (web_enrichment.py)
# =============================================================================
# Optional. When TAVILY_API_KEY is unset OR EURA_WEB_ENRICHMENT_ENABLED is not
# truthy, enrichment never fires and the coaching pipeline behaves exactly as
# before. Enrichment is additive and fallback-safe — never a hard dependency.
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
EURA_WEB_ENRICHMENT_ENABLED = os.getenv("EURA_WEB_ENRICHMENT_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
