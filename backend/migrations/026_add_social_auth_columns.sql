-- Add Google and Apple social login columns to users table
-- Both are nullable — existing users unaffected

ALTER TABLE users ADD COLUMN IF NOT EXISTS google_id VARCHAR(255) UNIQUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS apple_id  VARCHAR(255) UNIQUE;
