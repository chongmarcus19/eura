#!/usr/bin/env python3
"""
Database initialization script for Mira.
Creates database and runs schema to set up all tables.

Usage:
    python -m backend.scripts.init_db
"""
import sys
from pathlib import Path
import psycopg2
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from backend.utils.config import DATABASE_CONFIG


def create_database():
    """Create the Mira database if it doesn't exist"""
    # Connect to postgres database to create mira_db
    conn_params = DATABASE_CONFIG.copy()
    db_name = conn_params.pop('database')
    conn_params['database'] = 'postgres'
    
    conn = psycopg2.connect(**conn_params)
    conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    cursor = conn.cursor()
    
    try:
        # Check if database exists
        cursor.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", 
            (db_name,)
        )
        
        if cursor.fetchone():
            print(f"✅ Database '{db_name}' already exists")
        else:
            cursor.execute(f"CREATE DATABASE {db_name}")
            print(f"✅ Database '{db_name}' created successfully")
    
    except Exception as e:
        print(f"❌ Error creating database: {e}")
        raise
    finally:
        cursor.close()
        conn.close()


def run_schema():
    """Run the schema SQL file to create tables"""
    schema_path = Path(__file__).parent.parent / 'services' / 'storage' / 'schema.sql'
    
    if not schema_path.exists():
        raise FileNotFoundError(f"Schema file not found: {schema_path}")
    
    conn = psycopg2.connect(**DATABASE_CONFIG)
    cursor = conn.cursor()
    
    try:
        with open(schema_path, 'r') as f:
            schema_sql = f.read()
        
        cursor.execute(schema_sql)
        conn.commit()
        print("✅ Schema executed successfully")
        print("✅ Tables created: users, closet_items, outfits, outfit_items")
    
    except Exception as e:
        conn.rollback()
        print(f"❌ Error running schema: {e}")
        raise
    finally:
        cursor.close()
        conn.close()


def verify_tables():
    """Verify that all tables were created"""
    conn = psycopg2.connect(**DATABASE_CONFIG)
    cursor = conn.cursor()
    
    try:
        cursor.execute("""
            SELECT table_name 
            FROM information_schema.tables 
            WHERE table_schema = 'public'
            ORDER BY table_name
        """)
        
        tables = [row[0] for row in cursor.fetchall()]
        expected_tables = ['users', 'closet_items', 'outfits', 'outfit_items']
        
        print("\n📋 Database Tables:")
        for table in tables:
            status = "✅" if table in expected_tables else "ℹ️"
            print(f"  {status} {table}")
        
        missing = set(expected_tables) - set(tables)
        if missing:
            print(f"\n⚠️  Missing tables: {missing}")
            return False
        
        print("\n✅ All required tables verified!")
        return True
    
    except Exception as e:
        print(f"❌ Error verifying tables: {e}")
        return False
    finally:
        cursor.close()
        conn.close()


def main():
    """Main initialization function"""
    print("🚀 Initializing Mira Database\n")
    print("=" * 50)
    
    try:
        # Step 1: Create database
        print("\n📦 Step 1: Creating database...")
        create_database()
        
        # Step 2: Run schema
        print("\n📝 Step 2: Running schema...")
        run_schema()
        
        # Step 3: Verify
        print("\n🔍 Step 3: Verifying tables...")
        if not verify_tables():
            print("\n⚠️  Initialization completed with warnings")
            return 1

        # Step 4: Backfill layer_position for any existing items that lack it
        # (relevant when seeding a DB with imported data)
        print("\n🏷️  Step 4: Backfilling layer_position...")
        try:
            from scripts.backfill_layer_positions import backfill
            backfill()
        except ImportError:
            # Running as __main__ rather than as a module — adjust path
            sys.path.insert(0, str(Path(__file__).parent))
            from backfill_layer_positions import backfill
            backfill()

        print("\n" + "=" * 50)
        print("🎉 Database initialization complete!")
        print("=" * 50)
        return 0
    
    except Exception as e:
        print(f"\n❌ Initialization failed: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
