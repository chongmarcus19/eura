"""
Migration script to remove style_preferences and color_preferences from users table.
Run this after data has been migrated to user_style_dna table.
"""
import sys
from pathlib import Path

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from services.storage.closet_db import ClosetDatabase

def run_migration():
    print("="*60)
    print("MIGRATION: Remove style_preferences and color_preferences")
    print("           from users table")
    print("="*60)
    
    db = ClosetDatabase()
    
    with db.get_connection() as conn:
        cursor = conn.cursor()
        
        # Check current state
        print("\n1. Checking current schema...")
        cursor.execute("""
            SELECT column_name 
            FROM information_schema.columns 
            WHERE table_name = 'users' AND column_name IN ('style_preferences', 'color_preferences')
        """)
        old_columns = [row['column_name'] for row in cursor.fetchall()]
        
        if not old_columns:
            print("   ✓ Columns already removed. Nothing to do.")
            return
        
        print(f"   Found columns to remove: {old_columns}")
        
        # Check if user_style_dna table exists
        print("\n2. Verifying user_style_dna table exists...")
        cursor.execute("""
            SELECT EXISTS (
                SELECT FROM information_schema.tables 
                WHERE table_name = 'user_style_dna'
            )
        """)
        if not cursor.fetchone()['exists']:
            print("   ❌ ERROR: user_style_dna table doesn't exist!")
            print("   Run 001_create_user_style_dna.sql first.")
            return
        print("   ✓ user_style_dna table exists")
        
        # Check data has been migrated
        print("\n3. Checking migration status...")
        cursor.execute("SELECT COUNT(*) as count FROM user_style_dna")
        style_dna_count = cursor.fetchone()['count']
        cursor.execute("SELECT COUNT(*) as count FROM users")
        user_count = cursor.fetchone()['count']
        
        print(f"   Users: {user_count}")
        print(f"   Style DNA records: {style_dna_count}")
        
        if style_dna_count < user_count:
            print(f"   ⚠️  WARNING: Only {style_dna_count}/{user_count} users have style DNA")
            response = input("   Continue anyway? (yes/no): ")
            if response.lower() != 'yes':
                print("   Migration cancelled.")
                return
        
        # Drop the columns
        print("\n4. Dropping columns...")
        if 'style_preferences' in old_columns:
            cursor.execute("ALTER TABLE users DROP COLUMN style_preferences")
            print("   ✓ Dropped style_preferences")
        
        if 'color_preferences' in old_columns:
            cursor.execute("ALTER TABLE users DROP COLUMN color_preferences")
            print("   ✓ Dropped color_preferences")
        
        # Add comments
        cursor.execute("""
            COMMENT ON TABLE users IS 
            'User account information. Style preferences stored in user_style_dna table.'
        """)
        cursor.execute("""
            COMMENT ON TABLE user_style_dna IS 
            'User style DNA and preferences, with vector embeddings for semantic matching.'
        """)
        print("   ✓ Added table comments")
        
        conn.commit()
        
        print("\n" + "="*60)
        print("✅ MIGRATION COMPLETED SUCCESSFULLY!")
        print("="*60)
        print("\nNext steps:")
        print("- Test user creation and retrieval")
        print("- Verify Pinterest integration still works")
        print("- Test methods that use style preferences")

if __name__ == "__main__":
    try:
        run_migration()
    except Exception as e:
        print(f"\n❌ Migration failed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
