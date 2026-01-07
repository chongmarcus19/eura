"""
Configuration for Mira backend.
Loads settings from environment variables.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables from .env file
env_path = Path(__file__).parent.parent / '.env'
load_dotenv(env_path)

# =============================================================================
# Database Configuration
# =============================================================================
DATABASE_CONFIG = {
    'host': os.getenv('DB_HOST', 'localhost'),
    'port': os.getenv('DB_PORT', '5432'),
    'database': os.getenv('DB_NAME', 'mira_db'),
    'user': os.getenv('DB_USER', 'postgres'),
    'password': os.getenv('DB_PASSWORD', '')
}

# Connection string for SQLAlchemy (if needed later)
DATABASE_URL = (
    f"postgresql://{DATABASE_CONFIG['user']}:{DATABASE_CONFIG['password']}"
    f"@{DATABASE_CONFIG['host']}:{DATABASE_CONFIG['port']}/{DATABASE_CONFIG['database']}"
)

# =============================================================================
# Pinterest OAuth Configuration
# =============================================================================
# Get these from: https://developers.pinterest.com/apps/
PINTEREST_CONFIG = {
    'app_id': os.getenv('PINTEREST_APP_ID', ''),
    'app_secret': os.getenv('PINTEREST_APP_SECRET', ''),
    'redirect_uri': os.getenv('PINTEREST_REDIRECT_URI', ''),
    # OAuth scopes required for style DNA extraction
    'scopes': ['boards:read', 'pins:read', 'user_accounts:read'],
}

# Pinterest Access Token (for development/testing without full OAuth flow)
# Generate at: https://developers.pinterest.com/apps/ -> Generate Access Token
PINTEREST_ACCESS_TOKEN = os.getenv('PINTEREST_ACCESS_TOKEN', os.getenv('PINTEREST_SANDBOX_TOKEN', ''))

# Validate Pinterest config is set (will be needed before using Pinterest features)
def is_pinterest_configured() -> bool:
    """Check if Pinterest OAuth credentials are configured"""
    return bool(
        PINTEREST_CONFIG['app_id'] and 
        PINTEREST_CONFIG['app_secret'] and 
        PINTEREST_CONFIG['redirect_uri']
    )

def has_pinterest_access_token() -> bool:
    """Check if a Pinterest access token is available for testing"""
    return bool(PINTEREST_ACCESS_TOKEN)

# =============================================================================
# Style DNA Configuration
# =============================================================================
STYLE_DNA_CONFIG = {
    # Maximum pins to process per Pinterest board
    'max_pins_per_board': int(os.getenv('STYLE_DNA_MAX_PINS_PER_BOARD', '100')),
    # Maximum boards to process per user
    'max_boards': int(os.getenv('STYLE_DNA_MAX_BOARDS', '20')),
    # Minimum confidence for fashion board detection
    'min_board_confidence': float(os.getenv('STYLE_DNA_MIN_BOARD_CONFIDENCE', '0.3')),
    # Batch size for FashionCLIP processing
    'embedding_batch_size': int(os.getenv('STYLE_DNA_BATCH_SIZE', '10')),
}
