-- Migration 007: Add lifecycle_state column to closet_items
-- Required for item lifecycle management (ACTIVE, ARCHIVED, OFFBOARDING, REMOVED)
-- Referenced by get_user_items() but was missing from schema

ALTER TABLE closet_items
    ADD COLUMN IF NOT EXISTS lifecycle_state VARCHAR(20) DEFAULT 'ACTIVE';

-- Add check constraint (only if column was just created — safe for re-runs)
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.check_constraints
        WHERE constraint_name = 'closet_items_lifecycle_state_check'
    ) THEN
        ALTER TABLE closet_items
            ADD CONSTRAINT closet_items_lifecycle_state_check
            CHECK (lifecycle_state IN ('ACTIVE', 'ARCHIVED', 'OFFBOARDING', 'REMOVED'));
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_closet_items_lifecycle
    ON closet_items(user_id, lifecycle_state);
