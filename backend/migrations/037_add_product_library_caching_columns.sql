-- Migration 031: Add caching + popularity columns to product_library
--
-- Enables the Mart → product_library auto-cache pipeline:
--   - last_seen_at: when was this product last surfaced by a search / pipeline
--   - times_shown: popularity signal (bump on every surface/display)
--   - source_type: provenance — 'mart_cached' | 'editorial' | 'direct_affiliate'
--
-- Staleness: products with last_seen_at > 60 days are candidates for refresh
-- or deactivation (stock/price likely out of date).

ALTER TABLE product_library
    ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    ADD COLUMN IF NOT EXISTS times_shown INTEGER DEFAULT 0,
    ADD COLUMN IF NOT EXISTS source_type VARCHAR(20) DEFAULT 'editorial'
        CHECK (source_type IN ('editorial', 'mart_cached', 'direct_affiliate'));

-- Index for staleness queries ("find products not seen in >60 days")
CREATE INDEX IF NOT EXISTS idx_product_library_last_seen
    ON product_library(last_seen_at)
    WHERE active = TRUE;

-- Index for filtering by source + active (common query pattern)
CREATE INDEX IF NOT EXISTS idx_product_library_source_active
    ON product_library(source_type, active);

-- Index for popularity-based sorting ("most-shown products")
CREATE INDEX IF NOT EXISTS idx_product_library_times_shown
    ON product_library(times_shown DESC)
    WHERE active = TRUE;
