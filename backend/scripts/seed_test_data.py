#!/usr/bin/env python3
"""
Seed Database with Test Data

This script populates the database with sample test data for frontend development:
- 1 Test user with full profile
- Multiple clothing items across categories
- Sample outfits
- Scheduled outfits

Usage:
    python3 scripts/seed_test_data.py
"""

import sys
import json
import uuid
import base64
from pathlib import Path
from datetime import datetime, date, timedelta
import psycopg2
from psycopg2.extras import RealDictCursor, Json
from passlib.context import CryptContext

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from utils.config import DATABASE_CONFIG

# Password hashing (same as api/auth.py)
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Test user credentials
TEST_USER_EMAIL = "test@mira.app"
TEST_USER_PASSWORD = "password123"
TEST_USER_NAME = "Test User"


def get_connection():
    """Get database connection"""
    return psycopg2.connect(**DATABASE_CONFIG, cursor_factory=RealDictCursor)


def clear_test_data():
    """Clear existing test data"""
    print("🗑️  Clearing existing test data...")
    
    conn = get_connection()
    cursor = conn.cursor()
    
    try:
        # Delete test user (will cascade to all related data)
        cursor.execute("DELETE FROM users WHERE email = %s", (TEST_USER_EMAIL,))
        deleted = cursor.rowcount
        conn.commit()
        print(f"   Deleted {deleted} test user(s) and related data")
    except Exception as e:
        conn.rollback()
        print(f"   Warning: {e}")
    finally:
        cursor.close()
        conn.close()


def create_test_user() -> str:
    """Create test user and return user_id"""
    print("\n👤 Creating test user...")
    
    conn = get_connection()
    cursor = conn.cursor()
    
    # Hash the password properly using bcrypt
    password_hash = pwd_context.hash(TEST_USER_PASSWORD)
    
    style_preferences = {
        "preferred_styles": ["casual", "smart_casual", "streetwear"],
        "avoided_styles": ["formal", "athletic"],
        "fit_preference": "regular",
        "favorite_brands": ["Nike", "Uniqlo", "Zara"]
    }
    
    color_preferences = {
        "favorite_colors": ["black", "grey", "navy", "white"],
        "avoid_colors": ["neon", "pink"],
        "prefer_neutral": True
    }
    
    preferences = {
        "notifications": True,
        "darkMode": True,
        "language": "en",
        "measurementUnit": "metric"
    }
    
    try:
        cursor.execute("""
            INSERT INTO users (
                email, password_hash, name, 
                style_preferences, color_preferences, preferences,
                created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING user_id
        """, (
            TEST_USER_EMAIL, password_hash, TEST_USER_NAME,
            Json(style_preferences), Json(color_preferences), Json(preferences),
            datetime.utcnow(), datetime.utcnow()
        ))
        
        user_id = str(cursor.fetchone()['user_id'])
        conn.commit()
        print(f"   ✅ Created user: {TEST_USER_EMAIL} (ID: {user_id})")
        return user_id
        
    except Exception as e:
        conn.rollback()
        print(f"   ❌ Error: {e}")
        raise
    finally:
        cursor.close()
        conn.close()


def load_image_as_bytes(image_path: Path) -> bytes:
    """Load image file as bytes"""
    if image_path.exists():
        with open(image_path, 'rb') as f:
            return f.read()
    return None


