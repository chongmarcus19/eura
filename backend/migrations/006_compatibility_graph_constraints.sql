-- Migration 006: Compatibility graph constraints and performance index.
--
-- 1. CHECK constraints enforce 0.0–1.0 range on all score columns at the DB level.
--    Application already clips correctly, but a DB constraint is a backstop against
--    bugs that bypass the Python path (direct SQL, scripts, future migrations).
--
-- 2. Partial composite index on (user_id, composite_score) WHERE same_layer = FALSE
--    supports get_anchor_connectivity() which always filters on same_layer = FALSE.
--    A partial index is smaller and faster than a full (user_id, same_layer) index.

-- Add constraints only if they don't already exist (idempotent)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.check_constraints WHERE constraint_name = 'chk_tone_compat') THEN
        ALTER TABLE item_compatibility ADD CONSTRAINT chk_tone_compat CHECK (tone_compat BETWEEN 0.0 AND 1.0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.check_constraints WHERE constraint_name = 'chk_formality_compat') THEN
        ALTER TABLE item_compatibility ADD CONSTRAINT chk_formality_compat CHECK (formality_compat BETWEEN 0.0 AND 1.0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.check_constraints WHERE constraint_name = 'chk_pattern_compat') THEN
        ALTER TABLE item_compatibility ADD CONSTRAINT chk_pattern_compat CHECK (pattern_compat BETWEEN 0.0 AND 1.0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.check_constraints WHERE constraint_name = 'chk_boldness_compat') THEN
        ALTER TABLE item_compatibility ADD CONSTRAINT chk_boldness_compat CHECK (boldness_compat BETWEEN 0.0 AND 1.0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.check_constraints WHERE constraint_name = 'chk_visual_similarity') THEN
        ALTER TABLE item_compatibility ADD CONSTRAINT chk_visual_similarity CHECK (visual_similarity BETWEEN 0.0 AND 1.0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.check_constraints WHERE constraint_name = 'chk_style_fit') THEN
        ALTER TABLE item_compatibility ADD CONSTRAINT chk_style_fit CHECK (style_fit BETWEEN 0.0 AND 1.0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.check_constraints WHERE constraint_name = 'chk_occasion_overlap') THEN
        ALTER TABLE item_compatibility ADD CONSTRAINT chk_occasion_overlap CHECK (occasion_overlap BETWEEN 0.0 AND 1.0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.check_constraints WHERE constraint_name = 'chk_co_occurrence') THEN
        ALTER TABLE item_compatibility ADD CONSTRAINT chk_co_occurrence CHECK (co_occurrence BETWEEN 0.0 AND 1.0);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.check_constraints WHERE constraint_name = 'chk_composite_score') THEN
        ALTER TABLE item_compatibility ADD CONSTRAINT chk_composite_score CHECK (composite_score BETWEEN 0.0 AND 1.0);
    END IF;
END $$;

-- Partial index for anchor connectivity queries (same_layer = FALSE is constant filter)
CREATE INDEX IF NOT EXISTS idx_compat_user_cross_layer
    ON item_compatibility(user_id, composite_score DESC)
    WHERE same_layer = FALSE;

INSERT INTO schema_migrations (migration_name, applied_at)
VALUES ('006_compatibility_graph_constraints.sql', NOW())
ON CONFLICT (migration_name) DO NOTHING;
