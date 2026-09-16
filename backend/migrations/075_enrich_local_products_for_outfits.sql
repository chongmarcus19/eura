-- Structured fields used exclusively by the coordinated outfit-visual resolver.
-- The existing local_products table remains the trusted first-party catalog; external
-- Shopify Catalog responses are cached separately so their provenance cannot drift.
ALTER TABLE local_products
    ADD COLUMN IF NOT EXISTS materials TEXT[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS silhouette_tags TEXT[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS formality_tags TEXT[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS aesthetic_tags TEXT[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS color_image_urls JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS image_quality SMALLINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS metadata_version SMALLINT NOT NULL DEFAULT 1;

CREATE INDEX IF NOT EXISTS idx_local_products_materials
    ON local_products USING GIN (materials);
CREATE INDEX IF NOT EXISTS idx_local_products_silhouette_tags
    ON local_products USING GIN (silhouette_tags);
CREATE INDEX IF NOT EXISTS idx_local_products_formality_tags
    ON local_products USING GIN (formality_tags);
CREATE INDEX IF NOT EXISTS idx_local_products_aesthetic_tags
    ON local_products USING GIN (aesthetic_tags);

CREATE TABLE IF NOT EXISTS outfit_visual_cache (
    cache_key TEXT PRIMARY KEY,
    query_text TEXT NOT NULL,
    presentation_scope TEXT NOT NULL,
    canonical_category TEXT NOT NULL,
    result JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_outfit_visual_cache_expires_at
    ON outfit_visual_cache (expires_at);
