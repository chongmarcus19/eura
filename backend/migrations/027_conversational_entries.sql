-- Wardrobe knowledge from conversation (Voice Mode and Camera Mode).
-- Append-only. Never delete. Each mention gets its own entry.
-- One of three wardrobe knowledge sources (alongside closet_items and passively learned).
CREATE TABLE IF NOT EXISTS conversational_entries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    session_id UUID,
    text TEXT NOT NULL,
    normalized_text TEXT,
    item_type TEXT,
    item_attributes JSONB DEFAULT '{}',
    confidence FLOAT DEFAULT 1.0,
    linked_closet_item_id UUID REFERENCES closet_items(item_id),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_conv_entries_user_id ON conversational_entries(user_id);
CREATE INDEX IF NOT EXISTS idx_conv_entries_session_id ON conversational_entries(session_id);
