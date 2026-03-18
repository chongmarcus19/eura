-- Add 'regenerated' and 'item_swapped' to the outfit_generations user_action check constraint.
-- These new actions support frontend tracking of outfit regeneration and item swap events.

ALTER TABLE outfit_generations
    DROP CONSTRAINT IF EXISTS outfit_generations_user_action_check;

ALTER TABLE outfit_generations
    ADD CONSTRAINT outfit_generations_user_action_check
    CHECK (
        user_action IS NULL
        OR user_action IN ('saved', 'dismissed', 'ignored', 'worn', 'regenerated', 'item_swapped')
    );
