-- Migration 034: Background-removed product images for collage compositing
--
-- Mart product photos come with backgrounds (white studio, on-model, etc.)
-- which makes flat-lay collages look like stock photo grids. This column
-- stores a transparent-PNG version of each product image, produced by
-- rembg at Mart cache time.
--
-- Mirrors the closet_items convention:
--   closet_items.image_data         = original image (may have background)
--   closet_items.display_image_data = normalized / background-removed version
-- Collage renderer prefers display_image_data when available, falls back to
-- downloading the original image_url.
--
-- Stored as BYTEA rather than S3-URL for consistency with closet_items.
-- For a 100K product catalog at ~100KB per polished image, this adds
-- ~10GB to the DB — manageable, and the DB is already the source of
-- truth for closet_items images (same storage profile).

ALTER TABLE product_library
    ADD COLUMN IF NOT EXISTS display_image_data BYTEA;

-- No index needed — this column is only read by the collage renderer for
-- a specific product_id, already indexed via the primary key.
