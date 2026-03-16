-- Migration 018: Change outfit_items FK from RESTRICT to CASCADE
-- Previously, deleting a closet item that appeared in any outfit was blocked (409).
-- Now, deleting a closet item cascades to remove its outfit_items references.
-- The outfit itself remains (may have fewer items or become empty).

ALTER TABLE outfit_items
    DROP CONSTRAINT IF EXISTS fk_item;

ALTER TABLE outfit_items
    ADD CONSTRAINT fk_item
    FOREIGN KEY (item_id)
    REFERENCES closet_items(item_id)
    ON DELETE CASCADE;
