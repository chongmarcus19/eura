-- 041_add_inspo_collage_cache.sql
--
-- Cache rendered Gemini flat-lay collages so we don't re-render the same
-- outfit on every view. Each collage costs ~$0.01 + 5s to render — caching
-- eliminates both cost and latency after the first view.
--
-- Cache is invalidated by:
--   - Setting cached_collage_data = NULL explicitly
--   - Hashing the items list (stored as collage_items_hash) so if the outfit
--     items change, we re-render
--
-- Not stored in S3 yet — keeping PNGs in DB BYTEA is fine at current scale
-- (~100KB per collage × 10K outfits = 1GB, well within Postgres comfort).

ALTER TABLE inspo_outfits
    ADD COLUMN IF NOT EXISTS cached_collage_data BYTEA,
    ADD COLUMN IF NOT EXISTS cached_collage_renderer TEXT,  -- 'gemini' | 'python'
    ADD COLUMN IF NOT EXISTS cached_collage_generated_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS collage_items_hash TEXT;  -- md5 of sorted item IDs, for invalidation

CREATE INDEX IF NOT EXISTS idx_inspo_outfits_collage_hash
    ON inspo_outfits(collage_items_hash)
    WHERE cached_collage_data IS NOT NULL;
