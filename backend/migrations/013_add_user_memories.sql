-- User Memories: persistent cross-session memory for Eura
-- Stores preferences, events, feedback patterns, and facts learned from conversations

CREATE TABLE IF NOT EXISTS user_memories (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    memory_type VARCHAR(50) NOT NULL,
    content TEXT NOT NULL,
    source VARCHAR(50) NOT NULL,
    confidence FLOAT DEFAULT 1.0,
    metadata JSONB,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_user_memories_user ON user_memories(user_id);
CREATE INDEX IF NOT EXISTS idx_user_memories_type ON user_memories(user_id, memory_type);

-- Add constraint for valid memory types
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'user_memories_type_check'
    ) THEN
        ALTER TABLE user_memories
            ADD CONSTRAINT user_memories_type_check
            CHECK (memory_type IN ('preference', 'event', 'feedback', 'fact'));
    END IF;
END $$;

-- Add constraint for valid source types
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'user_memories_source_check'
    ) THEN
        ALTER TABLE user_memories
            ADD CONSTRAINT user_memories_source_check
            CHECK (source IN ('conversation', 'fit_prompt', 'rejection_pattern', 'explicit', 'onboarding'));
    END IF;
END $$;

-- Prevent exact duplicate memories for the same user
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_memories_dedup
    ON user_memories(user_id, memory_type, md5(content));
