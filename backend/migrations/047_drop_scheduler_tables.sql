-- Convergence cleanup Wave 1 follow-up (board #319 item 4): drop the two tables
-- whose only consumers were the retired schedulers.
--
-- The style_dna_scheduler + data_retention_scheduler are removed from the app
-- lifespan and their modules deleted in the same change. After that:
--
--   style_dna_snapshots      — its ONLY writer was style_dna_scheduler (12h snapshot
--                              job, now retired); the only reader was the data-retention
--                              stats query (also retired). No HTTP surface, coaching path,
--                              or MCP tool touches it. Zero consumers → drop.
--   gap_resolution_events    — no writer anywhere in the codebase (the gap-resolution ROI
--                              surface was never wired to write it); the only references
--                              were the data_retention_scheduler DELETE + stats query.
--                              Already dead → drop.
--
-- NOTE (flagged to CD/Marcus on the board): data_retention_scheduler ALSO ran retention
-- DELETEs on two LIVE tables — mart_events (90-day) and outfit_generations (180-day).
-- Retiring it stops that pruning; those tables now grow unbounded. Not dropped here (both
-- have live writers). If retention matters, re-add a slim janitor for just those two.

DROP TABLE IF EXISTS style_dna_snapshots;
DROP TABLE IF EXISTS gap_resolution_events;
