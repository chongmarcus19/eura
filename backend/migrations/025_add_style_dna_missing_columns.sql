-- Add columns to user_style_dna that were previously added directly to DB
-- but not captured in a migration. Required by api/models.py StyleDNAModel.
ALTER TABLE user_style_dna ADD COLUMN IF NOT EXISTS embedding vector(512);
ALTER TABLE user_style_dna ADD COLUMN IF NOT EXISTS cluster_count integer DEFAULT 0;
ALTER TABLE user_style_dna ADD COLUMN IF NOT EXISTS last_synced_at timestamp with time zone;
