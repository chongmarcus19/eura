-- Migration 032: Extend inspo_item_taps source to include 'mart'; add source_context
--
-- Original 030 only had (closet, product_library). Now that Mart is a
-- first-class source for inspo outfits (see N6 scope revision), 'mart' is
-- a valid source. The product_library Mart-cache means a single tap may
-- even have source='mart' AND a corresponding product_library row.
--
-- source_context is a new column: which SURFACE drove the tap. Lets us
-- measure commerce performance per UX surface (inspo feed vs Mart search
-- vs complete-the-look vs celebrity style visualization).

-- Drop the old CHECK constraint. Name is auto-generated based on table+column;
-- the pattern for single-column CHECK is usually <table>_<column>_check.
ALTER TABLE inspo_item_taps
    DROP CONSTRAINT IF EXISTS inspo_item_taps_source_check;

ALTER TABLE inspo_item_taps
    ADD CONSTRAINT inspo_item_taps_source_check
    CHECK (source IN ('closet', 'product_library', 'mart'));

-- Apply the same extension to inspo_outfits.items — we use JSONB so no CHECK
-- there; documented in service layer validation (services/product_library/inspo.py).

-- source_context: where the tap happened (UX surface)
ALTER TABLE inspo_item_taps
    ADD COLUMN IF NOT EXISTS source_context VARCHAR(20)
        CHECK (source_context IN ('inspo', 'mart_search', 'complete_look', 'celebrity_style'))
        -- Nullable — older rows (from pre-migration) won't have it.
        DEFAULT NULL;

CREATE INDEX IF NOT EXISTS idx_inspo_item_taps_context
    ON inspo_item_taps(source_context, tapped_at DESC)
    WHERE source_context IS NOT NULL;
