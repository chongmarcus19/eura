-- Migration 042: Internal-closet D1 add-only columns + partial image-embedding index.
--
-- Adds the five columns the internal-closet rewire depends on (source/confidence/
-- last_referenced_at + the two S3 url columns), and converts the image_embedding HNSW
-- index to a PARTIAL index so heard rows (which carry no image vector) are excluded.
--
-- ADD-ONLY and idempotent: every ALTER uses ADD COLUMN IF NOT EXISTS, the CHECK and the
-- index are guarded, so this is safe to re-run and never rewrites/loses existing data.
-- Landing this file flips the two pending contract guards
-- (test_d1_migration_uses_canonical_names_once_landed, test_image_url_columns_present_after_d1)
-- from skip -> active drift-asserts. Canonical names per #266.
--
-- NOTE ON EXISTING ROWS: `source` and `confidence` are added WITHOUT a default, so
-- pre-existing closet_items rows are left NULL (honest "unclassified") rather than being
-- mislabeled 'seen'. New writes set both explicitly (SeenItem.source defaults to "seen";
-- mart purchases write "bought"). If founder wants pre-existing bought rows classified,
-- backfill in a follow-up — this migration intentionally does not guess provenance.

-- Source discriminator: seen (camera) | bought (mart) | heard (conversation).
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS source VARCHAR(20);

-- CHECK constraint (guarded so re-runs are safe; mirrors migration 007). NULL passes the
-- CHECK, so pre-existing unclassified rows are allowed.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.check_constraints
        WHERE constraint_name = 'closet_items_source_check'
    ) THEN
        ALTER TABLE closet_items
            ADD CONSTRAINT closet_items_source_check
            CHECK (source IN ('seen', 'bought', 'heard'));
    END IF;
END $$;

-- Confidence (phrasing-tier input, 0..1 with read-time decay). DOUBLE PRECISION so a value
-- like 0.85 round-trips exactly to Python float and compares cleanly against tier thresholds.
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS confidence DOUBLE PRECISION;

-- Last-referenced timestamp (read-time decay input). Nullable; the read path falls back to
-- created_at when NULL. Canonical name matches created_at/updated_at.
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS last_referenced_at TIMESTAMPTZ;

-- S3 image urls (nullable — the S3 write is founder-lane; None until a crop is uploaded).
-- Adding both resolves the handlers/__init__.py:31 select-drift (columns selected but absent).
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS image_url TEXT;
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS display_image_url TEXT;

-- Convert the image_embedding HNSW index to PARTIAL: heard rows leave image_embedding NULL,
-- so index only the rows that carry a vector. Drop-then-create (same name) mirrors migration
-- 017; keeps a single image_embedding index rather than adding a second one over the same
-- column. Plain CREATE INDEX (not CONCURRENTLY) because all migrations run in one transaction.
DROP INDEX IF EXISTS idx_closet_image_embedding;
CREATE INDEX IF NOT EXISTS idx_closet_image_embedding
    ON closet_items
    USING hnsw (image_embedding vector_ip_ops)
    WITH (m = 16, ef_construction = 64)
    WHERE image_embedding IS NOT NULL;
