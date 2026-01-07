"""
Database operations for marketplace listings.
Handles CRUD for user_integrations and marketplace tables.
"""

import psycopg2
from psycopg2.extras import RealDictCursor, Json
from contextlib import contextmanager
from typing import Dict, List, Optional
from datetime import datetime
import sys
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_path))

from utils.config import DATABASE_CONFIG


class MarketplaceDatabase:
    """Database operations for marketplace and integrations"""
    
    def __init__(self, config=None):
        """Initialize with database config"""
        self.config = config or DATABASE_CONFIG
    
    @contextmanager
    def get_connection(self):
        """Context manager for database connections"""
        conn = psycopg2.connect(**self.config, cursor_factory=RealDictCursor)
        try:
            yield conn
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()
    
    # ==================== USER INTEGRATIONS ====================
    
    def save_integration(self, user_id: str, platform: str, 
                        access_token: str, refresh_token: str = None,
                        token_expires_at: datetime = None) -> str:
        """
        Save or update OAuth tokens for a platform.
        
        Args:
            user_id: User UUID
            platform: Platform name ('ebay', 'poshmark', etc.)
            access_token: OAuth access token
            refresh_token: OAuth refresh token (optional)
            token_expires_at: Token expiration timestamp
        
        Returns:
            Integration ID (UUID)
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            # Upsert: insert or update if exists
            cursor.execute("""
                INSERT INTO user_integrations 
                (user_id, platform, access_token, refresh_token, token_expires_at)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (user_id, platform) 
                DO UPDATE SET 
                    access_token = EXCLUDED.access_token,
                    refresh_token = EXCLUDED.refresh_token,
                    token_expires_at = EXCLUDED.token_expires_at
                RETURNING id
            """, (user_id, platform, access_token, refresh_token, token_expires_at))
            
            return str(cursor.fetchone()['id'])
    
    def get_integration(self, user_id: str, platform: str) -> Optional[Dict]:
        """
        Get OAuth tokens for a platform.
        
        Args:
            user_id: User UUID
            platform: Platform name
        
        Returns:
            Dict with integration data or None
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM user_integrations
                WHERE user_id = %s AND platform = %s
            """, (user_id, platform))
            
            result = cursor.fetchone()
            return dict(result) if result else None
    
    def delete_integration(self, user_id: str, platform: str) -> bool:
        """Delete integration (user disconnected platform)"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                DELETE FROM user_integrations
                WHERE user_id = %s AND platform = %s
            """, (user_id, platform))
            return cursor.rowcount > 0
    
    # ==================== MARKETPLACE LISTINGS ====================
    
    def create_listing(self, user_id: str, item_id: str, price: float,
                      listing_title: str, listing_description: str,
                      condition: str = 'USED_EXCELLENT',
                      shipping_service: str = None, shipping_cost: float = None,
                      handling_time_days: int = 3,
                      currency: str = 'USD') -> str:
        """
        Create a new marketplace listing.
        
        Args:
            user_id: User UUID
            item_id: Closet item UUID
            price: Listing price
            listing_title: Title for eBay listing
            listing_description: Description for listing
            condition: Item condition (default: USED_EXCELLENT)
            shipping_service: Shipping service name
            shipping_cost: Shipping cost
            handling_time_days: Days to handle/ship (default: 3)
            currency: Currency code (default: USD)
        
        Returns:
            Listing ID (UUID)
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO marketplace
                (user_id, item_id, price, currency, condition, 
                 listing_title, listing_description,
                 shipping_service, shipping_cost, handling_time_days)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (user_id, item_id, price, currency, condition,
                  listing_title, listing_description,
                  shipping_service, shipping_cost, handling_time_days))
            
            return str(cursor.fetchone()['id'])
    
    def update_listing_ebay_ids(self, listing_id: str,
                               ebay_inventory_item_id: str = None,
                               ebay_offer_id: str = None,
                               ebay_listing_id: str = None,
                               ebay_listing_url: str = None) -> bool:
        """Update eBay identifiers after successful API calls"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            updates = []
            params = []
            
            if ebay_inventory_item_id:
                updates.append("ebay_inventory_item_id = %s")
                params.append(ebay_inventory_item_id)
            if ebay_offer_id:
                updates.append("ebay_offer_id = %s")
                params.append(ebay_offer_id)
            if ebay_listing_id:
                updates.append("ebay_listing_id = %s")
                params.append(ebay_listing_id)
            if ebay_listing_url:
                updates.append("ebay_listing_url = %s")
                params.append(ebay_listing_url)
            
            if not updates:
                return False
            
            params.append(listing_id)
            query = f"UPDATE marketplace SET {', '.join(updates)} WHERE id = %s"
            
            cursor.execute(query, params)
            return cursor.rowcount > 0
    
    def update_listing_status(self, listing_id: str, status: str,
                             listed_at: datetime = None,
                             sold_at: datetime = None) -> bool:
        """
        Update listing status.
        
        Args:
            listing_id: Marketplace listing UUID
            status: New status ('pending', 'active', 'sold', 'cancelled')
            listed_at: Timestamp when listed (for 'active' status)
            sold_at: Timestamp when sold (for 'sold' status)
        
        Returns:
            True if updated, False otherwise
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            updates = ["status = %s"]
            params = [status]
            
            if listed_at:
                updates.append("listed_at = %s")
                params.append(listed_at)
            
            if sold_at:
                updates.append("sold_at = %s")
                params.append(sold_at)
            
            params.append(listing_id)
            query = f"UPDATE marketplace SET {', '.join(updates)} WHERE id = %s"
            
            cursor.execute(query, params)
            return cursor.rowcount > 0
    
    def get_listing(self, listing_id: str) -> Optional[Dict]:
        """Get listing by ID"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM marketplace WHERE id = %s", (listing_id,))
            result = cursor.fetchone()
            return dict(result) if result else None
    
    def get_user_listings(self, user_id: str, status: str = None) -> List[Dict]:
        """
        Get all listings for a user, optionally filtered by status.
        
        Args:
            user_id: User UUID
            status: Optional status filter ('active', 'sold', etc.)
        
        Returns:
            List of listing dicts
        """
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            if status:
                cursor.execute("""
                    SELECT * FROM marketplace 
                    WHERE user_id = %s AND status = %s
                    ORDER BY created_at DESC
                """, (user_id, status))
            else:
                cursor.execute("""
                    SELECT * FROM marketplace 
                    WHERE user_id = %s
                    ORDER BY created_at DESC
                """, (user_id,))
            
            return [dict(row) for row in cursor.fetchall()]
    
    def get_listing_by_item(self, item_id: str) -> Optional[Dict]:
        """Get active listing for a closet item"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT * FROM marketplace
                WHERE item_id = %s AND status IN ('pending', 'active')
                ORDER BY created_at DESC
                LIMIT 1
            """, (item_id,))
            result = cursor.fetchone()
            return dict(result) if result else None
    
    def update_listing_metrics(self, listing_id: str,
                              view_count: int = None,
                              watcher_count: int = None) -> bool:
        """Update listing metrics from eBay sync"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            updates = ["last_synced_at = CURRENT_TIMESTAMP"]
            params = []
            
            if view_count is not None:
                updates.append("view_count = %s")
                params.append(view_count)
            
            if watcher_count is not None:
                updates.append("watcher_count = %s")
                params.append(watcher_count)
            
            params.append(listing_id)
            query = f"UPDATE marketplace SET {', '.join(updates)} WHERE id = %s"
            
            cursor.execute(query, params)
            return cursor.rowcount > 0
    
    def mark_item_removed_from_closet(self, listing_id: str) -> bool:
        """Mark that item has been physically removed from closet (shipped)"""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE marketplace 
                SET removed_from_closet = TRUE
                WHERE id = %s
            """, (listing_id,))
            return cursor.rowcount > 0
