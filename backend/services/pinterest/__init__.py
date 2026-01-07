"""
Pinterest Integration Service for Mira.

This package provides Pinterest OAuth authentication and API access
for extracting user style preferences from their saved pins.

Modules:
    - oauth: Handle Pinterest OAuth 2.0 flow
    - client: Pinterest API v5 client wrapper
    - board_filter: Smart fashion board detection
    - sync: Orchestrate full Pinterest sync process
    - style_extractor: Option B - clustering + GPT-4V semantic analysis
"""

from .oauth import PinterestOAuth
from .client import PinterestClient
from .board_filter import BoardFilter, FASHION_KEYWORDS
from .sync import PinterestSyncService
from .style_extractor import StyleProfileExtractor, StyleProfile, extract_style_profile

__all__ = [
    'PinterestOAuth',
    'PinterestClient', 
    'BoardFilter',
    'FASHION_KEYWORDS',
    'PinterestSyncService',
    'StyleProfileExtractor',
    'StyleProfile',
    'extract_style_profile'
]
