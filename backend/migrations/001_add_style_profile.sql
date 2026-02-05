-- ============================================================================
-- Migration: Add Style Profile System
-- Description: Adds style_dials, color_palette, colors_i_like to users table
--              Creates outfit_feedback table for learning loop
-- Date: February 4, 2026
-- ============================================================================

BEGIN;

-- Add style profile columns to users table
ALTER TABLE users 
ADD COLUMN IF NOT EXISTS style_dials JSONB DEFAULT '{
    "structured_relaxed": 5.0,
    "minimal_maximal": 5.0,
    "quiet_loud": 5.0,
    "classic_experimental": 5.0,
    "contrast": 5.0
}';

ALTER TABLE users 
ADD COLUMN IF NOT EXISTS color_palette JSONB DEFAULT NULL;
-- Structure:
-- {
--   "season": "Soft Autumn",
--   "undertone": "warm",
--   "best_colors": ["olive", "terracotta", ...],
--   "avoid_colors": ["bright white", "neon pink", ...],
--   "metal_preference": "gold",
--   "analyzed_at": "2026-02-03T10:30:00Z",
--   "source": "webcam_analysis"
-- }

ALTER TABLE users 
ADD COLUMN IF NOT EXISTS colors_i_like JSONB DEFAULT '[]';
-- User-editable color preferences: ["black", "navy", "burgundy"]

ALTER TABLE users
ADD COLUMN IF NOT EXISTS dials_initialized_at TIMESTAMP;

ALTER TABLE users
ADD COLUMN IF NOT EXISTS dials_source VARCHAR;
-- Values: 'pinterest' | 'hardcoded' | 'default'

ALTER TABLE users
ADD COLUMN IF NOT EXISTS dials_last_updated TIMESTAMP;

ALTER TABLE users
ADD COLUMN IF NOT EXISTS outfit_feedback_count INTEGER DEFAULT 0;

-- Create outfit_feedback table for learning loop
CREATE TABLE IF NOT EXISTS outfit_feedback (
    id SERIAL PRIMARY KEY,
    user_id UUID NOT NULL,
    outfit_id UUID NOT NULL,
    action VARCHAR NOT NULL,  -- 'save' | 'reject' | 'like' | 'dislike'
    context VARCHAR,           -- 'office' | 'date' | 'casual' | null
    
    -- Snapshot of user's dials at time of feedback
    user_dials_snapshot JSONB,
    
    -- Outfit traits (populated in Phase 3)
    outfit_traits JSONB,
    
    created_at TIMESTAMP DEFAULT NOW(),
    
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_outfit_feedback_user ON outfit_feedback(user_id);
CREATE INDEX IF NOT EXISTS idx_outfit_feedback_action ON outfit_feedback(action);
CREATE INDEX IF NOT EXISTS idx_outfit_feedback_created ON outfit_feedback(created_at);
CREATE INDEX IF NOT EXISTS idx_users_dials_source ON users(dials_source);

-- Add signature item columns to closet_items
ALTER TABLE closet_items
ADD COLUMN IF NOT EXISTS is_signature_candidate BOOLEAN DEFAULT FALSE;

ALTER TABLE closet_items
ADD COLUMN IF NOT EXISTS signature_confidence FLOAT;

ALTER TABLE closet_items
ADD COLUMN IF NOT EXISTS signature_source VARCHAR;
-- Values: 'pinterest_frequency' | 'usage_frequency' | 'user_flagged'

COMMIT;

-- Verification queries (run these manually after migration)
-- SELECT column_name FROM information_schema.columns WHERE table_name='users' AND column_name LIKE '%dial%';
-- SELECT column_name FROM information_schema.columns WHERE table_name='users' AND column_name LIKE '%color%';
-- \d outfit_feedback
