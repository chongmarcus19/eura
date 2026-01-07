#!/usr/bin/env python3
"""
Repopulate Database Using Real Add-to-Closet Pipeline

This script:
1. Clears existing closet items from the database
2. Creates/gets test user
3. Processes each image in data/items through the REAL add_item_from_upload() pipeline
4. Ensures proper semantic extraction via GPT-4 Vision

This simulates actual user uploads to ensure data quality.
"""

import sys
import asyncio
from pathlib import Path
import logging

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from controller.mira_controller import MiraController
from services.storage import ClosetDatabase

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class DatabaseRepopulator:
    """Repopulates database with items using real pipeline"""
    
    def __init__(self):
        self.db = ClosetDatabase()
        self.test_user_id = None
        self.items_dir = backend_path / "legacy" / "clothing_images"
        self.stats = {
            'total_images': 0,
            'successful': 0,
            'failed': 0
        }
    
    def clear_database(self):
        """Clear all existing closet items"""
        logger.info("=" * 70)
        logger.info("STEP 1: CLEARING DATABASE")
        logger.info("=" * 70)
        
        try:
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                
                # Delete all closet items (cascades to outfit_items)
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
        """Get or create test user"""
        logger.info("\n" + "=" * 70)
        logger.info("STEP 2: SETTING UP TEST USER")
        logger.info("=" * 70)
        
        try:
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
    
    async def process_image_through_pipeline(self, image_path: Path, controller: MiraController) -> bool:
        """
        Process image through REAL add_item_from_upload() pipeline.
        
        This ensures:
        - GPT-4 Vision extracts semantics
        - Proper descriptions are generated
        - Embeddings are created
        - Data matches real user uploads
        """
        try:
            logger.info(f"\n📸 Processing: {image_path.name}")
            
            # Read image bytes
            with open(image_path, 'rb') as f:
                image_bytes = f.read()
            
            logger.info(f"   Image size: {len(image_bytes) / 1024:.1f} KB")
            
            # Call the REAL add_item_from_upload method
            # This goes through the full pipeline:
            # 1. Image type classification
            # 2. Segmentation (CLIPSeg or SegFormer)
            # 3. GPT-4 Vision semantic extraction
            # 4. Embedding generation
            # 5. Database storage
            result = await controller.add_item_from_upload(image_bytes)
            
            logger.info(f"   ✅ Added: {result['display_name']}")
            logger.info(f"   - Type: {result['base_type']}")
            logger.info(f"   - Color: {result['color']}")
            logger.info(f"   - Item ID: {result['item_id']}")
            
            return True
            
        except Exception as e:
            logger.error(f"   ❌ Failed: {str(e)}")
            return False
    
    async def populate_from_items(self):
        """Process all images through real pipeline"""
        logger.info("\n" + "=" * 70)
        logger.info("STEP 3: PROCESSING IMAGES THROUGH REAL PIPELINE")
        logger.info("=" * 70)
        
        # Check directory
        if not self.items_dir.exists():
            logger.error(f"❌ Directory not found: {self.items_dir}")
            return
        
        # Get all image files
        image_files = sorted(list(self.items_dir.glob("*.jpg")) + list(self.items_dir.glob("*.png")))
        self.stats['total_images'] = len(image_files)
        
        if not image_files:
            logger.error(f"❌ No images found in {self.items_dir}")
            return
        
        logger.info(f"Found {len(image_files)} images to process\n")
        
        # Create controller (this initializes the full CV pipeline)
        controller = MiraController(user_id=self.test_user_id)
        
        # Process each image
        for i, image_path in enumerate(image_files, 1):
            logger.info(f"--- Image {i}/{len(image_files)} ---")
            
            success = await self.process_image_through_pipeline(image_path, controller)
            
            if success:
                self.stats['successful'] += 1
            else:
                self.stats['failed'] += 1
            
            # Small delay between items
            await asyncio.sleep(1)
    
    def print_summary(self):
        """Print final summary"""
        logger.info("\n" + "=" * 70)
        logger.info("SUMMARY")
        logger.info("=" * 70)
        logger.info(f"Total images: {self.stats['total_images']}")
        logger.info(f"✅ Successful: {self.stats['successful']}")
        logger.info(f"❌ Failed: {self.stats['failed']}")
        
        if self.stats['total_images'] > 0:
            success_rate = (self.stats['successful'] / self.stats['total_images']) * 100
            logger.info(f"📊 Success rate: {success_rate:.1f}%")
        
        logger.info("=" * 70)
    
    async def verify_data_quality(self):
        """Verify that items have proper semantic descriptions"""
        logger.info("\n" + "=" * 70)
        logger.info("STEP 4: VERIFYING DATA QUALITY")
        logger.info("=" * 70)
        
        try:
            items = self.db.get_user_items(self.test_user_id)
            logger.info(f"Found {len(items)} items in database\n")
            
            for item in items:
                semantic_data = item.get('semantic_data', {})
                description = semantic_data.get('description', 'MISSING')
                display_name = semantic_data.get('display_name', 'MISSING')
                
                # Check if description is natural (not just concatenated attributes)
                is_natural = description != 'MISSING' and len(description.split()) > 2
                status = "✅" if is_natural else "⚠️"
                
                logger.info(f"{status} {item['category']}")
                logger.info(f"   Display Name: {display_name}")
                logger.info(f"   Description: {description}")
                logger.info(f"   Color: {item.get('color', 'unknown')}")
                logger.info("")
            
        except Exception as e:
            logger.error(f"❌ Verification failed: {e}")


async def main():
    """Main entry point"""
    print("\n🚀 Database Repopulation Script")
    print("=" * 70)
    print("This will:")
    print("  1. Clear all existing closet items")
    print("  2. Process images through REAL add_item_from_upload() pipeline")
    print("  3. Use GPT-4 Vision for semantic extraction")
    print("  4. Verify data quality")
    print("=" * 70)
    
    # Confirm
    response = input("\n⚠️  This will DELETE all existing items. Continue? (yes/no): ")
    if response.lower() not in ['yes', 'y']:
        print("❌ Cancelled")
        return
    
    try:
        populator = DatabaseRepopulator()
        
        # 1. Clear database
        populator.clear_database()
        
        # 2. Setup test user
        populator.test_user_id = populator.get_or_create_test_user()
        
        # 3. Process images
        await populator.populate_from_items()
        
        # 4. Print summary
        populator.print_summary()
        
        # 5. Verify data quality
        await populator.verify_data_quality()
        
        print("\n🎉 Database repopulation complete!")
        print("✅ All items processed through real pipeline with GPT-4 Vision")
        
    except KeyboardInterrupt:
        print("\n\n⚠️  Interrupted by user")
    except Exception as e:
        logger.error(f"\n❌ Fatal error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
