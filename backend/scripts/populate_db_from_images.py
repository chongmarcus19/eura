#!/usr/bin/env python3
"""
Populate Database from Clothing Images

This script:
1. Clears existing closet items from the database
2. Creates a test user if it doesn't exist
3. Runs Pinterest style extraction to set user preferences (Option B pipeline)
4. Processes images from data/clothing_images through the full CV pipeline
5. Simulates "add to closet" flow for each image
6. Populates the database with real clothing items

Usage:
    python3 scripts/populate_db_from_images.py
    python3 scripts/populate_db_from_images.py --skip-pinterest  # Skip Pinterest sync
"""

import sys
import asyncio
import argparse
from pathlib import Path
import cv2
import logging
import os
from dotenv import load_dotenv

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

# Load environment variables
load_dotenv(backend_path / '.env')

from controller.mira_controller import MiraController
from services.storage import ClosetDatabase
from utils.config import DATABASE_CONFIG

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class DatabasePopulator:
    """Populates database with items from clothing images"""
    
    def __init__(self):
        self.db = ClosetDatabase()
        self.test_user_id = None
        self.images_dir = backend_path / "data" / "clothing_images"
        self.stats = {
            'total_images': 0,
            'successful': 0,
            'failed': 0,
            'items_added': 0
        }
    
    def clear_database(self):
        """Clear all existing closet items"""
        logger.info("=" * 60)
        logger.info("CLEARING DATABASE")
        logger.info("=" * 60)
        
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                
                # Delete all closet items (will cascade to outfit_items)
                cursor.execute("DELETE FROM closet_items")
                deleted_items = cursor.rowcount
                
                # Delete all outfits
                cursor.execute("DELETE FROM outfits")
                deleted_outfits = cursor.rowcount
                
                logger.info(f"✅ Deleted {deleted_items} items and {deleted_outfits} outfits")
                
        except Exception as e:
            logger.error(f"❌ Failed to clear database: {e}")
            raise
    
    def get_or_create_test_user(self) -> str:
        """Get or create test user and return user_id"""
        logger.info("\n" + "=" * 60)
        logger.info("SETTING UP TEST USER")
        logger.info("=" * 60)
        
        try:
            # Try to find existing test user
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT user_id FROM users WHERE name = %s", ("Test User",))
                result = cursor.fetchone()
                
                if result:
                    user_id = str(result['user_id'])
                    logger.info(f"✅ Found existing test user: {user_id}")
                    return user_id
            
            # Create new test user
            user_id = self.db.create_user(
                name="Test User",
                style_prefs={'preferred_style': 'casual', 'color_preferences': ['black', 'grey', 'blue']},
                color_prefs={'warm_tones': True, 'neutral': True}
            )
            
            logger.info(f"✅ Created new test user: {user_id}")
            return user_id
        
        except Exception as e:
            logger.error(f"❌ Failed to setup test user: {e}")
            raise
    
    async def extract_pinterest_style(self) -> bool:
        """
        Run Pinterest style extraction pipeline (Option B) and update user preferences.
        
        Returns:
            True if successful, False otherwise
        """
        logger.info("\n" + "=" * 60)
        logger.info("EXTRACTING STYLE FROM PINTEREST (Option B)")
        logger.info("=" * 60)
        
        # Check for Pinterest token
        access_token = os.getenv("PINTEREST_PRODUCTION_LIMITED_ACCESS_TOKEN")
        if not access_token:
            logger.warning("⚠️  No Pinterest token found - skipping style extraction")
            return False
        
        try:
            import httpx
            from services.pinterest.client import PinterestClient
            from services.pinterest.style_extractor import StyleProfileExtractor
            from services.computer_vision.fashion_clip_async import get_async_fashionclip
            
            # Initialize OpenAI client (optional for GPT-4V)
            openai_client = None
            openai_key = os.getenv("OPENAI_API_KEY")
            if openai_key:
                try:
                    from openai import AsyncOpenAI
                    openai_client = AsyncOpenAI(api_key=openai_key)
                    logger.info("✅ OpenAI client initialized (GPT-4V enabled)")
                except ImportError:
                    logger.warning("⚠️  openai package not installed")
            
            # Load FashionCLIP
            logger.info("📦 Loading Marqo-FashionCLIP...")
            fashionclip = await get_async_fashionclip()
            logger.info("✅ FashionCLIP ready")
            
            # Create style extractor
            extractor = StyleProfileExtractor(
                fashionclip=fashionclip,
                openai_client=openai_client,
                default_clusters=5
            )
            
            # Fetch pins from Pinterest
            logger.info("🌐 Fetching pins from Pinterest...")
            pin_images = []
            
            async with PinterestClient(access_token, sandbox=False) as client:
                user_info = await client.get_user_account()
                logger.info(f"✅ Connected as @{user_info.get('username', 'unknown')}")
                
                boards = await client.get_boards()
                logger.info(f"📋 Found {len(boards)} boards")
                
                # Download pin images
                async with httpx.AsyncClient(timeout=15.0) as http_client:
                    for board in boards[:5]:  # Limit to 5 boards
                        board_name = board.get('name', 'Unknown')
                        pins = await client.get_board_pins_list(board['id'], limit=20)
                        logger.info(f"   Board '{board_name}': {len(pins)} pins")
                        
                        for pin in pins:
                            if len(pin_images) >= 50:  # Max 50 pins
                                break
                            url = client.extract_image_url(pin)
                            if not url:
                                continue
                            try:
                                resp = await http_client.get(url, follow_redirects=True)
                                if resp.status_code == 200:
                                    pin_images.append((url, resp.content))
                            except:
                                pass
            
            logger.info(f"✅ Downloaded {len(pin_images)} pin images")
            
            if len(pin_images) < 3:
                logger.warning("⚠️  Not enough pins to extract style")
                return False
            
            # Run style extraction
            logger.info("🔬 Running Option B style extraction...")
            profile = await extractor.extract_profile(
                pin_images=pin_images,
                num_clusters=min(5, len(pin_images) // 3),
                skip_semantic=(openai_client is None)
            )
            
            # Build style preferences dict for DB
            style_prefs = {
                'source': 'pinterest',
                'extraction_method': 'option_b',
                'pin_count': profile.pin_count,
                'cluster_count': profile.cluster_count,
                'confidence': profile.confidence,
                **profile.style_preferences  # Merge GPT-4V preferences
            }
            
            # Store style DNA embedding as list (for JSON serialization)
            if profile.style_dna_embedding is not None:
                style_prefs['style_dna_embedding'] = profile.style_dna_embedding.tolist()
            
            # Update user preferences in DB
            success = self.db.update_user(
                user_id=self.test_user_id,
                style_prefs=style_prefs
            )
            
            if success:
                logger.info("✅ User style preferences updated in database")
                
                # Print extracted preferences
                logger.info("\n🎨 Extracted Style Preferences:")
                logger.info(f"   Overall style: {style_prefs.get('overall_style', 'N/A')}")
                logger.info(f"   Color palette: {style_prefs.get('color_palette', 'N/A')}")
                logger.info(f"   Style keywords: {style_prefs.get('style_keywords', 'N/A')}")
                logger.info(f"   Preferred fits: {style_prefs.get('preferred_fits', 'N/A')}")
                logger.info(f"   Formality: {style_prefs.get('formality_range', 'N/A')}")
                logger.info(f"   Similar brands: {style_prefs.get('brands_similar_to', 'N/A')}")
                logger.info(f"   Aesthetic refs: {style_prefs.get('aesthetic_references', 'N/A')}")
                logger.info(f"   Confidence: {profile.confidence:.2f}")
                
                return True
            else:
                logger.error("❌ Failed to update user preferences")
                return False
                
        except Exception as e:
            logger.error(f"❌ Pinterest style extraction failed: {e}")
            import traceback
            traceback.print_exc()
            return False

    async def process_image(self, image_path: Path, controller: MiraController) -> bool:
        """
        Process a single image through the add-to-closet pipeline.
        
        Args:
            image_path: Path to image file
            controller: MiraController instance
        
        Returns:
            True if successful, False otherwise
        """
        try:
            logger.info(f"\n📸 Processing: {image_path.name}")
            
            # Load image (cv2.imread returns BGR)
            frame_bgr = cv2.imread(str(image_path))
            if frame_bgr is None:
                logger.error(f"   ❌ Failed to load image")
                return False
            
            # Convert BGR to RGB (process_frame expects RGB)
            frame = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            
            logger.info(f"   Loaded image: {frame.shape}")
            
            # Send frame to controller
            await controller.process_frame(frame)
            logger.info(f"   Frame stored in session")
            
            # Directly call add-to-closet handler (bypass intent classification for efficiency)
            result = await controller._handle_closet_addition(
                params={},
                user_input="",
                context={}
            )
            
            # Check if successful
            if result.get('data', {}).get('success'):
                items_added = result['data'].get('items_added', 1)
                response = result.get('response', '')
                
                logger.info(f"   ✅ Success: {items_added} item(s) added")
                logger.info(f"   Response: {response}")
                
                self.stats['items_added'] += items_added
                return True
            else:
                reason = result.get('data', {}).get('reason', 'unknown')
                response = result.get('response', 'Failed to add items')
                logger.warning(f"   ⚠️  Failed ({reason}): {response}")
                return False
        
        except Exception as e:
            logger.error(f"   ❌ Error: {e}")
            return False
    
    async def populate_from_images(self, sample_size: int = None):
        """Main function to populate database from all images"""
        logger.info("\n" + "=" * 60)
        logger.info("PROCESSING IMAGES")
        logger.info("=" * 60)
        
        # Check if images directory exists
        if not self.images_dir.exists():
            logger.error(f"❌ Images directory not found: {self.images_dir}")
            return
        
        # Get all image files
        image_files = list(self.images_dir.glob("*.jpg")) + list(self.images_dir.glob("*.png"))
        
        # Limit to sample size if specified
        if sample_size:
            image_files = image_files[:sample_size]
            logger.info(f"🔬 SAMPLE MODE: Processing {sample_size} images (out of {len(list(self.images_dir.glob('*.jpg')) + list(self.images_dir.glob('*.png')))} total)")
        
        self.stats['total_images'] = len(image_files)
        
        if not image_files:
            logger.error(f"❌ No images found in {self.images_dir}")
            return
        
        logger.info(f"Found {len(image_files)} images to process")
        
        # Create controller
        controller = MiraController(user_id=self.test_user_id)
        
        # Process each image
        for i, image_path in enumerate(image_files, 1):
            logger.info(f"\n--- Image {i}/{len(image_files)} ---")
            
            success = await self.process_image(image_path, controller)
            
            if success:
                self.stats['successful'] += 1
            else:
                self.stats['failed'] += 1
            
            # Small delay to avoid overwhelming the system
            await asyncio.sleep(0.5)
    
    def print_summary(self):
        """Print summary statistics"""
        logger.info("\n" + "=" * 60)
        logger.info("SUMMARY")
        logger.info("=" * 60)
        logger.info(f"Total images processed: {self.stats['total_images']}")
        logger.info(f"✅ Successful: {self.stats['successful']}")
        logger.info(f"❌ Failed: {self.stats['failed']}")
        logger.info(f"👕 Total items added to DB: {self.stats['items_added']}")
        
        if self.stats['total_images'] > 0:
            success_rate = (self.stats['successful'] / self.stats['total_images']) * 100
            logger.info(f"📊 Success rate: {success_rate:.1f}%")
        
        logger.info("=" * 60)


async def main(skip_pinterest: bool = False, sample_size: int = None):
    """Main entry point"""
    print("\n🚀 Database Population Script")
    print("=" * 60)
    print("This will:")
    print("  1. Clear all existing closet items")
    if not skip_pinterest:
        print("  2. Extract style preferences from Pinterest")
    if sample_size:
        print(f"  3. Process {sample_size} sample images from data/clothing_images")
    else:
        print("  3. Process images from data/clothing_images")
    print("  4. Add detected items to the database")
    print("=" * 60)
    
    # Confirm before proceeding
    response = input("\n⚠️  This will DELETE all existing items. Continue? (yes/no): ")
    if response.lower() not in ['yes', 'y']:
        print("❌ Cancelled")
        return
    
    try:
        populator = DatabasePopulator()
        
        # 1. Clear database
        populator.clear_database()
        
        # 2. Setup test user
        populator.test_user_id = populator.get_or_create_test_user()
        
        # 3. Extract Pinterest style (Option B pipeline)
        if not skip_pinterest:
            await populator.extract_pinterest_style()
        else:
            logger.info("\n⏭️  Skipping Pinterest style extraction (--skip-pinterest)")
        
        # 4. Populate from images
        await populator.populate_from_images(sample_size=sample_size)
        
        # 5. Print summary
        populator.print_summary()
        
        print("\n🎉 Database population complete!")
        
    except KeyboardInterrupt:
        print("\n\n⚠️  Interrupted by user")
    except Exception as e:
        logger.error(f"\n❌ Fatal error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Populate database from clothing images")
    parser.add_argument(
        '--skip-pinterest', 
        action='store_true',
        help='Skip Pinterest style extraction'
    )
    parser.add_argument(
        '--sample',
        type=int,
        metavar='N',
        help='Process only N sample images (e.g., --sample 5)'
    )
    args = parser.parse_args()
    
    asyncio.run(main(skip_pinterest=args.skip_pinterest, sample_size=args.sample))
