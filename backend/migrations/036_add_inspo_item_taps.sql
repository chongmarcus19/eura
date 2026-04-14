-- Migration 030: Inspo item taps — item-level commerce intent signal
--
-- When a user taps an individual item within an inspo outfit, they're
-- expressing interest in owning/buying that specific piece. Much stronger
-- purchase signal than outfit-level swipes.
--
-- Separate from inspo_outfit_swipes (029) because:
--   - Different data model (item-level not outfit-level)
--   - Different consumer (merchandising + affiliate analytics, not generation scoring)
--   - Different semantic (commerce intent vs aesthetic preference)
--
-- Items can be from the user's closet (no commerce — they already own it)
-- OR from product_library (where the tap drives affiliate click-through).

CREATE TABLE IF NOT EXISTS inspo_item_taps (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    outfit_id UUID NOT NULL REFERENCES inspo_outfits(id) ON DELETE CASCADE,

    -- Polymorphic: item_id references either closet_items(item_id) OR product_library(id).
    -- source disambiguates. No FK because PG doesn't support polymorphic FKs cleanly;
    -- service layer validates the reference.
    item_id UUID NOT NULL,
    source VARCHAR(16) NOT NULL
        CHECK (source IN ('closet', 'product_library')),

    -- Captured at tap time for stability — product_library.affiliate_url may
    -- change or be deactivated later. This preserves what the user actually
    -- saw/clicked. Nullable when source = 'closet'.
    affiliate_url TEXT,

    tapped_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_inspo_item_taps_user
    ON inspo_item_taps(user_id, tapped_at DESC);
CREATE INDEX IF NOT EXISTS idx_inspo_item_taps_item
    ON inspo_item_taps(source, item_id);
CREATE INDEX IF NOT EXISTS idx_inspo_item_taps_outfit
    ON inspo_item_taps(outfit_id);
