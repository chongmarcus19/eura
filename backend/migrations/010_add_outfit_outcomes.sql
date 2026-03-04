-- ============================================================================
-- Migration: Add Outfit Outcomes Table
-- Description: Creates outfit_outcomes table for outcome logging (Task 2.17)
--              Time-series table for WDL metrics and taste ledger feedback
-- Date: March 3, 2026
-- ============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS outfit_outcomes (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL,
    outfit_id UUID NOT NULL,
    outcome VARCHAR(20) NOT NULL CHECK (outcome IN ('wore', 'saved', 'rejected', 'tweaked')),
    notes TEXT,
    outcome_date DATE NOT NULL DEFAULT CURRENT_DATE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    -- Idempotency: one outcome per outfit per day prevents double-logging
    -- from simultaneous voice + button taps.
    -- Uses a stored DATE column instead of (created_at::date) expression
    -- to avoid timezone/volatility issues with expression-based unique indexes.
    CONSTRAINT uq_outfit_outcome_daily UNIQUE (user_id, outfit_id, outcome_date),

    CONSTRAINT fk_outcome_user FOREIGN KEY (user_id)
        REFERENCES users(user_id) ON DELETE CASCADE,
    CONSTRAINT fk_outcome_outfit FOREIGN KEY (outfit_id)
        REFERENCES outfits(outfit_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_outfit_outcomes_user_date
    ON outfit_outcomes(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_outfit_outcomes_wdl
    ON outfit_outcomes(user_id, outcome, created_at DESC)
    WHERE outcome = 'wore';

COMMIT;
