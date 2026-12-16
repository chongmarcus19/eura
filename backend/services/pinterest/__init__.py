"""
Pinterest Integration Service for Eura.

This package provides Pinterest OAuth authentication and API access
for extracting user style preferences from their saved pins.

Modules:
    - oauth: Handle Pinterest OAuth 2.0 flow
    - client: Pinterest API v5 client wrapper
    - board_filter: Smart fashion board detection
    - sync: Orchestrate full Pinterest sync process
    - style_extractor: Option B - clustering + GPT-4V semantic analysis
"""

from .board_filter import FASHION_KEYWORDS, BoardFilter
from .client import PinterestClient
from .oauth import PinterestOAuth
from .style_extractor import StyleProfile, StyleProfileExtractor, extract_style_profile
from .sync import PinterestSyncService

__all__ = [
    "FASHION_KEYWORDS",
    "BoardFilter",
    "PinterestClient",
    "PinterestOAuth",
    "PinterestSyncService",
    "StyleProfile",
    "StyleProfileExtractor",
    "extract_style_profile",
]
