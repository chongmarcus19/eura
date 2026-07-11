-- Convergence cleanup Batch B (re-audit board #330, tracker rows #40/#41):
-- drop three write-only / never-read columns from mart_events.
--
--   gap_id     — a closet-first-mart relic. Each event used to be tagged with the
--                wardrobe "gap" a product filled; that semantic is retired (the feed
--                is taste/origin-based now). It was still written (sourced from
--                app_feed.origin) but no query ever read it back — pure write
--                amplification carrying dead meaning.
--   session_id — declared for "funnel analysis" but never made it into any INSERT and
--                no query reads it. Dead on arrival.
--   metadata   — JSONB reserve, written as '{}' but never read.
--
-- Code first: the live writer (api/routes/tracking.py log_mart_events_batch) now
-- inserts only (user_id, event_type, product_id, created_at); the dead duplicate
-- writer closet_db.insert_mart_events (zero callers) was removed. The MartEvent
-- request model still accepts gap_id/session_id/metadata for client compatibility —
-- they are simply no longer persisted.
--
-- Dropping session_id cascades its index (idx_mart_events_session). Idempotent.

ALTER TABLE mart_events DROP COLUMN IF EXISTS gap_id;
ALTER TABLE mart_events DROP COLUMN IF EXISTS session_id;
ALTER TABLE mart_events DROP COLUMN IF EXISTS metadata;
