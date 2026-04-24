-- Migration 029: Inspo outfit swipes — aesthetic preference signal
--
-- Users swipe like/dislike on outfit collages in the inspo feed. Signal
-- feeds outfit generation scoring ("user prefers this aesthetic direction").
--
-- Distinct from inspo_item_taps (migration 030), which records item-level
-- COMMERCE intent (user wants to buy this specific piece). Two separate
-- signals with separate downstream consumers.
--
-- Append-only table. A user may swipe the same outfit multiple times if it
-- resurfaces — each swipe is logged as its own row so we capture temporal
-- signal (user's taste today vs 3 months ago).

CREATE TABLE IF NOT EXISTS inspo_outfit_swipes (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    outfit_id UUID NOT NULL REFERENCES inspo_outfits(id) ON DELETE CASCADE,

    direction VARCHAR(8) NOT NULL
        CHECK (direction IN ('like', 'dislike')),

    swiped_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_inspo_outfit_swipes_user
    ON inspo_outfit_swipes(user_id, swiped_at DESC);
CREATE INDEX IF NOT EXISTS idx_inspo_outfit_swipes_outfit
    ON inspo_outfit_swipes(outfit_id);
CREATE INDEX IF NOT EXISTS idx_inspo_outfit_swipes_user_direction
    ON inspo_outfit_swipes(user_id, direction);
