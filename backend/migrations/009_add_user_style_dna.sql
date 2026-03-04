-- ============================================================================
-- Migration: Add User Style DNA Table
-- Description: Creates user_style_dna table for taste ledger (Task 2.6)
--              Stores extracted user preferences for personalized styling
-- Date: March 3, 2026
-- ============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS user_style_dna (
    user_id UUID PRIMARY KEY,

    -- Extracted preferences (JSONB for flexibility)
    style_preferences JSONB DEFAULT '{}',
    -- Structure: {
    --   "fit_preference": "relaxed",
    --   "silhouette_preferences": ["high-waisted", "structured shoulders"],
    --   "pattern_preferences": ["minimal", "solid colors"],
    --   "material_preferences": ["cotton", "linen"],
    --   "formality_range": {"low": "casual", "high": "smart_casual"},
    --   "style_trajectory": "started new job, wants more polished looks"
    -- }

    color_preferences JSONB DEFAULT '{}',
    -- Structure: {
    --   "gravitates_toward": ["earth tones", "navy", "olive"],
    --   "avoids": ["neon", "pastels"],
    --   "favorite_combos": [["navy", "cream"], ["black", "olive"]]
    -- }

    dislikes_constraints JSONB DEFAULT '{}',
    -- Structure: {
    --   "items": ["cargo pants", "graphic tees"],
    --   "attributes": ["showing arms", "low-cut"],
    --   "stated_reasons": {"cargo pants": "too bulky"}
    -- }

    go_to_items JSONB DEFAULT '[]',
    -- Structure: [{"item_id": "uuid", "context": "Monday meetings", "frequency": "weekly"}]

    recent_outcomes_summary JSONB DEFAULT '{}',
    -- Denormalized summary of last 10 outcomes for prompt injection.
    -- Rebuilt on each new outcome from outfit_outcomes table.
    -- Structure: {
    --   "total_outcomes": 15,
    --   "wore_count_7d": 3,
    --   "recent": [
    --     {"outfit_id": "uuid", "outcome": "wore", "date": "2026-03-01"}
    --   ]
    -- }

    source VARCHAR(50) DEFAULT 'conversation',
    -- 'conversation' | 'pinterest' | 'manual' | 'onboarding'

    item_count INTEGER DEFAULT 0,
    confidence FLOAT DEFAULT 0.0,
    -- 0.0 = no data, 1.0 = high confidence (many signals)

    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_user_style_dna FOREIGN KEY (user_id)
        REFERENCES users(user_id) ON DELETE CASCADE
);

-- Auto-update timestamp (reuses existing function from schema.sql)
DROP TRIGGER IF EXISTS update_user_style_dna_updated_at ON user_style_dna;
CREATE TRIGGER update_user_style_dna_updated_at
    BEFORE UPDATE ON user_style_dna
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

COMMIT;
