-- Daily Mart lifecycle: one active edition, at most one queued candidate, and
-- scalar revision/date fields so cron never has to inspect JSONB to select work.
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS mart_candidate_state JSONB,
    ADD COLUMN IF NOT EXISTS mart_input_revision BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS mart_last_built_input_revision BIGINT NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS mart_candidate_input_revision BIGINT,
    ADD COLUMN IF NOT EXISTS mart_active_drop_id UUID,
    ADD COLUMN IF NOT EXISTS mart_candidate_drop_id UUID,
    ADD COLUMN IF NOT EXISTS mart_active_drop_date DATE,
    ADD COLUMN IF NOT EXISTS mart_candidate_drop_date DATE,
    ADD COLUMN IF NOT EXISTS mart_last_app_open_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS mart_last_mart_view_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS mart_refresh_requested_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS mart_last_candidate_built_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_users_mart_daily_eligibility
    ON users (mart_active_drop_date, mart_last_mart_view_at, mart_last_candidate_built_at)
    WHERE onboarding_completed_at IS NOT NULL
      AND mart_state IS NOT NULL
      AND mart_candidate_state IS NULL
      AND mart_last_mart_view_at IS NOT NULL;

ALTER TABLE mart_events ADD COLUMN IF NOT EXISTS drop_id UUID;
CREATE INDEX IF NOT EXISTS idx_mart_events_drop_id
    ON mart_events(drop_id) WHERE drop_id IS NOT NULL;

ALTER TABLE mart_bookmarks ADD COLUMN IF NOT EXISTS source_drop_id UUID;

CREATE TABLE IF NOT EXISTS mart_drop_editions (
    drop_id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    drop_date DATE NOT NULL,
    baseline_input_revision BIGINT NOT NULL,
    built_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    promoted_at TIMESTAMPTZ,
    first_viewed_at TIMESTAMPTZ,
    expired_at TIMESTAMPTZ,
    status VARCHAR(24) NOT NULL CHECK (
        status IN ('candidate', 'active', 'unchanged', 'stale', 'expired', 'replaced')
    ),
    kept_count INTEGER,
    new_count INTEGER,
    dropped_count INTEGER,
    moved_count INTEGER,
    change_rate DOUBLE PRECISION
);

CREATE INDEX IF NOT EXISTS idx_mart_drop_editions_user_built
    ON mart_drop_editions(user_id, built_at DESC);
