-- Voice tickets: short-lived opaque tokens that bind a Hume voice session to a
-- user_id without shipping the real JWT through a third party. Minted by
-- /voice/hume-token, consumed by the CLM endpoint and the sidecar WebSocket.
-- Reusable until expiry (Hume reconnects replay the URL). TTL matches the Hume
-- access token (30 min) so the frontend refreshes both on one lifecycle.
--
-- Security audit finding F2 (docs/security/AUDIT_auth_and_tenancy.md).

CREATE TABLE IF NOT EXISTS voice_tickets (
    ticket      VARCHAR(64) PRIMARY KEY,
    user_id     UUID        NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at  TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_voice_tickets_user_id ON voice_tickets (user_id);
CREATE INDEX IF NOT EXISTS idx_voice_tickets_expires_at ON voice_tickets (expires_at);
