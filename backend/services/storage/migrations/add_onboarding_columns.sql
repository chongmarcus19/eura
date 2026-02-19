-- Migration: Add onboarding tracking columns to users table
-- Date: 2026-02-16
-- Description: Per-step onboarding completion tracking for the new 2-step onboarding flow

ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_completed_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS color_palette_completed_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS pinterest_connected_at TIMESTAMPTZ;
