-- Session summaries generated post-session. Feeds Tier 1 + Tier 2 memory.
-- Uses 1536-dim embeddings (OpenAI text-embedding-3-small) for session memory,
-- NOT FashionCLIP (512-dim). FashionCLIP excels at fashion product descriptions
-- but fails on episodic queries like "that interview outfit" or "Sarah's wedding"
-- because it doesn't encode temporal/narrative semantics.
CREATE TABLE IF NOT EXISTS distilled_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL UNIQUE,
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    occasion TEXT,
    items_worn JSONB DEFAULT '[]',
    decisions_made JSONB DEFAULT '[]',
    outcome TEXT,
    taste_signals JSONB DEFAULT '[]',
    session_embedding vector(1536),
    distilled_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    turn_count INTEGER
);
CREATE INDEX IF NOT EXISTS idx_distilled_user ON distilled_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_distilled_embedding ON distilled_sessions
    USING hnsw (session_embedding vector_cosine_ops);
