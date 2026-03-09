-- Daily Snaps: tracks "What are you wearing today?" prompt completions
-- Uses 24-hour cooldown from last snap instead of calendar date
-- Enables streak tracking

CREATE TABLE IF NOT EXISTS daily_snaps (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    items_added INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_daily_snaps_user_created ON daily_snaps(user_id, created_at DESC);