def create_closet_items(user_id: str) -> list:
    """Create sample closet items and return item_ids"""
    print("\n👕 Creating closet items...")
    
    images_dir = backend_path / "legacy" / "clothing_images"
    
    # Sample items with realistic data
    items = [
        # Upper clothes
        {
            "category": "upper_clothes",
            "subcategory": "t-shirt",
            "name": "Black Graphic Tee",
            "color": "black",
            "style": "casual",
            "season": "all_season",
            "material": "cotton",
            "brand": "Nike",
            "size": "M",
            "semantic_data": {
                "description": "Black cotton t-shirt with minimal graphic print",
                "formality_level": 2,
                "versatility_score": 8,
                "care_instructions": "Machine wash cold"
            },
            "is_favorite": True,
            "image_file": "grey_fit.jpg"
        },
        {
            "category": "upper_clothes",
            "subcategory": "hoodie",
            "name": "Grey Oversized Hoodie",
            "color": "grey",
            "style": "streetwear",
            "season": "fall_winter",
            "material": "cotton_blend",
            "brand": "Champion",
            "size": "L",
            "semantic_data": {
                "description": "Comfortable grey hoodie with kangaroo pocket",
                "formality_level": 1,
                "versatility_score": 7,
                "care_instructions": "Machine wash warm"
            },
            "is_favorite": False,
            "image_file": "grey_fit.jpg"
        },
        {
            "category": "upper_clothes",
            "subcategory": "flannel_shirt",
            "name": "Red Flannel Shirt",
            "color": "red",
            "style": "casual",
            "season": "fall_winter",
            "material": "flannel",
            "brand": "Uniqlo",
            "size": "M",
            "semantic_data": {
                "description": "Classic red and black plaid flannel shirt",
                "formality_level": 3,
                "versatility_score": 7,
                "care_instructions": "Machine wash cold"
            },
            "is_favorite": True,
            "image_file": "flannel.jpg"
        },
        {
            "category": "upper_clothes",
            "subcategory": "dress_shirt",
            "name": "White Oxford Shirt",
            "color": "white",
            "style": "smart_casual",
            "season": "all_season",
            "material": "oxford_cotton",
            "brand": "Brooks Brothers",
            "size": "M",
            "semantic_data": {
                "description": "Classic white oxford button-down shirt",
                "formality_level": 6,
                "versatility_score": 9,
                "care_instructions": "Dry clean or machine wash delicate"
            },
            "is_favorite": True,
            "image_file": "biz_casul.jpg"
        },
        {
            "category": "upper_clothes",
            "subcategory": "jacket",
            "name": "Khaki Field Jacket",
            "color": "khaki",
            "style": "casual",
            "season": "spring_fall",
            "material": "cotton",
            "brand": "Banana Republic",
            "size": "M",
            "semantic_data": {
                "description": "Military-inspired khaki field jacket with multiple pockets",
                "formality_level": 4,
                "versatility_score": 8,
                "care_instructions": "Machine wash cold"
            },
            "is_favorite": False,
            "image_file": "kango_fit.jpg"
        },
        
        # Pants
        {
            "category": "pants",
            "subcategory": "jeans",
            "name": "Dark Blue Slim Jeans",
            "color": "dark_blue",
            "style": "casual",
            "season": "all_season",
            "material": "denim",
            "brand": "Levi's",
            "size": "32",
            "semantic_data": {
                "description": "Classic dark wash slim fit jeans",
                "formality_level": 3,
                "versatility_score": 9,
                "care_instructions": "Machine wash cold, inside out"
            },
            "is_favorite": True,
            "image_file": "grey_fit.jpg"
        },
        {
            "category": "pants",
            "subcategory": "chinos",
            "name": "Navy Chinos",
            "color": "navy",
            "style": "smart_casual",
            "season": "all_season",
            "material": "cotton_twill",
            "brand": "J.Crew",
            "size": "32",
            "semantic_data": {
                "description": "Tailored navy chino pants",
                "formality_level": 5,
                "versatility_score": 8,
                "care_instructions": "Machine wash cold"
            },
            "is_favorite": True,
            "image_file": "biz_casul.jpg"
        },
        {
            "category": "pants",
            "subcategory": "joggers",
            "name": "Black Jogger Pants",
            "color": "black",
            "style": "athleisure",
            "season": "all_season",
            "material": "polyester_blend",
            "brand": "Adidas",
            "size": "M",
            "semantic_data": {
                "description": "Comfortable black jogger pants with tapered fit",
                "formality_level": 1,
                "versatility_score": 6,
                "care_instructions": "Machine wash cold"
            },
            "is_favorite": False,
            "image_file": "gym_fit.jpg"
        },
        {
            "category": "pants",
            "subcategory": "cargo_pants",
            "name": "Olive Cargo Pants",
            "color": "olive",
            "style": "streetwear",
            "season": "spring_fall",
            "material": "cotton",
            "brand": "Carhartt",
            "size": "32",
            "semantic_data": {
                "description": "Relaxed fit cargo pants with multiple pockets",
                "formality_level": 2,
                "versatility_score": 7,
                "care_instructions": "Machine wash cold"
            },
            "is_favorite": False,
            "image_file": "kango_fit.jpg"
        },
        
        # Shoes
        {
            "category": "shoes",
            "subcategory": "sneakers",
            "name": "White Leather Sneakers",
            "color": "white",
            "style": "casual",
            "season": "all_season",
            "material": "leather",
            "brand": "Common Projects",
            "size": "10",
            "semantic_data": {
                "description": "Minimalist white leather low-top sneakers",
                "formality_level": 4,
                "versatility_score": 10,
                "care_instructions": "Wipe clean with damp cloth"
            },
            "is_favorite": True,
            "image_file": None
        },
        {
            "category": "shoes",
            "subcategory": "boots",
            "name": "Brown Chelsea Boots",
            "color": "brown",
            "style": "smart_casual",
            "season": "fall_winter",
            "material": "leather",
            "brand": "Clarks",
            "size": "10",
            "semantic_data": {
                "description": "Classic brown suede Chelsea boots",
                "formality_level": 5,
                "versatility_score": 8,
                "care_instructions": "Use suede brush and protector spray"
            },
            "is_favorite": True,
            "image_file": None
        },
        {
            "category": "shoes",
            "subcategory": "running_shoes",
            "name": "Black Running Shoes",
            "color": "black",
            "style": "athletic",
            "season": "all_season",
            "material": "mesh_synthetic",
            "brand": "Nike",
            "size": "10",
            "semantic_data": {
                "description": "Lightweight black running shoes with cushioned sole",
                "formality_level": 1,
                "versatility_score": 5,
                "care_instructions": "Spot clean only"
            },
            "is_favorite": False,
            "image_file": "gym_fit.jpg"
        },
        
        # Accessories
        {
            "category": "accessories",
            "subcategory": "watch",
            "name": "Silver Minimalist Watch",
            "color": "silver",
            "style": "smart_casual",
            "season": "all_season",
            "material": "stainless_steel",
            "brand": "Timex",
            "size": "40mm",
            "semantic_data": {
                "description": "Clean dial minimalist watch with mesh strap",
                "formality_level": 5,
                "versatility_score": 9,
                "care_instructions": "Wipe with soft cloth"
            },
            "is_favorite": True,
            "image_file": None
        },
        {
            "category": "accessories",
            "subcategory": "belt",
            "name": "Black Leather Belt",
            "color": "black",
            "style": "formal",
            "season": "all_season",
            "material": "leather",
            "brand": "Coach",
            "size": "34",
            "semantic_data": {
                "description": "Classic black leather belt with silver buckle",
                "formality_level": 6,
                "versatility_score": 8,
                "care_instructions": "Condition leather periodically"
            },
            "is_favorite": False,
            "image_file": None
        },
        {
            "category": "accessories",
            "subcategory": "sunglasses",
            "name": "Black Wayfarer Sunglasses",
            "color": "black",
            "style": "casual",
            "season": "spring_summer",
            "material": "acetate",
            "brand": "Ray-Ban",
            "size": "52mm",
            "semantic_data": {
                "description": "Classic black wayfarer style sunglasses",
                "formality_level": 3,
                "versatility_score": 9,
                "care_instructions": "Store in case when not in use"
            },
            "is_favorite": True,
            "image_file": None
        }
    ]
    
    conn = get_connection()
    cursor = conn.cursor()
    item_ids = []
    
    try:
        for item in items:
            # Load image if available
            image_data = None
            if item.get("image_file"):
                image_path = images_dir / item["image_file"]
                image_data = load_image_as_bytes(image_path)
            
            cursor.execute("""
                INSERT INTO closet_items (
                    user_id, category, subcategory, name, color, style, 
                    season, material, brand, size, semantic_data,
                    is_favorite, image_data, display_image_data,
                    created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING item_id
            """, (
                user_id, item["category"], item.get("subcategory"), item["name"],
                item["color"], item["style"], item["season"], item["material"],
                item.get("brand"), item.get("size"), Json(item.get("semantic_data", {})),
                item.get("is_favorite", False), image_data, image_data,
                datetime.utcnow(), datetime.utcnow()
            ))
            
            item_id = str(cursor.fetchone()['item_id'])
            item_ids.append({
                "id": item_id,
                "name": item["name"],
                "category": item["category"]
            })
        
        conn.commit()
        print(f"   ✅ Created {len(item_ids)} closet items:")
        
        # Group by category
        categories = {}
        for item in item_ids:
            cat = item["category"]
            if cat not in categories:
                categories[cat] = []
            categories[cat].append(item["name"])
        
        for cat, names in categories.items():
            print(f"      {cat}: {len(names)} items")
        
        return item_ids
        
    except Exception as e:
        conn.rollback()
        print(f"   ❌ Error: {e}")
        raise
    finally:
        cursor.close()
        conn.close()


