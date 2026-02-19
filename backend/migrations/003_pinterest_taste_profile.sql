-- ============================================================================
-- Migration: Pinterest Taste Profile System
-- Description: Creates tables for persistent Pinterest connections, per-board
--              scan records, and individual style signals.
-- Date: February 2026
-- ============================================================================

BEGIN;

-- ============================================================================
-- Pinterest connection state + token storage
-- Replaces the one-time-use token pattern with persistent storage.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pinterest_connections (
    connection_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL UNIQUE REFERENCES users(user_id) ON DELETE CASCADE,

    -- Pinterest account info
    pinterest_user_id VARCHAR(255),
    pinterest_username VARCHAR(255),

    -- OAuth tokens (stored for future sync; previously discarded after one-time use)
    access_token TEXT NOT NULL,
    refresh_token TEXT,
    token_expires_at TIMESTAMPTZ,

    -- Onboarding state
    onboarding_completed BOOLEAN DEFAULT FALSE,
    onboarding_status VARCHAR(20) DEFAULT 'pending',  -- 'pending' | 'scanning' | 'complete' | 'failed'
    pins_scanned_count INTEGER DEFAULT 0,

    -- Sync state (for future Milestone 2 living sync)
    last_synced_at TIMESTAMPTZ,
    sync_enabled BOOLEAN DEFAULT TRUE,

    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_pinterest_conn_user ON pinterest_connections(user_id);

-- ============================================================================
-- Per-board scan records
-- Tracks which boards were scanned, when, and how many pins processed.
-- Replaces the boards_scanned JSONB approach with queryable rows.
-- ============================================================================
CREATE TABLE IF NOT EXISTS pinterest_board_scans (
    scan_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    board_id VARCHAR(255) NOT NULL,
    board_name VARCHAR(500),
    fashion_confidence FLOAT,
    pins_scanned INTEGER DEFAULT 0,
    pins_failed INTEGER DEFAULT 0,
    scanned_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_board_scans_user ON pinterest_board_scans(user_id);

-- ============================================================================
-- Individual style signals
-- Each row = one reference image (from Pinterest onboarding or direct upload).
-- Attributes are GPT-4V-extracted style metadata.
-- Thumbnails are compressed ~100x100 JPEG (~3-5KB each).
-- Capped at 50 signals per user (enforced in application code).
-- ============================================================================
CREATE TABLE IF NOT EXISTS style_signals (
    signal_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    source VARCHAR(50) NOT NULL,       -- 'pinterest_onboard' | 'upload'
    pin_id VARCHAR(255),               -- Pinterest pin ID (NULL for uploads)
    attributes JSONB NOT NULL,         -- { colors, formality, vibes, tone, season, patterns, aesthetic_notes }
    thumbnail BYTEA,                   -- Compressed ~100x100 JPEG (~3-5KB)
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_style_signals_user ON style_signals(user_id);
CREATE INDEX IF NOT EXISTS idx_style_signals_source ON style_signals(user_id, source);
CREATE INDEX IF NOT EXISTS idx_style_signals_pin ON style_signals(pin_id) WHERE pin_id IS NOT NULL;

COMMIT;

-- Verification queries (run manually after migration):
-- \d pinterest_connections
-- \d pinterest_board_scans
-- \d style_signals
-- SELECT COUNT(*) FROM pinterest_connections;
-- SELECT COUNT(*) FROM style_signals;
