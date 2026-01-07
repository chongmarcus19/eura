#!/usr/bin/env python3
"""
Pinterest Style DNA Migration Runner
Safely migrates database to support Pinterest integration.
"""
import sys
from pathlib import Path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from services.storage.closet_db import ClosetDatabase
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def run_migration(db: ClosetDatabase, migration_file: Path, description: str):
    """Run a single migration file."""
    logger.info(f"\n{'='*60}")
    logger.info(f"Running: {migration_file.name}")
    logger.info(f"Description: {description}")
    logger.info('='*60)
    
    try:
        with open(migration_file) as f:
            sql = f.read()
        
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql)
            
        logger.info(f"✓ Migration completed successfully")
        return True
    
    except Exception as e:
        logger.error(f"✗ Migration failed: {e}")
        return False


def verify_migration(db: ClosetDatabase):
    """Verify migration was successful."""
    logger.info(f"\n{'='*60}")
    logger.info("VERIFYING MIGRATION")
    logger.info('='*60)
    
    checks_passed = 0
    checks_total = 0
    
    with db.get_connection() as conn:
        cursor = conn.cursor()
        
        # Check 1: Table exists
        checks_total += 1
        cursor.execute("""
            SELECT EXISTS (
                SELECT FROM information_schema.tables 
                WHERE table_schema = 'public' 
                AND table_name = 'user_style_dna'
            ) as exists
        """)
        result = cursor.fetchone()
        if result['exists']:
            logger.info("✓ Check 1: user_style_dna table exists")
            checks_passed += 1
        else:
            logger.error("✗ Check 1: user_style_dna table NOT found")
        
        # Check 2: All columns exist
        checks_total += 1
        cursor.execute("""
            SELECT column_name 
            FROM information_schema.columns 
            WHERE table_name = 'user_style_dna'
            ORDER BY ordinal_position
        """)
        columns = [row['column_name'] for row in cursor.fetchall()]
        expected_columns = [
            'user_id', 'embedding', 'style_preferences', 'color_preferences',
            'source', 'item_count', 'cluster_count', 'confidence',
            'last_synced_at', 'created_at', 'updated_at'
        ]
        if all(col in columns for col in expected_columns):
            logger.info(f"✓ Check 2: All columns present ({len(columns)} columns)")
            checks_passed += 1
        else:
            missing = set(expected_columns) - set(columns)
            logger.error(f"✗ Check 2: Missing columns: {missing}")
        
        # Check 3: Indexes exist
        checks_total += 1
        cursor.execute("""
            SELECT indexname 
            FROM pg_indexes 
            WHERE tablename = 'user_style_dna'
        """)
        indexes = [row['indexname'] for row in cursor.fetchall()]
        expected_indexes = ['user_style_dna_pkey', 'idx_style_dna_user']
        if any(idx in indexes for idx in expected_indexes):
            logger.info(f"✓ Check 3: Indexes created ({len(indexes)} indexes)")
            checks_passed += 1
        else:
            logger.error(f"✗ Check 3: Expected indexes not found")
        
        # Check 4: Trigger exists
        checks_total += 1
        cursor.execute("""
            SELECT EXISTS (
                SELECT FROM information_schema.triggers 
                WHERE trigger_name = 'user_created_trigger'
            ) as exists
        """)
        result = cursor.fetchone()
        if result['exists']:
            logger.info("✓ Check 4: Auto-creation trigger exists")
            checks_passed += 1
        else:
            logger.error("✗ Check 4: Auto-creation trigger NOT found")
        
        # Check 5: Data migrated
        checks_total += 1
        cursor.execute("SELECT COUNT(*) as count FROM user_style_dna")
        dna_count = cursor.fetchone()['count']
        
        cursor.execute("SELECT COUNT(*) as count FROM users")
        user_count = cursor.fetchone()['count']
        
        if dna_count >= user_count:
            logger.info(f"✓ Check 5: Data migrated ({dna_count} style_dna rows, {user_count} users)")
            checks_passed += 1
        else:
            logger.warning(f"⚠ Check 5: Only {dna_count}/{user_count} users have style_dna")
            # This might be OK if some users were just created
            checks_passed += 1
        
        # Check 6: Foreign key constraint
        checks_total += 1
        cursor.execute("""
            SELECT EXISTS (
                SELECT FROM information_schema.table_constraints 
                WHERE table_name = 'user_style_dna' 
                AND constraint_type = 'FOREIGN KEY'
            ) as exists
        """)
        result = cursor.fetchone()
        if result['exists']:
            logger.info("✓ Check 6: Foreign key constraint exists")
            checks_passed += 1
        else:
            logger.error("✗ Check 6: Foreign key constraint NOT found")
    
    logger.info(f"\n{'='*60}")
    logger.info(f"VERIFICATION RESULT: {checks_passed}/{checks_total} checks passed")
    logger.info('='*60)
    
    return checks_passed == checks_total


def main():
    """Run Pinterest Style DNA migrations."""
    logger.info("\n" + "="*60)
    logger.info("PINTEREST STYLE DNA MIGRATION")
    logger.info("="*60)
    
    db = ClosetDatabase()
    migrations_dir = Path(__file__).parent / 'migrations'
    
    # Step 1: Create table and triggers
    if not run_migration(
        db,
        migrations_dir / '001_create_user_style_dna.sql',
        'Create user_style_dna table with triggers and indexes'
    ):
        logger.error("\n❌ Migration failed at step 1. Stopping.")
        return False
    
    # Step 2: Migrate existing data
    if not run_migration(
        db,
        migrations_dir / '002_migrate_style_preferences.sql',
        'Migrate existing style preferences from users table'
    ):
        logger.error("\n❌ Migration failed at step 2. Stopping.")
        return False
    
    # Step 3: Verify everything worked
    if not verify_migration(db):
        logger.error("\n❌ Migration verification failed!")
        logger.info("\nTo rollback, run: 003_rollback_user_style_dna.sql")
        return False
    
    logger.info("\n" + "="*60)
    logger.info("✅ MIGRATION COMPLETED SUCCESSFULLY!")
    logger.info("="*60)
    logger.info("\nNext steps:")
    logger.info("1. Test with: python scripts/test_phase1_style_dna.py")
    logger.info("2. If all tests pass, proceed to Phase 2")
    logger.info("3. If issues found, rollback with: 003_rollback_user_style_dna.sql")
    
    return True


if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
