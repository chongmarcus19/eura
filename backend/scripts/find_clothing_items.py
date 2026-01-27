"""Script to find items with 'clothing item' as name/category in database"""
import sys
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from services.storage.closet_db import ClosetDatabase

db = ClosetDatabase()

with db.get_connection() as conn:
    with conn.cursor() as cur:
        # First get the actual column names
        cur.execute('''
            SELECT column_name 
            FROM information_schema.columns 
            WHERE table_name = 'closet_items'
            ORDER BY ordinal_position
        ''')
        columns = [row['column_name'] for row in cur.fetchall()]
        print(f"Closet items columns: {', '.join(columns)}\n")
        
        # Find items with 'clothing item' as category
        cur.execute('''
            SELECT item_id, user_id, category, subcategory, color, style, season, material, created_at
            FROM closet_items
            WHERE LOWER(category) = 'clothing item'
               OR LOWER(subcategory) = 'clothing item'
               OR LOWER(style) = 'clothing item'
            ORDER BY created_at DESC
            LIMIT 20
        ''')
        
        items = cur.fetchall()
        print(f'\nFound {len(items)} items with "clothing item" in metadata\n')
        print('=' * 100)
        
        for i, item in enumerate(items, 1):
            print(f'\n[{i}] Item ID: {item["item_id"]}')
            print(f'    User: {str(item["user_id"])[:20]}...')
            print(f'    Category: {item["category"]}')
            print(f'    Subcategory: {item.get("subcategory", "N/A")}')
            print(f'    Color: {item["color"]}')
            print(f'    Style: {item["style"]}')
            print(f'    Season: {item.get("season", "N/A")}')
            print(f'    Material: {item.get("material", "N/A")}')
            print(f'    Created: {item["created_at"]}')
            
        print('\n' + '=' * 100)