def create_outfits(user_id: str, items: list) -> list:
    """Create sample outfits from items"""
    print("\n👔 Creating outfits...")
    
    # Group items by category
    items_by_category = {}
    for item in items:
        cat = item["category"]
        if cat not in items_by_category:
            items_by_category[cat] = []
        items_by_category[cat].append(item)
    
    # Define outfit combinations
    outfit_definitions = [
        {
            "name": "Casual Friday",
            "event": "casual_work",
            "score": 8.5,
            "rating": 4,
            "reasoning": "A relaxed but put-together look perfect for casual Fridays. The flannel adds warmth while the dark jeans keep it grounded.",
            "season": "fall",
            "items": [
                ("upper_clothes", "Red Flannel Shirt"),
                ("pants", "Dark Blue Slim Jeans"),
                ("shoes", "White Leather Sneakers")
            ],
            "context": {
                "weather": "cool",
                "formality": "casual",
                "occasion": "work"
            }
        },
        {
            "name": "Smart Casual Meeting",
            "event": "business_casual",
            "score": 9.0,
            "rating": 5,
            "reasoning": "Professional yet approachable. The white oxford with navy chinos creates a clean, polished look suitable for client meetings.",
            "season": "all_season",
            "items": [
                ("upper_clothes", "White Oxford Shirt"),
                ("pants", "Navy Chinos"),
                ("shoes", "Brown Chelsea Boots")
            ],
            "context": {
                "weather": "moderate",
                "formality": "smart_casual",
                "occasion": "business_meeting"
            }
        },
        {
            "name": "Weekend Streetwear",
            "event": "weekend",
            "score": 8.0,
            "rating": 4,
            "reasoning": "Urban and comfortable. The hoodie and cargo pants combo gives off relaxed streetwear vibes.",
            "season": "fall",
            "items": [
                ("upper_clothes", "Grey Oversized Hoodie"),
                ("pants", "Olive Cargo Pants"),
                ("shoes", "White Leather Sneakers")
            ],
            "context": {
                "weather": "cool",
                "formality": "casual",
                "occasion": "weekend_outing"
            }
        },
        {
            "name": "Gym Ready",
            "event": "workout",
            "score": 7.5,
            "rating": 4,
            "reasoning": "Functional and comfortable for any workout. The black color scheme keeps it sleek.",
            "season": "all_season",
            "items": [
                ("upper_clothes", "Black Graphic Tee"),
                ("pants", "Black Jogger Pants"),
                ("shoes", "Black Running Shoes")
            ],
            "context": {
                "weather": "any",
                "formality": "athletic",
                "occasion": "gym"
            }
        },
        {
            "name": "Classic Casual",
            "event": "everyday",
            "score": 8.5,
            "rating": 4,
            "reasoning": "Timeless combination that works for almost any casual occasion. Clean and versatile.",
            "season": "all_season",
            "items": [
                ("upper_clothes", "Black Graphic Tee"),
                ("pants", "Dark Blue Slim Jeans"),
                ("shoes", "White Leather Sneakers")
            ],
            "context": {
                "weather": "moderate",
                "formality": "casual",
                "occasion": "everyday"
            }
        }
    ]
    
    conn = get_connection()
    cursor = conn.cursor()
    outfit_ids = []
    
    try:
        for outfit_def in outfit_definitions:
            # Create outfit
            cursor.execute("""
                INSERT INTO outfits (
                    user_id, name, event, score, rating, reasoning,
                    season, context, is_generated, is_favorite,
                    created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING outfit_id
            """, (
                user_id, outfit_def["name"], outfit_def["event"],
                outfit_def["score"], outfit_def["rating"], outfit_def["reasoning"],
                outfit_def["season"], Json(outfit_def["context"]),
                True, outfit_def["score"] >= 8.5,
                datetime.utcnow(), datetime.utcnow()
            ))
            
            outfit_id = str(cursor.fetchone()['outfit_id'])
            
            # Add outfit items
            position = 0
            for cat, item_name in outfit_def["items"]:
                # Find item ID
                item_id = None
                for item in items:
                    if item["category"] == cat and item["name"] == item_name:
                        item_id = item["id"]
                        break
                
                if item_id:
                    cursor.execute("""
                        INSERT INTO outfit_items (outfit_id, item_id, position)
                        VALUES (%s, %s, %s)
                    """, (outfit_id, item_id, position))
                    position += 1
            
            outfit_ids.append({
                "id": outfit_id,
                "name": outfit_def["name"],
                "score": outfit_def["score"]
            })
        
        conn.commit()
        print(f"   ✅ Created {len(outfit_ids)} outfits:")
        for outfit in outfit_ids:
            print(f"      - {outfit['name']} (score: {outfit['score']})")
        
        return outfit_ids
        
    except Exception as e:
        conn.rollback()
        print(f"   ❌ Error: {e}")
        raise
    finally:
        cursor.close()
        conn.close()


