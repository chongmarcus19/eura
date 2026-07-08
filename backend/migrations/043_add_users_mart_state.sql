-- Slice 1a (Mart Convergence): per-user Mart state (Option A — one JSONB column, no new table).
-- Stores the engine's real ledger (Mart.snapshot()["ledger"]): the current DROP (feed + turn +
-- no-repeat window) so a reopen serves the exact stored drop instead of rebuilding per open
-- (CD #294 — rebuilding advances the no-repeat window + burns SerpAPI/LLM before the user acts).
-- The feedback signal fields (toward/away/interest/saved/hard_rejections) ride in the SAME blob
-- and stay empty until Slice 2 wires the feedback endpoints (gated by EURA_MART_SURFACE_ENABLED).
ALTER TABLE users ADD COLUMN IF NOT EXISTS mart_state JSONB;
