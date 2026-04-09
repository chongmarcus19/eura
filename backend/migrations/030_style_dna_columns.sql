-- Add style_dna and gender_preference to users table.
-- style_dna shape: { broad_category, flavor, palette_lean, fit_preference, avoid[], references[] }
ALTER TABLE users ADD COLUMN IF NOT EXISTS style_dna JSONB DEFAULT '{}';
ALTER TABLE users ADD COLUMN IF NOT EXISTS gender_preference TEXT;
