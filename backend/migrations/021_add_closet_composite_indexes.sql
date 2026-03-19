-- Composite indexes for common closet query patterns
-- Speeds up queries filtering by (user_id, category) and sorting by (user_id, created_at)

CREATE INDEX IF NOT EXISTS idx_closet_items_user_category
    ON closet_items(user_id, category);

CREATE INDEX IF NOT EXISTS idx_closet_items_user_created
    ON closet_items(user_id, created_at DESC);
