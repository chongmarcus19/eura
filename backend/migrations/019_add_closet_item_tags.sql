-- Add tags column to closet_items for user-defined and auto-generated tags
ALTER TABLE closet_items ADD COLUMN IF NOT EXISTS tags TEXT[] DEFAULT '{}';

-- GIN index for efficient tag lookups (@> operator)
CREATE INDEX IF NOT EXISTS idx_closet_items_tags ON closet_items USING GIN (tags);
