-- Migration 009: Change outfit_items.item_id FK from CASCADE to RESTRICT
-- Prevents accidental deletion of items that are referenced by outfits.
-- Delete route now returns 409 ITEM_IN_USE with user guidance.

-- Drop the old CASCADE constraint and recreate as RESTRICT
ALTER TABLE outfit_items
    DROP CONSTRAINT IF EXISTS fk_item;

ALTER TABLE outfit_items
    ADD CONSTRAINT fk_item FOREIGN KEY (item_id)
        REFERENCES closet_items(item_id)
        ON DELETE RESTRICT;
