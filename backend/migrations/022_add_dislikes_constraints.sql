-- Add dislikes_constraints column to user_style_dna
-- This column was defined in the original 009 migration file but was not
-- present in the version that was actually applied to the production DB.
ALTER TABLE user_style_dna
    ADD COLUMN IF NOT EXISTS dislikes_constraints JSONB DEFAULT '{}';
