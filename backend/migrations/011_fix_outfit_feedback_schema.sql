-- ============================================================================
-- Migration: Fix outfit_feedback table schema drift
-- Description: schema.sql created outfit_feedback with (feedback_id UUID, feedback_type)
--              but code expects (id SERIAL, action, user_dials_snapshot).
--              This migration fixes production tables that were created from schema.sql.
-- Date: March 4, 2026
-- ============================================================================

BEGIN;

-- Only alter if the old schema is present (feedback_id column exists)
DO $$
BEGIN
    -- Check if the old 'feedback_id' column exists (schema.sql version)
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'outfit_feedback' AND column_name = 'feedback_id'
    ) THEN
        -- Drop the old primary key and column
        ALTER TABLE outfit_feedback DROP CONSTRAINT IF EXISTS outfit_feedback_pkey;
        ALTER TABLE outfit_feedback DROP COLUMN feedback_id;

        -- Add the correct id column
        ALTER TABLE outfit_feedback ADD COLUMN id SERIAL PRIMARY KEY;
    END IF;

    -- Rename feedback_type -> action if old column exists
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'outfit_feedback' AND column_name = 'feedback_type'
    ) THEN
        -- Drop the CHECK constraint on feedback_type
        ALTER TABLE outfit_feedback DROP CONSTRAINT IF EXISTS outfit_feedback_feedback_type_check;
        ALTER TABLE outfit_feedback RENAME COLUMN feedback_type TO action;
        -- Change type from VARCHAR(20) to VARCHAR (no length limit)
        ALTER TABLE outfit_feedback ALTER COLUMN action TYPE VARCHAR;
        ALTER TABLE outfit_feedback ALTER COLUMN action SET NOT NULL;
    END IF;

    -- Add user_dials_snapshot if missing
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'outfit_feedback' AND column_name = 'user_dials_snapshot'
    ) THEN
        ALTER TABLE outfit_feedback ADD COLUMN user_dials_snapshot JSONB;
    END IF;

    -- Add outfit_traits if missing
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'outfit_feedback' AND column_name = 'outfit_traits'
    ) THEN
        ALTER TABLE outfit_feedback ADD COLUMN outfit_traits JSONB;
    END IF;

    -- Change context from JSONB to VARCHAR if needed
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'outfit_feedback' AND column_name = 'context'
        AND data_type = 'jsonb'
    ) THEN
        ALTER TABLE outfit_feedback ALTER COLUMN context TYPE VARCHAR USING context::text;
    END IF;

    -- Drop old FK constraint on outfit_id if it exists (schema.sql had it, migration 001 didn't)
    ALTER TABLE outfit_feedback DROP CONSTRAINT IF EXISTS fk_outfit_feedback;

    -- Drop old indexes and create correct ones
    DROP INDEX IF EXISTS idx_feedback_user;
    DROP INDEX IF EXISTS idx_feedback_outfit;
    DROP INDEX IF EXISTS idx_feedback_type;
    DROP INDEX IF EXISTS idx_feedback_created;
END $$;

-- Ensure correct indexes exist
CREATE INDEX IF NOT EXISTS idx_outfit_feedback_user ON outfit_feedback(user_id);
CREATE INDEX IF NOT EXISTS idx_outfit_feedback_action ON outfit_feedback(action);
CREATE INDEX IF NOT EXISTS idx_outfit_feedback_created ON outfit_feedback(created_at);

COMMIT;
