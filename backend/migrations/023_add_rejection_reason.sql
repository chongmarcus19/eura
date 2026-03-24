-- Add rejection_reason JSONB column to outfit_outcomes
-- Stores structured extraction: {categories, reasoning, taste_signals, confidence}

ALTER TABLE outfit_outcomes
    ADD COLUMN IF NOT EXISTS rejection_reason JSONB;

COMMENT ON COLUMN outfit_outcomes.rejection_reason IS
    'Structured extraction from rejection: {categories, reasoning, taste_signals, confidence}';
