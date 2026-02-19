-- ============================================================================
-- Migration: Mira Style Board support (Milestone 2)
-- Description: Adds mira_board_id and last_sync_error columns to
--              pinterest_connections for board-based sync.
-- Date: February 2026
-- ============================================================================

BEGIN;

ALTER TABLE pinterest_connections
    ADD COLUMN IF NOT EXISTS mira_board_id VARCHAR(255),
    ADD COLUMN IF NOT EXISTS last_sync_error TEXT;

COMMENT ON COLUMN pinterest_connections.mira_board_id IS 'Pinterest board ID of the secret Mira Style board (NULL until created)';
COMMENT ON COLUMN pinterest_connections.last_sync_error IS 'Last sync failure reason: insufficient_scopes | board_deleted | api_error | NULL';

COMMIT;
