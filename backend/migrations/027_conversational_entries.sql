-- Wardrobe knowledge from conversation (Voice Mode and Camera Mode).
-- Append-only. Never delete. Each mention gets its own entry.
-- One of three wardrobe knowledge sources (alongside closet_items and passively learned).
--
-- STATUS (PR A, 2026-07): the original wardrobe-OWNERSHIP purpose above was SUPERSEDED by
-- `closet_items` with `source='heard'` (PR #308, services/memory/conversational_entry_service.py),
-- which now records heard/mentioned items the user owns. This table has NO production writer today;
-- its only remaining reader is taste-identity synthesis
-- (controller/taste_context.py::_fetch_recent_conversational_for_identity), which treats each row
-- as the user's own phrasing. The mart-feed preferences reader (services/closet/profile.py) was
-- decoupled from it in PR A. SQL below is UNCHANGED (this migration is applied + tracked by
-- filename in schema_migrations; only this comment was edited).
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
