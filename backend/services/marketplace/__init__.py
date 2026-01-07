"""
Marketplace services for selling closet items on third-party platforms.

Supports:
- eBay integration
- Poshmark (future)
- Mercari (future)
"""

from .marketplace_db import MarketplaceDatabase
from .category_mapping import get_ebay_category, validate_category, EBAY_CATEGORY_MAP
from .ebay_client import EbayClient

__all__ = [
    'MarketplaceDatabase', 
    'EbayClient',
    'get_ebay_category', 
    'validate_category', 
    'EBAY_CATEGORY_MAP'
]
