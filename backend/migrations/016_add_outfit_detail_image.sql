-- Add high-resolution detail image column to outfits table
-- preview_image = 400x533 thumbnail for list views
-- detail_image = 900x1200 high-res for detail views
ALTER TABLE outfits ADD COLUMN IF NOT EXISTS detail_image BYTEA;