def create_scheduled_outfits(user_id: str, outfits: list) -> int:
    """Create scheduled outfits for upcoming days"""
    print("\n📅 Creating scheduled outfits...")
    
    conn = get_connection()
    cursor = conn.cursor()
    count = 0
    
    try:
        today = date.today()
        
        schedules = [
            {"days_ahead": 1, "occasion": "Team standup meeting"},
            {"days_ahead": 2, "occasion": "Client presentation"},
            {"days_ahead": 3, "occasion": "Coffee with friend"},
            {"days_ahead": 5, "occasion": "Weekend brunch"},
            {"days_ahead": 7, "occasion": "Date night"}
        ]
        
        for i, schedule in enumerate(schedules):
            if i < len(outfits):
                outfit_id = outfits[i % len(outfits)]["id"]
                scheduled_date = today + timedelta(days=schedule["days_ahead"])
                
                cursor.execute("""
                    INSERT INTO scheduled_outfits (
                        user_id, outfit_id, scheduled_date, occasion, created_at
                    )
                    VALUES (%s, %s, %s, %s, %s)
                """, (user_id, outfit_id, scheduled_date, schedule["occasion"], datetime.utcnow()))
                count += 1
        
        conn.commit()
        print(f"   ✅ Scheduled {count} outfits for upcoming days")
        return count
        
    except Exception as e:
        conn.rollback()
        print(f"   ❌ Error: {e}")
        raise
    finally:
        cursor.close()
        conn.close()


