-- Convergence cleanup Wave 1, PR B (board #314/#315): drop fully-orphaned columns.
-- Every column dropped here is safe to drop with the code AS-IS: none is named in
-- any SQL SELECT/INSERT column list, and every Python reader goes through a
-- null-safe dict.get() on a `SELECT *` row, so a missing key degrades to the same
-- empty default it already returns today (these columns have no writer).
--
--   users.style_dna              — no writer (migration 030 default '{}'); readers are
--                                   session_memory.py:116, methods/rating.py:322, and
--                                   controller/mira_controller.py:1897, all `.get(...,{})`
--                                   over closet_db.get_user()'s `SELECT *`. (mira_controller
--                                   is a CRITICAL file and CD's #314 read-inventory missed it;
--                                   no change needed there — the read is null-safe.)
--   user_style_dna.go_to_items   — declared in migration 009, zero readers/writers anywhere.
--   raw_session_logs.frame_reference / cv_context — declared in schema, never written
--                                   (the INSERT at mira_controller.py:1479 names only
--                                   fsm_state + camera_active, which are intentionally kept).
--
-- NOT dropped here (deferred — see the board post):
--   users.avatar, distilled_sessions.turn_count are named in explicit SQL column lists
--     (auth register/login/get SELECTs in api/models.py; the distilled_sessions INSERT in
--     services/memory/distillation_service.py) — dropping them needs a preceding code edit,
--     so they go in a separate reviewed commit, not this pure migration.
--   style_dna_snapshots + gap_resolution_events TABLES have live writers/readers
--     (services/style_dna_scheduler.py + services/data_retention_scheduler.py, started in
--     the app lifespan) — retire the schedulers first.
--   user_favorite_brands is dropped in PR D alongside the closet_db brand methods that are
--     its only remaining consumer (atomic table+code removal).

ALTER TABLE users DROP COLUMN IF EXISTS style_dna;
ALTER TABLE user_style_dna DROP COLUMN IF EXISTS go_to_items;
ALTER TABLE raw_session_logs DROP COLUMN IF EXISTS frame_reference;
ALTER TABLE raw_session_logs DROP COLUMN IF EXISTS cv_context;
