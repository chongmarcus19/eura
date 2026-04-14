-- Migration 028: Inspo outfits — generated outfit collages per user
--
-- Records a generated outfit (after GRWM coaching session, celebrity-style
-- visualization, or "complete the look" suggestion). Items can mix user's
-- closet items AND product_library items. Rendered as a collage shown in
-- the inspo feed where users swipe like/dislike at the outfit level.
--
-- Not populated yet — consumers (session distillation, inspo feed) land later.
-- This PR ships the schema + basic CRUD so those consumers have somewhere to write.

CREATE TABLE IF NOT EXISTS inspo_outfits (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,

    -- Items in the outfit. Each entry:
    --   { "id": "uuid", "source": "closet" | "product_library", "category": "top", ... }
    -- Stored as JSONB rather than a join table because items mix two different
    -- source tables and the polymorphic relationship is awkward as FKs.
    items JSONB NOT NULL DEFAULT '[]',

    -- Rendered collage URL (filled in by visualization service post-generation).
    -- Nullable: outfit record can exist before the collage finishes rendering.
    collage_url TEXT,

    -- Context the generator used (occasion, aesthetic seed, source — "celebrity_style",
    -- "session_card", "complete_the_look", etc.). Preserves provenance for analytics.
    generation_context JSONB DEFAULT '{}',

    -- Session this outfit was generated from (if any). Nullable — standalone
    -- inspo items don't have a session. Points at distilled_sessions (N3).
    -- Loose reference — don't add an FK yet because distilled_sessions doesn't
    -- exist on this branch. N3 migrations will add it.
    session_id UUID,

    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_inspo_outfits_user_id
    ON inspo_outfits(user_id);
CREATE INDEX IF NOT EXISTS idx_inspo_outfits_user_created
    ON inspo_outfits(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_inspo_outfits_session
    ON inspo_outfits(session_id)
    WHERE session_id IS NOT NULL;