def print_summary(user_id: str):
    """Print summary of seeded data"""
    print("\n" + "=" * 60)
    print("📊 SEED DATA SUMMARY")
    print("=" * 60)
    
    conn = get_connection()
    cursor = conn.cursor()
    
    try:
        # Count items
        cursor.execute("SELECT COUNT(*) as count FROM closet_items WHERE user_id = %s", (user_id,))
        items_count = cursor.fetchone()['count']
        
        # Count outfits
        cursor.execute("SELECT COUNT(*) as count FROM outfits WHERE user_id = %s", (user_id,))
        outfits_count = cursor.fetchone()['count']
        
        # Count scheduled
        cursor.execute("SELECT COUNT(*) as count FROM scheduled_outfits WHERE user_id = %s", (user_id,))
        scheduled_count = cursor.fetchone()['count']
        
        print(f"""
Test User Credentials:
  📧 Email:    {TEST_USER_EMAIL}
  🔑 Password: password123

Data Created:
  👕 Closet Items:      {items_count}
  👔 Outfits:           {outfits_count}
  📅 Scheduled Outfits: {scheduled_count}

User ID: {user_id}
""")
        
    finally:
        cursor.close()
        conn.close()


def main():
    """Main function to seed test data"""
    print("\n" + "=" * 60)
    print("🌱 MIRA DATABASE SEEDER")
    print("=" * 60)
    
    try:
        # Step 1: Clear existing test data
        clear_test_data()
        
        # Step 2: Create test user
        user_id = create_test_user()
        
        # Step 3: Create closet items
        items = create_closet_items(user_id)
        
        # Step 4: Create outfits
        outfits = create_outfits(user_id, items)
        
        # Step 5: Create scheduled outfits
        create_scheduled_outfits(user_id, outfits)
        
        # Print summary
        print_summary(user_id)
        
        print("✅ Database seeding complete!")
        return 0
        
    except Exception as e:
        print(f"\n❌ Seeding failed: {e}")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
