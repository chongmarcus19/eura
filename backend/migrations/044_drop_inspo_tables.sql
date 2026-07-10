-- Convergence cleanup Wave 1, PR A (board #313 item 1): drop the inspo-feed backing tables.
-- The /inspo/* router (api/routes/inspo.py) and its service (services/product_library/inspo.py)
-- were deleted in this PR — the Mart feed replaced the inspo surface entirely. These three tables
-- (created by migrations 034/035/036, extended by 038/041) have no remaining reader or writer.
-- Drop children before parent; the FK cascades cover swipes/taps regardless.
DROP TABLE IF EXISTS inspo_item_taps CASCADE;
DROP TABLE IF EXISTS inspo_outfit_swipes CASCADE;
DROP TABLE IF EXISTS inspo_outfits CASCADE;
