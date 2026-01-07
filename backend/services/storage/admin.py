#!/usr/bin/env python3
"""
Database administration utilities for Mira's closet database.
Run this script directly for admin operations like clearing data, viewing stats, etc.

Usage:
    python admin.py clear          # Clear all data (with confirmation)
    python admin.py clear --force  # Clear without confirmation
    python admin.py stats          # Show database statistics
    python admin.py dump           # Print all data in database
"""

import sys
import os
from contextlib import contextmanager
import psycopg2
from psycopg2.extras import RealDictCursor

# Add parent directory to path for imports
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

from utils.config import DATABASE_CONFIG


class DatabaseAdmin:
    """Admin utilities for database management."""
    
    @contextmanager
    def get_connection(self):
        """Context manager for database connections."""
        conn = psycopg2.connect(**DATABASE_CONFIG, cursor_factory=RealDictCursor)
        try:
            yield conn
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()
    
    def clear_all_data(self, force=False):
        """
        Clear all data from the database (destructive operation).
        
        Args:
            force (bool): Skip confirmation prompt if True
            
        Returns:
            dict: Summary of deleted records
        """
        if not force:
            # Show current data counts first
            stats = self.get_stats()
            print("\n⚠️  WARNING: This will delete ALL data from the database!")
            print("\nCurrent database contents:")
            print(f"  - Users: {stats['users']}")
            print(f"  - Closet Items: {stats['closet_items']}")
            print(f"  - Outfits: {stats['outfits']}")
            print(f"  - Outfit Links: {stats['outfit_items']}")
            
            confirm = input("\nAre you sure you want to delete everything? (yes/no): ")
            if confirm.lower() != 'yes':
                print("❌ Operation cancelled.")
                return None
        
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                # Truncate in correct order (child tables first)
                cur.execute("TRUNCATE TABLE outfit_items CASCADE")
                cur.execute("TRUNCATE TABLE outfits CASCADE")
                cur.execute("TRUNCATE TABLE closet_items CASCADE")
                cur.execute("TRUNCATE TABLE users CASCADE")
                
                print("\n✅ All data cleared successfully!")
                
                # Verify
                cur.execute("SELECT COUNT(*) as count FROM users")
                user_count = cur.fetchone()['count']
                cur.execute("SELECT COUNT(*) as count FROM closet_items")
                item_count = cur.fetchone()['count']
                cur.execute("SELECT COUNT(*) as count FROM outfits")
                outfit_count = cur.fetchone()['count']
                cur.execute("SELECT COUNT(*) as count FROM outfit_items")
                link_count = cur.fetchone()['count']
                
                return {
                    'users': user_count,
                    'closet_items': item_count,
                    'outfits': outfit_count,
                    'outfit_items': link_count
                }
    
    def get_stats(self):
        """
        Get database statistics (record counts).
        
        Returns:
            dict: Count of records in each table
        """
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) as count FROM users")
                user_count = cur.fetchone()['count']
                
                cur.execute("SELECT COUNT(*) as count FROM closet_items")
                item_count = cur.fetchone()['count']
                
                cur.execute("SELECT COUNT(*) as count FROM outfits")
                outfit_count = cur.fetchone()['count']
                
                cur.execute("SELECT COUNT(*) as count FROM outfit_items")
                link_count = cur.fetchone()['count']
                
                return {
                    'users': user_count,
                    'closet_items': item_count,
                    'outfits': outfit_count,
                    'outfit_items': link_count
                }
    
    def show_stats(self):
        """Display formatted database statistics."""
        stats = self.get_stats()
        print("\n📊 Database Statistics")
        print("=" * 40)
        print(f"Users:         {stats['users']:>10}")
        print(f"Closet Items:  {stats['closet_items']:>10}")
        print(f"Outfits:       {stats['outfits']:>10}")
        print(f"Outfit Links:  {stats['outfit_items']:>10}")
        print("=" * 40)
        
        total_records = sum(stats.values())
        print(f"Total Records: {total_records:>10}\n")
        
        return stats
    
    def dump_all_data(self):
        """Print all data in the database (excluding binary image data)."""
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                # Users
                print("\n" + "="*70)
                print("👥 USERS")
                print("="*70)
                cur.execute("SELECT user_id, name, style_preferences, color_preferences, created_at FROM users ORDER BY created_at DESC")
                users = cur.fetchall()
                
                if not users:
                    print("  (No users)")
                else:
                    for user in users:
                        print(f"\n  User ID: {user['user_id']}")
                        print(f"  Name: {user['name']}")
                        print(f"  Style Prefs: {user['style_preferences']}")
                        print(f"  Color Prefs: {user['color_preferences']}")
                        print(f"  Created: {user['created_at']}")
                
                # Closet Items
                print("\n" + "="*70)
                print("👕 CLOSET ITEMS")
                print("="*70)
                cur.execute("""
                    SELECT item_id, user_id, category, color, style, season, material,
                           LENGTH(image_data) as image_size,
                           image_embedding IS NOT NULL as has_img_emb,
                           text_embedding IS NOT NULL as has_txt_emb,
                           semantic_data, created_at
                    FROM closet_items 
                    ORDER BY created_at DESC
                """)
                items = cur.fetchall()
                
                if not items:
                    print("  (No items)")
                else:
                    for item in items:
                        print(f"\n  Item ID: {item['item_id']}")
                        print(f"  User ID: {item['user_id']}")
                        print(f"  Category: {item['category']}")
                        print(f"  Color: {item['color']}")
                        print(f"  Style: {item['style']}")
                        print(f"  Season: {item['season']}")
                        print(f"  Material: {item['material']}")
                        print(f"  Image Data: {item['image_size']} bytes" if item['image_size'] else "  Image Data: None")
                        print(f"  Image Embedding: {'✓' if item['has_img_emb'] else '✗'}")
                        print(f"  Text Embedding: {'✓' if item['has_txt_emb'] else '✗'}")
                        print(f"  Semantic Data: {item['semantic_data']}")
                        print(f"  Created: {item['created_at']}")
                
                # Outfits
                print("\n" + "="*70)
                print("👔 OUTFITS")
                print("="*70)
                cur.execute("""
                    SELECT outfit_id, user_id, score, event, reasoning, context, created_at
                    FROM outfits 
                    ORDER BY created_at DESC
                """)
                outfits = cur.fetchall()
                
                if not outfits:
                    print("  (No outfits)")
                else:
                    for outfit in outfits:
                        print(f"\n  Outfit ID: {outfit['outfit_id']}")
                        print(f"  User ID: {outfit['user_id']}")
                        print(f"  Score: {outfit['score']}")
                        print(f"  Event: {outfit['event']}")
                        print(f"  Reasoning: {outfit['reasoning']}")
                        print(f"  Context: {outfit['context']}")
                        print(f"  Created: {outfit['created_at']}")
                        
                        # Get items in this outfit
                        cur.execute("""
                            SELECT oi.position, ci.category, ci.color, ci.style
                            FROM outfit_items oi
                            JOIN closet_items ci ON oi.item_id = ci.item_id
                            WHERE oi.outfit_id = %s
                            ORDER BY oi.position
                        """, (outfit['outfit_id'],))
                        outfit_items = cur.fetchall()
                        
                        if outfit_items:
                            print(f"  Items ({len(outfit_items)}):")
                            for oi in outfit_items:
                                print(f"    {oi['position']}. {oi['color']} {oi['category']} ({oi['style']})")
                
                print("\n" + "="*70 + "\n")


def main():
    """CLI entry point for admin operations."""
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    
    command = sys.argv[1].lower()
    admin = DatabaseAdmin()
    
    if command == "clear":
        force = "--force" in sys.argv or "-f" in sys.argv
        admin.clear_all_data(force=force)
    
    elif command == "stats":
        admin.show_stats()
    
    elif command == "dump":
        admin.dump_all_data()
    
    else:
        print(f"❌ Unknown command: {command}")
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
